"""Local Claude Desktop relay sessions, independent of daily read and service chat IDs."""
import re

from obsidian_agent.daily_chat import _state, policy_path
from obsidian_agent.project_identity import auto_save_enabled, resolve_project
from obsidian_agent.record_io import atomic, digest, encoded, read_json, recording_lock


def is_desktop(key):
    return isinstance(key, str) and bool(re.fullmatch(r'cd12-[a-f0-9]{32}', key))


def _marker(store, key):
    return _state(store, 'desktop-relay/' + key + '.json')


def issue(chat, source_project, context_key):
    """An exact, configured source was resolved. Persist no query, transcript or native ID."""
    if not chat.config_path.is_file() or read_json(chat.config_path).get('schema') != 1:
        return None
    store = chat.store
    binding = digest(encoded([store.project_id, 'claude', source_project]))
    key = 'cd12-' + digest(encoded([binding, context_key]))[:32]
    marker = _marker(store, key)
    expected = dict(schema=1, binding=binding)
    with recording_lock(store.vault):
        registration = resolve_project(store.vault, 'claude', source_project=source_project, project_id=store.project_id)
        if not registration or not auto_save_enabled(registration) or not policy_path(store.vault).is_file():
            return None
        if not marker.exists():
            atomic(marker, encoded(expected))
        elif read_json(marker) != expected:
            raise ValueError('Claude Desktop session binding changed')
    return key


def require_session(store, key):
    """Recheck the selected source on every write, including after a restart or restore."""
    if not is_desktop(key) or not policy_path(store.vault).is_file():
        raise ValueError('Resolve the selected Claude Desktop chat again')
    marker = _marker(store, key)
    pid = store.project_id
    source = read_json(policy_path(store.vault))['sources'].get(pid, {}).get('claude')
    if not marker.is_file():
        raise ValueError('Resolve with the same context conversation_key and source_project on this PC')
    registration = resolve_project(store.vault, 'claude', source_project=source, project_id=pid)
    if (not source or not registration or not auto_save_enabled(registration)
            or read_json(marker) != dict(schema=1, binding=digest(encoded([pid, 'claude', source])))):
        raise ValueError('Claude Desktop chat is no longer bound to this project')


def check_unbound_overlap(groups, pairs):
    """Matching text alone cannot identify a chat. Stop for an explicit URL binding."""
    from obsidian_agent.conversation_catalog import current_messages
    if not pairs:
        return
    for records in groups:
        if (any(r['source'].get('conversation_url') for r in records)
                or not any(is_desktop(r['source']['session_id']) for r in records)):
            continue
        visible = [m for _, _, m in current_messages(records)]
        for q, a in zip(visible, visible[1:]):
            if (q['role'] == 'user' and a['role'] == 'assistant' and (q['text'], a['text']) in pairs):
                raise ValueError('Possible unbound Claude Desktop pair; confirm the chat URL before importing')
