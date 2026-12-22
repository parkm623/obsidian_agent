"""Read-only checks of a project's receipts, hook queue and Obsidian projections."""
import base64
from collections import Counter, defaultdict
from pathlib import Path
from typing import NamedTuple

from obsidian_agent.capture_review import apply_reviews
from obsidian_agent.conversation_catalog import (
    catalog_inputs, conversation_key, current_messages, iter_conversations, service_name,
)
from obsidian_agent.daily_chat import _state, daily_enabled
from obsidian_agent.project_identity import auto_context_enabled, auto_save_enabled
from obsidian_agent.display_numbers import read_numbers
from obsidian_agent.hook_pilot import MAX_EVENT_BYTES, _load
from obsidian_agent.message_origin import classify_messages
from obsidian_agent.record_io import checked, digest, matching_generated, now, read_json
from obsidian_agent.record_store import RecordStore, delivery_id


class CaptureSource(NamedTuple):
    report: dict
    saved: list
    queued: list
    records: list


def _delivery(store, path, registration):
    data = read_json(checked(store.vault, path))
    src = store.validate_source(data['source'])
    raw = base64.b64decode(data['raw'], validate=True)
    if len(raw) > MAX_EVENT_BYTES:
        raise ValueError('Oversized hook event')
    original = _load(raw)
    # Check the original binding even on a restored copy where the workspace is offline.
    cwd = Path(original['cwd'])
    root = registration.get('project_root')
    if (not root or not cwd.is_absolute() or '..' in cwd.parts or not cwd.is_relative_to(root)
            or src['client'] not in registration['clients']):
        raise ValueError('Queued delivery belongs to another project')
    key = delivery_id(src, digest(raw))
    field, role = {'UserPromptSubmit': ('prompt', 'user'),
                   'Stop': ('last_assistant_message', 'assistant')}[src['event_name']]
    turn = src.get('turn_id')
    if (not key or src['kind'] != 'hook'
            or (turn is not None and not isinstance(turn, str))
            or original.get('hook_event_name') != src['event_name']
            or original.get('session_id') != src['session_id'] or original.get('turn_id') != turn):
        raise ValueError('Invalid hook delivery')
    text = original.get(field)
    expected = [(role, field, text)] if isinstance(text, str) else []
    if [(m['role'], m['message_id'], m['text']) for m in src['messages']] != expected:
        raise ValueError('Queued content does not match the hook')
    return key, src


def _queue(store):
    """Do not flush or allocate display numbers during an audit."""
    events = {}
    registration = store.registry.get(store.project_id)
    invalid = duplicates = 0
    for path in sorted(_state(store, 'pending').glob('*.json')):
        try:
            key, src = _delivery(store, path, registration)
            if key in events:
                duplicates += 1
            else:
                events[key] = src
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            invalid += 1
    return events, invalid, duplicates


def _note_state(store, manifest, cid, records):
    if not records:
        return 'unavailable'
    linked = next((chat for chat in manifest.get('conversations', [])
                   if cid in (chat['conversation_id'], *chat.get('continuation_ids', []))), None)
    path = linked['note_path'] if linked else manifest.get('conversation_paths', {}).get(cid)
    if not path:
        return 'pending'
    baseline = next((item for name, item in manifest.get('files', {}).items()
                     if path in (name, item['actual_path'])), None)
    if not baseline:
        return 'conflict' if not linked else 'pending'
    note = checked(store.area, store.vault / baseline['actual_path'])
    if not note.is_file():
        return 'missing'
    text = note.read_bytes().decode('utf-8')
    if not linked or matching_generated(text, baseline['generated'], at_start=True) is None:
        return 'conflict'
    if not {r['record_id'] for r in records}.issubset(linked['records']):
        return 'pending'
    return 'current'


def _missing_field(src):
    return (src['kind'] == 'hook' and not src['messages']
            and any(k in src['coverage'] for k in ('missing_prompt', 'missing_last_assistant_message')))


def _missing_details(records, messages):
    # A later delivery of the same event may supply a previously absent field.
    missing = {}
    for row in records:
        src = row['source']
        if src['kind'] == 'hook':
            key = (src['client'], src['session_id'], src['event_name'],
                   src.get('turn_id') or src.get('event_id') or row['record_id'])
            if _missing_field(src):
                missing[key] = row
            elif src['messages']:
                missing.pop(key, None)
    def issue(row, role, reason):
        return dict(record_id=row['record_id'], role=role, reason=reason, received_at=row.get('received_at'))
    details = []
    for row in missing.values():
        if row['source']['event_name'] == 'Stop':
            details.append(issue(row, 'assistant', 'missing_last_assistant_message'))
        else:
            details.append(issue(row, 'user', 'missing_prompt'))
    for row, message in messages:
        if not message['text'].strip() and message.get('content_status') not in ('attachment_only', 'no_visible_text'):
            details.append(issue(row, message['role'], 'empty_body'))
    return details


def _state_and_actions(chat):
    actions = []
    note = chat['note_state']
    if chat['missing_bodies']:
        actions.append('본문이 없는 발화를 원본 채팅과 대조하세요.')
    if note == 'conflict':
        actions.append('노트의 수동 편집을 보존하고 충돌을 해결한 뒤 다시 반영하세요.')
    elif note == 'missing':
        actions.append('노트가 이동했는지 확인하고 필요한 경우 다시 생성하세요.')
    elif note == 'pending' or chat['pending_count'] or chat['retry_count']:
        actions.append('다음 일괄 반영 결과를 확인하세요.')
    if chat['pending_pair_count'] or chat['unverified_source']:
        actions.append('발췌 또는 전달받은 본문을 원본과 대조하세요.')
    if chat['missing_bodies'] or note in ('conflict', 'missing'):
        status = 'attention'
    elif chat['pending_count'] or chat['retry_count'] or note == 'pending':
        status = 'pending'
    elif chat['pending_pair_count'] or chat['unverified_source']:
        status = 'unverified'
    else:
        status = 'saved'
    return dict(chat, status=status, actions=actions)


def pending_rows(rows, events):
    """Project validated deliveries into memory without replaying saved retries."""
    saved = {row['record_id'] for row in rows}
    sequence = rows[-1]['sequence'] if rows else 0
    return [dict(record_id=key, source=src, sequence=sequence + i + 1)
            for i, (key, src) in enumerate(events.items()) if key not in saved]


def _sources(store, rows, events):
    """Keep original chats separate even when they share a rendered note."""
    manifest, grouped = catalog_inputs(store, rows)
    saved = {row['record_id'] for row in rows}
    queued = pending_rows(rows, events)
    classification = classify_messages(rows + queued)
    chats = {chat.entry['conversation_id']: chat
             for chat in iter_conversations(store, rows, manifest, classification, grouped, view='sources')
             if chat.has_dialogue}
    owners = {}
    for cid, records in grouped.items():
        for row in records:
            src = row['source']
            owners[src['client'], src['session_id']] = cid
            owners[conversation_key(src)] = cid

    def owner(src):
        session = (src['client'], src['session_id'])
        key = conversation_key(src)
        cid = owners.setdefault(session, owners.get(key, key))
        owners.setdefault(key, cid)
        return cid

    pending, absent = defaultdict(list), defaultdict(list)
    retries = Counter(owner(src) for key, src in events.items() if key in saved)
    for row in queued:
        src = row['source']
        if _missing_field(src) or any(not classification[row['record_id'], m['message_id']]['excluded_from_context']
                                      for m in src['messages']):
            pending[owner(src)].append(row)
    for row in rows:
        if _missing_field(row['source']):
            absent[owner(row['source'])].append(row)
    for cid in dict.fromkeys([*chats, *pending, *absent]):
        chat = chats.get(cid)
        records = chat.sources if chat else []
        extra = absent[cid] + pending[cid]
        seq = {r['sequence']: r for r in records + extra}
        entry = chat.entry if chat else {}
        visible = [(row, m) for _, row, m in current_messages(records)
                   if (row['record_id'], m['message_id']) in chat.visible_keys]
        pairs = chat.pending_pairs if chat else []
        queued_messages = [(row, m) for _, row, m in current_messages(pending[cid])]
        missing = _missing_details([seq[k] for k in sorted(seq)], visible + queued_messages)
        if not chat and not pending[cid] and not missing:
            continue
        origin = entry.get('title_origin', '제목 미수집')
        result = dict(
            source_conversation_id=cid, title_origin=origin,
            title=entry['title'] if origin == '원래 제목' else '제목 미수집',
            service=entry['service'] if chat else service_name(extra[0]['source']),
            message_count=len(visible), pending_pair_count=len(pairs),
            last_saved_at=max((r['received_at'] for r, _ in visible), default=None),
            pending_count=len(pending[cid]), retry_count=retries[cid],
            missing_bodies=len(missing), missing_details=missing,
            attachment_only_count=sum(m.get('content_status') == 'attachment_only' for _, m in visible),
            missing_image_count=sum(bool(p.get('missing_image')) for _, _, p in pairs),
            unverified_source=any(r['source']['kind'] in ('model_relay', 'history_import')
                                  and not m.get('observed_message_id') for r, m in visible),
            attachment_binaries_verified=False, complete_transcript_verified=False,
            note_state=_note_state(store, manifest, cid, records),
        )
        yield CaptureSource(result, visible, queued_messages, records + extra)


def _receipt_errors(store, rows):
    errors = []
    if any(row['sequence'] != i for i, row in enumerate(rows, 1)):
        errors.append('receipt_sequence_gap')
    referenced = {r['raw_sha256'] for r in rows}
    if any(p.stem not in referenced for p in store._path('raw').glob('*.json')):
        errors.append('orphan_blobs')
    return errors


def get_capture_status(vault, project_id):
    """Check what was actually received. Never infer the unseen tail from elapsed time."""
    store = RecordStore(vault, project_id)
    reg = store.registry.get(project_id)
    projects, numbers = read_numbers(store.vault)
    events, invalid, duplicates = _queue(store)
    errors = ['queue_invalid'] if invalid else []
    report = dict(project_id=project_id, project_name=reg['project_name'], project_number=projects.get(project_id),
                  auto_save=auto_save_enabled(reg), auto_context=auto_context_enabled(reg),
                  enabled=reg['enabled'], daily_mode=daily_enabled(store.vault), checked_at=now(),
                  invalid_queue_count=invalid, duplicate_queue_count=duplicates, queue_count=len(events),
                  integrity='verified', complete_transcript_verified=False, errors=errors)
    try:
        rows = store.verified_rows()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        errors.append('record_integrity_error')
        return dict(report, integrity='error', record_count=None, status='attention', can_flush=False, chats=[])
    receipt_errors = _receipt_errors(store, rows)
    if receipt_errors:
        errors.extend(receipt_errors)
        report['integrity'] = 'error'
    report['retry_count'] = sum(r['record_id'] in events for r in rows)
    report['pending_count'] = len(events) - report['retry_count']
    try:
        chats = [_state_and_actions(apply_reviews(store, source)) for source in _sources(store, rows, events)]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        errors.append('projection_error')
        return dict(report, record_count=len(rows), status='attention', can_flush=False, chats=[])
    for chat in chats:
        chat['chat_number'] = numbers.get(project_id, {}).get(chat['source_conversation_id'])
    chats.sort(key=lambda c: c['chat_number'] or float('inf'))
    states = {chat['status'] for chat in chats}
    if events:
        states.add('pending')
    priority = ('attention', 'pending', 'unverified', 'saved')
    status = 'attention' if errors else next((s for s in priority if s in states), 'empty')
    return dict(report, record_count=len(rows), status=status, chats=chats,
                can_flush=reg['enabled'] and not errors and not any(c['note_state'] == 'conflict' for c in chats))
