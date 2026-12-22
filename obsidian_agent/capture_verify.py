"""Compare independently observed visible messages without ingesting any of them."""
from collections import Counter

from obsidian_agent.capture_status import _queue, _receipt_errors, _sources
from obsidian_agent.daily_chat import CHAT_URLS, IMAGE_ONLY, policy_path
from obsidian_agent.project_identity import auto_save_enabled
from obsidian_agent.record_io import read_json
from obsidian_agent.record_store import RecordStore


def _window(messages):
    if not isinstance(messages, list) or not messages:
        raise ValueError('A nonempty original window is required')
    result = {}
    for message in messages:
        if not isinstance(message, dict):
            raise ValueError('Expected visible source messages')
        role, text = message.get('role'), message.get('text')
        by_turn = 'turn_id' in message
        field = 'turn_id' if by_turn else 'message_id'
        key = message.get(field)
        if (set(message) - {field, 'role', 'text', 'source_time'} or role not in ('user', 'assistant')
                or not isinstance(key, str) or not key.strip() or len(key) > 512
                or not isinstance(text, str) or not text.strip() or IMAGE_ONLY.fullmatch(text)):
            raise ValueError('Expected visible role, exact nonempty text and one observed message or turn ID')
        identity = (field, key, role if by_turn else None)
        if identity in result:
            raise ValueError('Repeated message identity in source window')
        result[identity] = (role, text)
    if len({key[0] for key in result}) != 1:
        raise ValueError('Use a single identity type for one source window')
    return result


def _identity(src, message):
    if message.get('observed_message_id'):
        return ('message_id', message['observed_message_id'], None)
    if src['kind'] in ('import', 'desktop_snapshot'):
        return ('message_id', message['message_id'], None)
    if src['kind'] == 'hook' and src.get('turn_id'):
        # Hook message IDs are field names reused in every turn.
        return ('turn_id', src['turn_id'], message['role'])


def _same_chat(src, chat_id):
    url = src.get('conversation_url')
    return (src['session_id'] == chat_id or url == chat_id
            or any(url == prefix + chat_id for prefix in CHAT_URLS.values()))


def _compare(original, source):
    saved, queued = source.saved, source.queued
    positions = {}
    ambiguous = set()
    for index, (row, message) in enumerate(saved + queued):
        identity = _identity(row['source'], message)
        if identity is None:
            continue
        if identity in positions:
            ambiguous.add(identity)
        positions[identity] = (index, (message['role'], message['text']))

    anchors = [i for i, (key, body) in enumerate(original.items())
               if key in positions and key not in ambiguous and positions[key][1] == body]
    unknown = source.report['pending_pair_count'] or len(positions) != len(saved) + len(queued)
    issues = []
    previous = None
    for i, (key, body) in enumerate(original.items()):
        if key in ambiguous:
            reason = 'unverified'
        elif key not in positions:
            if unknown or not anchors or i < anchors[0]:
                reason = 'unverified'
            elif i < anchors[-1]:
                reason = 'gap'
            else:
                reason = 'not_saved'
        else:
            index, stored = positions[key]
            if stored != body:
                reason = 'conflict'
            elif previous is not None and index != previous + 1:
                reason = 'sequence_mismatch'
            elif index >= len(saved):
                reason = 'pending'
            else:
                reason = None
            previous = index
        if reason:
            issues.append(dict(index=i, reason=reason))
    return issues, previous


def _selected(store, service):
    path = policy_path(store.vault)
    return path.is_file() and bool(read_json(path)['sources'].get(store.project_id, {}).get(service.lower()))


def verify_chat_capture(vault, project_id, source_conversation_id, chat_id, messages):
    """Validate one supplied window, never assert coverage beyond the observed endpoints."""
    if not isinstance(chat_id, str) or not chat_id.strip() or len(chat_id) > 512:
        raise ValueError('Expected observed service chat ID')
    original = _window(messages)
    store = RecordStore(vault, project_id)
    rows = store.verified_rows()
    events, invalid, _ = _queue(store)
    if invalid or _receipt_errors(store, rows):
        raise ValueError('Check capture integrity before comparing a window')
    source = next((item for item in _sources(store, rows, events)
                   if item.report['source_conversation_id'] == source_conversation_id), None)
    if not source:
        raise ValueError('Unknown original chat for this project')
    chat = source.report
    if not any(_same_chat(row['source'], chat_id) for row in source.records):
        raise ValueError('Observed service chat does not match the selected source')
    issues, last = _compare(original, source)
    counts = Counter(issue['reason'] for issue in issues)
    registration = store.registry.get(project_id)
    action = 'review'
    if not counts:
        action = 'none'
    elif registration['enabled'] and chat['note_state'] != 'conflict':
        if set(counts) == {'pending'}:
            action = 'flush_daily_chat_notes'
        elif set(counts) == {'unverified'}:
            action = 'need_older'
        elif (auto_save_enabled(registration) and set(counts) == {'not_saved'}
              and last == len(source.saved) - 1 and not source.queued
              and all(k[0] == 'message_id' for k in original) and _selected(store, chat['service'])):
            action = 'catch_up_daily_chat'
    return dict(project_id=project_id, source_conversation_id=source_conversation_id,
                checked_count=len(original), matched_count=len(original) - len(issues),
                pending_count=counts['pending'], not_saved_count=counts['not_saved'], gap_count=counts['gap'],
                issues=issues, next_action=action, window_verified=not issues,
                complete_transcript_verified=False)
