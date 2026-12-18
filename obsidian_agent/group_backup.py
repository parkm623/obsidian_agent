"""Export and replace only the group registry, never project records or Drive policy."""
import json
import re
import uuid
from pathlib import Path

from obsidian_agent.conversation_access import source_snapshot
from obsidian_agent.project_groups import ProjectGroups, _revision, _validate, chat_reference, commit_settings
from obsidian_agent.record_io import checked, digest, encoded, guarded_atomic, recording_lock


_FORMAT = 'obsidian-agent/project-groups'
_ROLLBACK_DIR = '.obsidian_agent/group-settings-backups'


def _backup_path(vault, value, *, reading=False):
    if not isinstance(value, (str, Path)):
        raise ValueError('Provide an absolute group settings JSON path')
    path = Path(value)
    if (not path.is_absolute() or '..' in path.parts or path.suffix.lower() != '.json'
            or any(':' in part for part in path.parts[1:])):
        raise ValueError('Provide an absolute group settings JSON path')
    path = checked(Path(path.anchor), path)
    undo = (reading and path.parent == vault / _ROLLBACK_DIR and
            re.fullmatch(r'[0-9a-f]{32}\.json', path.name))
    # Windows extended-length names can resolve to a different spelling of the same directory.
    if not undo and any(parent.exists() and parent.samefile(vault) for parent in path.parents):
        raise ValueError('Use a JSON file outside the vault or an existing restore backup')
    return path


def _counts(settings):
    return dict(group_count=len(settings['groups']), default_count=len(settings['defaults']))


def _backup_bytes(settings):
    return encoded(dict(format=_FORMAT, version=1, settings=settings, sha256=digest(encoded(settings))))


def _write_new(path, settings):
    if path.exists():
        raise ValueError('Select a new JSON file. Existing files cannot be overwritten')
    raw = _backup_bytes(settings)
    # expected=None also refuses a file created between the existence check and publication.
    guarded_atomic(path, raw, expected=None, backup_dir=path.parent)
    return dict(path=str(path), sha256=digest(raw), **_counts(settings))


def export_group_settings(vault, destination: str) -> dict:
    """Export only group names, IDs, selections, identity pins and defaults."""
    groups = ProjectGroups(vault)
    return _write_new(_backup_path(groups.vault, destination), groups._load())


def _decode(raw):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError('Duplicate group backup field')
        return obj

    return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique)


def _read_backup(path):
    # Validate and bind the preview to the same bytes, even if the path changes.
    raw = path.read_bytes()
    saved = _decode(raw)
    if (not isinstance(saved, dict) or set(saved) != {'format', 'version', 'settings', 'sha256'}
            or saved['format'] != _FORMAT or type(saved['version']) is not int or saved['version'] != 1):
        raise ValueError('Unsupported group settings backup format')
    settings = saved['settings']
    if saved['sha256'] != digest(encoded(settings)):
        raise ValueError('Group settings backup checksum mismatch')
    _validate(settings)
    return settings, digest(raw)


def _current_settings(groups):
    """Only malformed local JSON may be recovered. Path and I/O errors still abort."""
    path = checked(groups.vault, groups.path)
    empty = dict(schema=1, groups=[], defaults={})
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return empty, None
    try:
        data = _decode(raw)
        _validate(data)
    except (ValueError, RecursionError):
        return empty, raw
    return data, None


def _summary(group):
    if group is not None:
        members = group['members']
        visible = []
        for member in members:
            item = dict(project_id=member['project_id'], mode=member['mode'])
            if member['mode'] == 'selected':
                item['source_conversation_ids'] = [ref['source_conversation_id'] for ref in member['chat_refs']]
            visible.append(item)
        return dict(name=group['name'], members=visible, all_projects=sum(m['mode'] == 'all' for m in members),
                    selected_projects=sum(m['mode'] == 'selected' for m in members),
                    selected_chats=sum(len(m.get('chat_refs', [])) for m in members))


def _changes(current, incoming):
    old, new = ({g['group_id']: g for g in data['groups']} for data in (current, incoming))
    changes = dict(added=[], updated=[], removed=[], unchanged=[], default_changes=[])
    details = []
    for gid in sorted(old.keys() | new.keys()):
        before, after = old.get(gid), new.get(gid)
        if not before:
            action = 'added'
        elif not after:
            action = 'removed'
        elif before['name'] != after['name'] or before['members'] != after['members']:
            action = 'updated'
        else:
            action = 'unchanged'
        changes[action].append(gid)
        if action != 'unchanged':
            details.append(dict(group_id=gid, action=action, before=_summary(before), after=_summary(after)))
    for pid in sorted(current['defaults'].keys() | incoming['defaults'].keys()):
        previous, replacement = current['defaults'].get(pid), incoming['defaults'].get(pid)
        if previous != replacement:
            changes['default_changes'].append(dict(project_id=pid, before=previous, after=replacement))
    return changes, details


def _check_sources(vault, settings, registrations):
    """Verify all pins per project in one read. Stopped projects stay stopped."""
    projects = {p['project_id']: p for p in registrations}
    selections = {}
    for group in settings['groups']:
        for member in group['members']:
            refs = selections.setdefault(member['project_id'], [])
            refs.extend((group['group_id'], ref) for ref in member.get('chat_refs', []))
    warnings, versions = [], {}
    for pid, refs in selections.items():
        if pid not in projects:
            warnings.append(dict(project_id=pid, status='project_missing'))
            continue
        if not projects[pid]['enabled']:
            warnings.append(dict(project_id=pid, status='project_stopped'))
        if not refs:
            continue
        ids = sorted({ref['source_conversation_id'] for _, ref in refs})
        try:
            _, chats = source_snapshot(vault, pid, ids)
        except (OSError, ValueError):
            warnings.append(dict(project_id=pid, status='source_unavailable'))
            continue
        versions[pid] = {cid: [r['receipt_sha256'] for r in chat.sources] for cid, chat in chats.items()}
        for gid, ref in refs:
            cid = ref['source_conversation_id']
            if cid not in chats or chat_reference(chats[cid]) != ref:
                status = 'source_missing' if cid not in chats else 'source_identity_changed'
                warnings.append(dict(project_id=pid, group_id=gid, source_conversation_id=cid, status=status))
    return warnings, versions


def _prepare(groups, source):
    path = _backup_path(groups.vault, source, reading=True)
    incoming, sha256 = _read_backup(path)
    current, damaged = _current_settings(groups)
    registrations = groups.registry.list()
    warnings, versions = _check_sources(groups.vault, incoming, registrations)
    blockers = [w for w in warnings if w['status'] != 'project_stopped']
    if damaged is not None:
        warnings.append(dict(status='current_settings_invalid', sha256=digest(damaged), action='replace_all'))
    changes, details = _changes(current, incoming)
    token = digest(encoded([str(groups.vault), str(path), sha256, current, registrations, warnings, versions]))
    report = dict(can_restore=not blockers, preview_token=token, sha256=sha256, warnings=warnings,
                  blockers=blockers, changes=changes, group_changes=details, **_counts(incoming))
    return report, current, incoming, registrations, damaged


def preview_group_restore(vault, source: str) -> dict:
    """Preview the complete replacement without creating any files or registrations."""
    return _prepare(ProjectGroups(vault), source)[0]


def _recover_damaged(groups, damaged, incoming, registrations):
    """A malformed registry cannot go through commit_settings' normal JSON comparison."""
    with recording_lock(groups.vault):
        path = checked(groups.vault, groups.path)
        if not path.exists() or path.read_bytes() != damaged or groups.registry.list() != registrations:
            raise ValueError('Settings or project registrations changed. Preview again')
        backup = checked(groups.vault, groups.vault / _ROLLBACK_DIR / (uuid.uuid4().hex + '.damaged'))
        guarded_atomic(backup, damaged, expected=None, backup_dir=backup.parent)
        groups._save(incoming)
        return str(backup)


def restore_group_settings(vault, source: str, preview_token: str) -> dict:
    """Recheck the preview, retain a recovery copy, and publish the entire replacement."""
    groups = ProjectGroups(vault)
    report, current, incoming, registrations, damaged = _prepare(groups, source)
    if not report['can_restore']:
        raise ValueError('Group restore blocked. Resolve missing or changed sources and preview again')
    if preview_token != report['preview_token']:
        raise ValueError('Group restore preview expired. Preview the replacement again')

    # Never resurrect a previously issued page cursor or search hit, even on undo.
    for group in incoming['groups']:
        group['version'] = uuid.uuid4().int
        group['revision'] = _revision(group)
    rollback = damaged_path = None
    if damaged is not None:
        damaged_path = _recover_damaged(groups, damaged, incoming, registrations)
    else:
        if groups.path.exists():
            path = checked(groups.vault, groups.vault / _ROLLBACK_DIR / (uuid.uuid4().hex + '.json'))
            rollback = _write_new(path, current)['path']
        commit_settings(groups, current, incoming, registrations)
    return dict(restored=True, rollback_path=rollback, damaged_path=damaged_path,
                warnings=report['warnings'], **_counts(incoming))
