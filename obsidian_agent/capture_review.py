"""Local evidence of source comparisons. Never infer a review from note text."""
import re
from datetime import datetime

from obsidian_agent.daily_chat import CHAT_URLS
from obsidian_agent.record_io import checked, digest, encoded, guarded_atomic, now, read_json, recording_lock
from obsidian_agent.record_store import RecordStore


def _messages(source):
    return [dict(role=m['role'], sha256=digest(m['text'].replace('\r\n', '\n').encode()))
            for _, m in source.saved]


def _urls(source):
    return {row['source']['conversation_url'] for row in source.records if row['source'].get('conversation_url')}


def _visible_scope(source):
    # Bind the exact displayed sequence, including revisions, to its immutable receipts.
    return dict(kind='visible_messages', count=len(source.saved),
                scope_sha256=digest(encoded([[row['receipt_sha256'], m['message_id']]
                                             for row, m in source.saved])))


def _empty_scope(row):
    return dict(kind='empty_final', record_id=row['record_id'], scope_sha256=row['receipt_sha256'])


def _missing_stops(source):
    # Only durable assistant Stop receipts, never a pending delivery, prompt or blank text.
    missing = {d['record_id'] for d in source.report['missing_details']
               if d['reason'] == 'missing_last_assistant_message'}
    return {r['record_id']: r for r in source.records
            if r['record_id'] in missing and 'receipt_sha256' in r and r['source'].get('turn_id')}


def _location(store, source, scope):
    identity = dict(schema=1, project_id=store.project_id,
                    source_conversation_id=source.report['source_conversation_id'], **scope)
    folder = store.vault / '.obsidian_agent/capture-reviews' / store.project_id
    return checked(store.vault, folder / (digest(encoded(identity)) + '.json')), identity


def _read(path, identity):
    if not path.exists():
        return None
    value = read_json(path)
    if not isinstance(value, dict) or value.pop('sha256', None) != digest(encoded(value)):
        raise ValueError('Capture review checksum mismatch')
    if (value.get('identity') != identity or not isinstance(value.get('checked_at'), str)
            or datetime.fromisoformat(value['checked_at']).tzinfo is None
            or not re.fullmatch('[0-9a-f]{64}', str(value.get('origin_sha256')))):
        raise ValueError('Invalid capture review')
    return value


def apply_reviews(store, source):
    """Only remove individual issues that still match. A bad review never masks an alert."""
    def matched(scope):
        try:
            record = _read(*_location(store, source, scope))
            if not record:
                return False
            if scope['kind'] == 'visible_messages':
                return all(digest(url.encode()) == record['origin_sha256'] for url in _urls(source))
            return True
        except (OSError, ValueError, TypeError, RecursionError):
            return False

    chat = source.report
    reviewed = chat['unverified_source'] and matched(_visible_scope(source))
    empty = {key for key, row in _missing_stops(source).items() if matched(_empty_scope(row))}
    remaining = [d for d in chat['missing_details'] if d['record_id'] not in empty]
    return dict(chat, reviewed_message_count=len(source.saved) if reviewed else 0,
                unverified_source=chat['unverified_source'] and not reviewed,
                reviewed_empty_finals=len(empty), missing_bodies=len(remaining), missing_details=remaining)


def _compare_visible(source, sources, evidence):
    service = source.report['service'].lower()
    url = evidence.get('conversation_url')
    prefix = CHAT_URLS.get(service)
    if (set(evidence) != {'kind', 'conversation_url', 'messages'} or not prefix or not isinstance(url, str)
            or not re.fullmatch(re.escape(prefix) + r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', url)
            or _urls(source) - {url}):
        raise ValueError('Expected the original chat URL for the selected source')
    if (not source.report['unverified_source'] or not source.saved
            or any(m['role'] not in ('user', 'assistant') or not m['text'].strip() for _, m in source.saved)
            or evidence['messages'] != _messages(source)):
        raise ValueError('Expected all visible messages in original order with matching roles and SHA-256')
    for other in sources:
        if other is source or other.report['service'] != source.report['service']:
            continue
        if (url in _urls(other) or (not _urls(source) and not _urls(other)
                and len(other.saved) == len(source.saved) and _messages(other) == evidence['messages'])):
            raise ValueError('Ambiguous original chat')
    return _visible_scope(source), digest(url.encode())


def _compare_empty(source, evidence):
    if (set(evidence) != {'kind', 'record_id', 'session_id', 'turn_id', 'final_text'}
            or evidence['final_text'] != '' or not isinstance(evidence['record_id'], str)):
        raise ValueError('An explicitly observed empty final response is required')
    row = _missing_stops(source).get(evidence['record_id'])
    if not row or any(row['source'][key] != evidence[key] for key in ('session_id', 'turn_id')):
        raise ValueError('Empty response does not match a missing Stop in this chat')
    return _empty_scope(row), digest(encoded([evidence['session_id'], evidence['turn_id']]))


def record_capture_review(vault, project_id, source_conversation_id, evidence):
    """Persist a comparison only on explicit request. Do not accept blanket acknowledgements."""
    from obsidian_agent.capture_status import _queue, _receipt_errors, _sources

    store = RecordStore(vault, project_id)
    with recording_lock(store.vault):
        rows = store.verified_rows()
        events, invalid, _ = _queue(store)
        if invalid or _receipt_errors(store, rows) or not store.registry.get(project_id)['enabled']:
            raise ValueError('Check project registration and capture integrity before reviewing')
        sources = list(_sources(store, rows, events))
        source = next((s for s in sources if s.report['source_conversation_id'] == source_conversation_id), None)
        if not source or not isinstance(evidence, dict):
            raise ValueError('Unknown capture source or missing evidence')
        if evidence.get('kind') == 'visible_messages':
            scope, origin = _compare_visible(source, sources, evidence)
        elif evidence.get('kind') == 'empty_final':
            scope, origin = _compare_empty(source, evidence)
        else:
            raise ValueError('Unsupported capture review')
        path, identity = _location(store, source, scope)
        previous = _read(path, identity)
        if previous and previous['origin_sha256'] != origin:
            raise ValueError('A different original chat was already reviewed')
        if not previous:
            current = dict(identity=identity, origin_sha256=origin, checked_at=now())
            raw = encoded(dict(current, sha256=digest(encoded(current))))
            guarded_atomic(path, raw, expected=None, backup_dir=path.parent)
        return dict(project_id=project_id, source_conversation_id=source_conversation_id,
                    kind=scope['kind'], changed=not previous, complete_transcript_verified=False)
