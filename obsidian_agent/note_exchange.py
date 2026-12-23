"""Optional per-device file sync, isolated from the immutable conversation log."""
from collections import defaultdict
from pathlib import Path

from obsidian_agent import note_files, note_history, note_transport
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import atomic, checked, digest, encoded, guarded_atomic, read_json, recording_lock


def _state(vault, pid, folder):
    path = checked(vault, vault / '.obsidian_agent/drive-sync/notes' / (pid + '.json'))
    if not path.exists():
        return path, dict(schema=1, project_id=pid, folder=folder, commits={}, base={})
    data = read_json(path)
    if (data.pop('checksum', None) != digest(encoded(data)) or data['schema'] != 1
            or data['project_id'] != pid or data['folder'] != folder
            or not isinstance(data['commits'], dict) or not isinstance(data['base'], dict)):
        raise ValueError('Invalid note sync state')
    return path, data


def _variants(commits, key, refs):
    return {commits[ref]['entries'][key]['sha']: ref for ref in sorted(refs)}


def _outgoing(local, base, heads, commits, dirty):
    changes = {}
    for key, raw in local.items():
        previous = base.get(key)
        if raw is note_files.UNCHANGED:
            continue
        if not previous and key not in dirty and key.startswith('memo/') and not raw:
            # A freshly projected conversation has an empty placeholder, not an edit.
            continue
        sha = digest(raw)
        if previous and previous['sha'] == sha and key not in dirty:
            continue
        parents = previous['heads'] if previous else []
        live = heads.get(key, set())
        if sha in _variants(commits, key, live) and not (
                len(parents) > 1 and set(parents) == live):
            continue
        # Unseen edits are siblings, never superseded by the local change.
        changes[key] = raw, parents
    return changes


def _conflict_path(vault, project, key, sha, titles):
    # Keep copies outside projects/ so they cannot echo back as new files.
    if key.startswith('memo/'):
        label = titles[key][:32] + ' 내 메모'
        suffix = '.md'
    else:
        name = Path(key)
        label, suffix = name.stem[:48], name.suffix
    filename = f'{label} ({digest(key.encode())[:10]}-{sha[:14]}){suffix}'
    path = vault / '동기화 충돌' / project / filename
    for i in range(100):
        dest = checked(vault, path if not i else path.with_stem(f'{path.stem} ({i})'))
        if not dest.exists():
            return dest
        # A person may have annotated an earlier conflict copy. Preserve it in place.
        if dest.is_file() and dest.stat().st_size <= note_files.MAX_BYTES and digest(dest.read_bytes()) == sha:
            return None
    raise ValueError('Too many edited conflict copies')


def _plan(vault, project, local, base, heads, commits, titles):
    requests = defaultdict(set)
    writes, copies, adopted = {}, {}, {}
    conflicts = deferred = 0
    for key, refs in sorted(heads.items()):
        raw = local.get(key)
        if raw is note_files.UNCHANGED:
            continue
        if raw is None and key.startswith('memo/'):
            # E.g. the chat has not arrived yet or its generated view requires review.
            deferred += 1
            continue
        versions = _variants(commits, key, refs)
        current = digest(raw) if raw is not None else None
        if raw is None and key in base:
            # Local deletes and renames do not erase another PC's copy or resurrect on this PC.
            base[key]['sha'] = None  # Recreating the file is an explicit edit, even with identical bytes.
            if base[key]['heads'] == sorted(refs):
                continue
            chosen = None
        else:
            chosen = current if current in versions else min(versions)
            if chosen != current:
                requests[versions[chosen]].add(key)
                writes[key] = chosen
            adopted[key] = dict(sha=chosen, heads=sorted(refs))
        if len(versions) > 1 or chosen is None:
            conflicts += 1
            for sha in versions.keys() - {chosen}:
                path = _conflict_path(vault, project, key, sha, titles)
                if path is not None:
                    requests[versions[sha]].add(key)
                    copies[key, sha] = path
    return requests, writes, copies, adopted, conflicts, deferred


def _checkpoint(vault, path, state, original):
    checksum = digest(encoded(state))
    if checksum != original:
        atomic(checked(vault, path), encoded(dict(state, checksum=checksum)))
    return checksum


def _exchange(vault, store, folder, pid, row):
    path, state = _state(vault, pid, folder)
    original = digest(encoded(state))
    base, commits = state['base'], state['commits']
    heads = note_history.load_heads(store, pid, commits)
    dirty = set(state.pop('dirty', []))
    stamps = {key: stamp for key, stamp in state.get('stamps', {}).items()
              if key not in dirty and key in base and base[key]['sha'] is not None
              and len(heads.get(key, ())) == 1 and base[key]['heads'] == sorted(heads[key])}
    titles = {}
    with recording_lock(vault):
        if ProjectRegistry(vault).get(pid) != row:
            raise ValueError('Changed note scope')
        local = note_files.scan(vault, pid, stamps=stamps, titles=titles)
    note_history.ensure_distinct(local.keys() | heads.keys())
    for key in (dirty & heads.keys()) - local.keys():
        base.setdefault(key, dict(sha=None, heads=[]))
    changes = _outgoing(local, base, heads, commits, dirty)
    if changes:
        # A lost acknowledgement must not turn a later local undo into a remote-only change.
        state['dirty'] = sorted(dirty | changes.keys())
        original = _checkpoint(vault, path, state, original)
        del state['dirty']
    note_history.publish(store, pid, commits, heads, changes)
    plan = _plan(vault, row['project_name'], local, base, heads, commits, titles)
    requests, writes, copies, adopted, conflicts, deferred = plan
    incoming = note_history.read_versions(store, pid, commits, requests)
    with recording_lock(vault):
        if ProjectRegistry(vault).get(pid) != row:
            raise ValueError('Changed note scope')
        for item, dest in copies.items():
            guarded_atomic(checked(vault, dest), incoming[item], None,
                           checked(vault, vault / '.obsidian_agent/note-backups'))
        for key, sha in writes.items():
            note_files.apply(vault, pid, key, incoming[key, sha], local.get(key))
        base.update(adopted)
        state['stamps'] = {k: stamp for k, stamp in stamps.items() if k not in writes}
        _checkpoint(vault, path, state, original)
    return dict(status='pending' if deferred else 'conflict' if conflicts else 'synced',
                uploaded=len(changes), downloaded=len(writes), conflicts=conflicts, deferred=deferred)


def exchange(vault, drive, selected):
    """Run under the Drive lock, after the conversation checkpoint is durable."""
    results = {}
    try:
        store = note_transport.Store(drive, selected)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError):
        return dict(status='pending', reason='note_catalog')
    for pid, row in selected.items():
        try:
            results[pid] = _exchange(vault, store, drive.folder_id, pid, row)
        except note_files.NoteSizeError:
            results[pid] = dict(status='pending', reason='size_limit')
        except note_files.NotePathConflict:
            results[pid] = dict(status='conflict', reason='path_conflict')
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError):
            # Do not disclose note text, paths or remote error bodies to the AI client.
            results[pid] = dict(status='pending', reason='note_transfer')
    statuses = {r['status'] for r in results.values()}
    return dict(status='pending' if 'pending' in statuses else 'conflict' if 'conflict' in statuses else 'synced',
                projects=results)
