"""Follow observed service titles while keeping the original managed-note identity."""
import json
import os
from pathlib import Path
import re

from obsidian_agent.record_io import atomic, checked, digest, encoded, guarded_atomic, matching_generated, read_json
from obsidian_agent.project_identity import require_auto_save


def _check_desktop_binding(store, project, sid, anchor, url, revision):
    """Recheck an automatic first link under the receipt lock, after UI sampling."""
    from obsidian_agent.conversation_catalog import native_claude_chat
    from obsidian_agent.desktop_relay import require_session
    from obsidian_agent.project_identity import resolve_project
    require_session(store, sid)
    registration = resolve_project(store.vault, 'claude', source_project=project, project_id=store.project_id)
    if not registration or 'claude' not in registration['clients']:
        raise ValueError('Claude Desktop source changed')
    latest = None
    rows = store.list()
    for row in rows:
        src = row['source']
        if ((src.get('conversation_url') or '').lower() == url
                or native_claude_chat(src) == url.rsplit('/', 1)[1]):
            raise ValueError('Claude chat URL is already recorded')
        if src['client'] == 'mcp-chat' and src['session_id'] == sid:
            if src.get('conversation_url'):
                raise ValueError('Claude Desktop session is no longer unbound')
            if src['event_name'] == 'UserMessage':
                latest = row['record_id']
    if latest != anchor:
        raise ValueError('Claude Desktop question changed')
    # A second session may have saved the same question while the UI was sampled.
    if digest(encoded([r['receipt_sha256'] for r in rows])) != revision:
        raise ValueError('Claude Desktop candidates changed')


def observe_claude_title(vault, project_id, record_id, conversation_url, title, *,
                         auto_project=None, expected_revision=None, settings=None, automatic=False):
    """Attach an observed chat identity/title to a selected existing receipt."""
    from obsidian_agent.record_store import RecordStore
    from obsidian_agent.record_views import project_records
    from obsidian_agent.shared_work import project_lock
    if not isinstance(conversation_url, str) or not re.fullmatch(
            r'https://claude\.ai/chat/[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', conversation_url):
        raise ValueError('An observed Claude chat URL is required')
    if not isinstance(title, str) or not 0 < len(title.strip()) <= 500:
        raise ValueError('An observed title is required')
    url = conversation_url.lower()
    title = title.strip()
    store = RecordStore(vault, project_id)
    added = None
    automatic = automatic or auto_project is not None
    with project_lock(store.vault, '_mcp_chat_' + project_id):
        if automatic:
            require_auto_save(store)
        elif not store.registry.get(project_id)['enabled']:
            raise ValueError('Project recording is stopped')
        source = store.read(record_id)[0]['source']
        client, sid = source['client'], source['session_id']
        if not source['messages'] or not (source['kind'] == 'model_relay' and source.get('service', 'claude') == 'claude'
                or source['kind'] == 'history_import' and client == 'claude-history' and sid.lower() == url
                or (source['kind'], client) in (('import', 'claude'), ('desktop_snapshot', 'claude-desktop-chat'))
                and sid.lower() == url.rsplit('/',1)[1]):
            raise ValueError('Existing Claude Chat receipt required')
        history = [r for r in store.list() if r['source']['client'] == client and r['source']['session_id'] == sid]
        if any(r['source']['conversation_url'].lower() != url for r in history if r['source'].get('conversation_url')):
            raise ValueError('This recording session is already bound to another URL')
        latest = next((r['source'] for r in reversed(history) if r['source'].get('conversation_title')), {})
        if latest.get('conversation_url') != url or latest.get('conversation_title') != title:
            payload = dict(conversation_url=url, conversation_title=title, anchor_record=record_id)
            def check():
                require_auto_save(store)
                if auto_project is not None:
                    _check_desktop_binding(store, auto_project, sid, record_id, url, expected_revision)
            added = store.append(encoded(payload), dict(kind='conversation_metadata', client=client, service='claude',
                session_id=sid, event_name='ObservedTitle', event_id=history[-1]['record_id'],
                conversation_url=url, conversation_title=title, messages=[], coverage=['observed_title_and_url_only']),
                check_scope=check if automatic else None)
    result = project_records(vault, project_id)
    if added and settings is not None:
        from obsidian_agent.drive_sync import sync_desktop_delivery
        result['drive_sync'] = sync_desktop_delivery(settings, project_id, {'record_id': added['record_id']})
    return result


def codex_titles(session_ids):
    """Read only matching title entries from the desktop's optional local title index."""
    wanted = set(session_ids)
    if not wanted:
        return {}
    index = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex') / 'session_index.jsonl'
    titles = {}
    try:
        with index.open(encoding='utf-8') as file:
            for line in file:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                sid, title = entry.get('id'), entry.get('thread_name')
                if isinstance(sid, str) and sid in wanted and isinstance(title, str) and 0 < len(title.strip()) <= 500:
                    titles[sid] = title.strip()
    except (OSError, UnicodeError):
        pass
    return titles


def _move_and_relink(store, manifest, move):
    from obsidian_agent.vault_organization import retarget
    key, old, new = (move[k] for k in ('key', 'old', 'new'))
    entry = manifest['files'][key]
    before, after = [checked(store.area, store.vault / p) for p in (old, new)]
    archive = checked(store.area, store.area / '이전 자료/이전 대화 주소')
    folders = {store.area / '대화', store.area / '연결 대기'}
    if before.parent != after.parent and after.parent != archive and not {before.parent, after.parent} <= folders:
        raise ValueError('Title change must stay in the conversation folder')
    existing = before if before.exists() else after
    if not existing.is_file() or matching_generated(existing.read_bytes().decode('utf-8'), entry['generated'], at_start=True) is None:
        raise ValueError('Conversation changed during title update')
    if before.exists():
        after.parent.mkdir(parents=True, exist_ok=True)
        if after.exists() and not before.samefile(after):
            raise ValueError('Title destination occupied')
        if os.name == 'nt':
            os.rename(before, after)
        else:
            if not after.exists():
                os.link(before, after)
            before.unlink()

    entry.update(actual_path=new, auto_title_path=new)
    if 'title' in move:
        entry['service_title'] = move['title']
    for location in manifest['messages'].values():
        if location['note_path'] == old:
            location['note_path'] = new
    aliases = manifest.get('message_aliases', {})
    for address in list(aliases):
        if address.startswith(old + '#'):
            aliases[new + address[len(old):]] = aliases.pop(address)

    mapping = {old[:-3]: new[:-3]}
    managed = {e['actual_path']: e['generated'] for e in manifest['files'].values()}
    backups_by_area = {store.area: store._path('title-link-backups')}
    vault_backups = checked(store.vault, store.vault / '.obsidian_agent/title-link-backups')
    from obsidian_agent.record_store import RecordStore
    for registration in store.registry.list():
        if not registration['enabled'] or registration['project_id'] == store.project_id:
            continue
        other = RecordStore(store.vault, registration['project_id'])
        backups_by_area[other.area] = other._path('title-link-backups')
        path = other._path('views.json')
        if path.exists():
            managed.update((e['actual_path'], e['generated']) for e in read_json(path)['files'].values())
    visible = [p for p in store.vault.rglob('*.md') if not any(
        part.startswith('.') for part in p.relative_to(store.vault).parts)]
    names = {p.relative_to(store.vault).with_suffix('').as_posix() for p in visible} | set(mapping)
    warnings = []
    for path in visible:
        backups = (vault_backups if path.parent == store.vault else next(
            (directory for area, directory in backups_by_area.items() if path.is_relative_to(area)), None))
        if backups is None:
            continue
        rel = path.relative_to(store.vault).as_posix()
        try:
            raw = checked(store.vault, path).read_bytes()
            text = raw.decode('utf-8')
        except (OSError, ValueError):
            warnings.append('Could not check links in ' + rel)
            continue
        def links(fragment):
            return retarget(fragment, mapping, old if rel == new else rel, rel, names)
        if rel in managed:
            baseline = matching_generated(text, managed[rel])
            if baseline is None:
                continue
            prefix, suffix = text.split(baseline)
            updated = links(prefix) + baseline + links(suffix)
        else:
            updated = links(text)
        if text != updated:
            guarded_atomic(path, updated.encode('utf-8'), raw, backups)
    return warnings


def follow_titles(store, manifest, catalog, messages):
    journal = store._path('pending-title-move.json')
    warnings = []
    def finish(move):
        warnings.extend(_move_and_relink(store, manifest, move))
        atomic(store._path('views.json'), encoded(manifest))
        journal.unlink()
    def perform(move):
        atomic(journal, encoded(move))
        finish(move)
    if journal.exists():
        move = read_json(journal)
        old, new = (checked(store.area, store.vault / move[k]) for k in ('old', 'new'))
        if old.exists() and new.exists() and not old.samefile(new):
            # A new file took the destination before the rename. Re-plan a free name below.
            journal.unlink()
        else:
            finish(move)
    active = {chat['note_path'] for chat in catalog}
    paths = set(manifest['conversation_paths'].values())
    for key in paths - active:
        entry = manifest['files'].get(key)
        if not entry:
            continue
        old = entry['actual_path']
        path = checked(store.area, store.vault / old)
        if path.parent not in (store.area / '대화', store.area / '연결 대기') or not path.exists():
            continue
        locations = [messages[k]['note_path'] for k, loc in manifest['messages'].items()
                     if loc['note_path'] == old and k in messages]
        if not locations or not set(locations) <= active:
            continue
        if matching_generated(path.read_bytes().decode('utf-8'), entry['generated'], at_start=True) is None:
            continue
        archive = store.area / '이전 자료/이전 대화 주소'
        dest = archive / path.name
        counter = 2
        while dest.exists():
            dest = archive / f'{path.stem} ({counter}).md'
            counter += 1
        perform(dict(key=key, old=old, new=dest.relative_to(store.vault).as_posix()))
    reserved = {p.casefold() for p in active}
    for chat in catalog:
        pending = chat.get('link_pending')
        if chat['title_origin'] != '원래 제목' and not pending:
            continue
        key = chat['note_path']
        entry = manifest['files'].get(key)
        if not entry:
            continue
        old = entry['actual_path']
        if old != entry.get('auto_title_path', key):
            continue  # User moved this note in Obsidian.
        path = checked(store.area, store.vault / old)
        if not path.is_file():
            continue  # Normal projection recovers user renames by marker.
        title = chat['title']
        folder = path.parent
        if pending and folder == store.area / '대화':
            folder = store.area / '연결 대기'
        elif chat.get('conversation_url') and folder == store.area / '연결 대기':
            folder = store.area / '대화'
        if folder == path.parent and (pending or entry.get('service_title') == title or path.stem == title):
            if not pending:
                entry['service_title'] = title
            continue
        if matching_generated(path.read_bytes().decode('utf-8'), entry['generated'], at_start=True) is None:
            continue  # Normal projection reports the manual edit conflict.
        candidate = folder / (title + '.md')
        number = 2
        while candidate != path and (candidate.exists() or (
                candidate.relative_to(store.vault).as_posix().casefold() in reserved and
                candidate.relative_to(store.vault).as_posix().casefold() != key.casefold())):
            candidate = folder / f"{title} ({chat['service']} {number}).md"
            number += 1
        new = candidate.relative_to(store.vault).as_posix()
        if new != old:
            move = dict(key=key, old=old, new=new)
            if not pending:
                move['title'] = title
            perform(move)
        else:
            entry['service_title'] = title
    return warnings
