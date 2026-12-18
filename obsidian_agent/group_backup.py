"""Portable group settings and reserved display numbers, separate from project records."""
import json
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from obsidian_agent import display_numbers
from obsidian_agent.conversation_access import source_snapshot
from obsidian_agent.project_groups import ProjectGroups, _revision, _validate, chat_reference
from obsidian_agent.record_io import atomic, checked, digest, encoded, guarded_atomic, recording_lock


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


def _counts(settings, numbers):
    return dict(groups_included=settings is not None, numbers_included=numbers is not None,
                group_count=len(settings['groups']) if settings else 0,
                default_count=len(settings['defaults']) if settings else 0,
                project_number_count=len(numbers['projects']) if numbers else 0,
                chat_number_count=sum(map(len, numbers['chats'].values())) if numbers else 0)


def _backup_bytes(settings, numbers=None):
    if numbers is None:
        return encoded(dict(format=_FORMAT, version=1, settings=settings, sha256=digest(encoded(settings))))
    payload = dict(settings=settings, display_numbers=numbers)
    return encoded(dict(format=_FORMAT, version=2, **payload, sha256=digest(encoded(payload))))


def _write_new(path, raw):
    if path.exists():
        raise ValueError('Select a new JSON file. Existing files cannot be overwritten')
    # expected=None also refuses a file created between the existence check and publication.
    guarded_atomic(path, raw, expected=None, backup_dir=path.parent)
    return str(path)


def _optional_bytes(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _snapshot_bytes(groups, include_numbers=True):
    """Take the same read-only snapshot for export and Drive, without allocating numbers."""
    group_path = checked(groups.vault, groups.path)
    group_raw = _optional_bytes(group_path)
    number_raw = None
    if include_numbers:
        number_path = display_numbers._path(groups.vault)
        number_raw = _optional_bytes(number_path)
    settings = numbers = None
    if group_raw is not None:
        settings = _decode(group_raw)
        _validate(settings)
    if number_raw is not None:
        numbers = _decode(number_raw)
        display_numbers.validate_numbers(numbers)
    elif settings is None:
        settings = dict(schema=1, groups=[], defaults={})
    if (_optional_bytes(group_path) != group_raw
            or include_numbers and _optional_bytes(number_path) != number_raw):
        raise ValueError('Group settings or numbers changed during export. Retry the snapshot')
    return _backup_bytes(settings, numbers)


def export_group_settings(vault, destination: str, include_numbers=True) -> dict:
    """Export both registries by default. A group-only v1 file remains available."""
    if type(include_numbers) is not bool:
        raise ValueError('include_numbers must be a boolean')
    groups = ProjectGroups(vault)
    path = _backup_path(groups.vault, destination)
    raw = _snapshot_bytes(groups, include_numbers)
    saved = _decode(raw)
    return dict(path=_write_new(path, raw), sha256=digest(raw), version=saved['version'],
                **_counts(saved['settings'], saved.get('display_numbers')))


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
    if (not isinstance(saved, dict) or saved.get('format') != _FORMAT
            or type(saved.get('version')) is not int or saved['version'] not in (1, 2)):
        raise ValueError('Unsupported group settings backup format')
    combined = saved['version'] == 2
    fields = {'format', 'version', 'settings', 'sha256'}
    if combined:
        fields.add('display_numbers')
    if set(saved) != fields:
        raise ValueError('Unexpected settings backup fields')
    settings = saved['settings']
    numbers = saved.get('display_numbers')
    payload = dict(settings=settings, display_numbers=numbers) if combined else settings
    if saved['sha256'] != digest(encoded(payload)):
        raise ValueError('Group settings backup checksum mismatch')
    if combined:
        display_numbers.validate_numbers(numbers)
    if not combined or settings is not None:
        _validate(settings)
    return settings, numbers, digest(raw)


@dataclass
class _Local:
    path: Path
    raw: bytes | None
    data: dict | None

    @property
    def damaged(self):
        return self.raw is not None and self.data is None

    @property
    def sha(self):
        return digest(self.raw) if self.raw is not None else None


def _current(path, validate):
    """I/O errors abort. Malformed files can be preserved and replaced after preview."""
    raw = _optional_bytes(path)
    data = None
    if raw is not None:
        try:
            data = _decode(raw)
            validate(data)
        except (ValueError, RecursionError):
            data = None
    return _Local(path, raw, data)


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


def _merge_numbers(local, incoming):
    """Extend compatible prefixes. Never reassign a number, even for a retired ID."""
    if incoming is None:
        return None, None, []
    local = local or display_numbers.number_registry({}, {})
    conflicts = []
    additions = []
    counts = dict(added_project_count=0, added_chat_count=0, retained_project_count=0, retained_chat_count=0)

    def merge(current, saved, pid=None):
        kind = 'project' if pid is None else 'chat'
        owners = {value: key for key, value in current.items()}
        counts['retained_' + kind + '_count'] += len(current.keys() - saved.keys())
        for key, number in saved.items():
            ref = dict(project_id=key) if pid is None else dict(project_id=pid, source_conversation_id=key)
            if current.get(key, number) != number or owners.get(number, key) != key:
                conflicts.append(dict(status='number_conflict', kind=kind, **ref, backup_number=number,
                                      current_number=current.get(key), current_owner=owners.get(number)))
            elif key not in current:
                counts['added_' + kind + '_count'] += 1
                additions.append(dict(**ref, number=number))
        return {**current, **saved}

    projects = merge(local['projects'], incoming['projects'])
    chats = {pid: merge(local['chats'].get(pid, {}), incoming['chats'].get(pid, {}), pid)
             for pid in projects}
    merged = None if conflicts else display_numbers.number_registry(projects, chats)
    return merged, dict(**counts, additions=additions), conflicts


@dataclass
class _Restore:
    report: dict
    source: Path
    registrations: list
    current: _Local | None
    numbers: _Local | None
    incoming: dict | None
    merged: dict | None


def _prepare(groups, source):
    path = _backup_path(groups.vault, source, reading=True)
    incoming, numbers, sha256 = _read_backup(path)
    current = (_current(checked(groups.vault, groups.path), _validate) if incoming is not None else None)
    local = (_current(display_numbers._path(groups.vault), display_numbers.validate_numbers)
             if numbers is not None else None)
    merged, number_changes, conflicts = _merge_numbers(local.data if local else None, numbers)
    registrations = groups.registry.list()
    empty = dict(schema=1, groups=[], defaults={})
    warnings, versions = _check_sources(groups.vault, incoming or empty, registrations)
    blockers = [w for w in warnings if w['status'] != 'project_stopped'] + conflicts
    for state, code in ((current, 'current_settings_invalid'), (local, 'current_numbers_invalid')):
        if state and state.damaged:
            warnings.append(dict(status=code, sha256=state.sha, action='replace_all'))
    changes, details = _changes(current.data if current and current.data else empty, incoming or empty)
    fingerprints = [item.sha if item else None for item in (current, local)]
    token = digest(encoded([str(groups.vault), str(path), sha256, fingerprints, registrations, warnings, versions]))
    report = dict(can_restore=not blockers, preview_token=token, sha256=sha256, warnings=warnings,
                  blockers=blockers, changes=changes, group_changes=details, number_changes=number_changes,
                  **_counts(incoming, numbers))
    return _Restore(report, path, registrations, current, local, incoming, merged)


def preview_group_restore(vault, source: str) -> dict:
    """Preview group replacement, preserved reservations and number conflicts without writing."""
    return _prepare(ProjectGroups(vault), source).report


def _recovery_copy(vault, raw, suffix):
    path = checked(vault, vault / _ROLLBACK_DIR / (uuid.uuid4().hex + suffix))
    return _write_new(path, raw)


def _save_previous(vault, plan):
    rollback = None
    damaged = {}
    for state, name in ((plan.current, 'damaged_path'), (plan.numbers, 'damaged_numbers_path')):
        damaged[name] = (_recovery_copy(vault, state.raw, '.damaged') if state and state.damaged else None)
    groups = plan.current.data if plan.current else None
    numbers = plan.numbers.data if plan.numbers else None
    if groups is not None or numbers is not None:
        if groups is None and plan.current and plan.current.raw is None:
            # No previous group file. Undo should remove groups introduced by this restore.
            groups = dict(schema=1, groups=[], defaults={})
        rollback = _recovery_copy(vault, _backup_bytes(groups, numbers), '.json')
    return dict(rollback_path=rollback, **damaged)


def _check_unchanged(groups, plan):
    if groups.registry.list() != plan.registrations:
        raise ValueError('Project registrations changed. Preview again')
    for state in (plan.current, plan.numbers):
        if state and _optional_bytes(checked(groups.vault, state.path)) != state.raw:
            raise ValueError('Settings or numbers changed. Preview again')
    source = _backup_path(groups.vault, plan.source, reading=True)
    if digest(source.read_bytes()) != plan.report['sha256']:
        raise ValueError('Backup changed. Preview again')


def _publish(groups, plan):
    """Write reservations first. Never widen a group if publishing numbers fails."""
    state = plan.numbers
    replacement = encoded(plan.merged) if state and state.data != plan.merged else None
    if replacement is not None:
        atomic(state.path, replacement)
    try:
        if plan.incoming is not None:
            groups._save(plan.incoming)
    except Exception:
        if replacement is not None:
            # Undo our own write only. A separate editor's newer data must survive.
            if _optional_bytes(checked(groups.vault, state.path)) != replacement:
                raise ValueError('Number file changed during restore. Review the safety copies')
            if state.raw is None:
                state.path.unlink()
            else:
                atomic(state.path, state.raw)
        raise


def restore_group_settings(vault, source: str, preview_token: str) -> dict:
    """Revalidate the preview, save recovery copies, then publish under one writer lock."""
    groups = ProjectGroups(vault)
    plan = _prepare(groups, source)
    report = plan.report
    if not report['can_restore']:
        raise ValueError('Restore blocked. Check group sources and number conflicts')
    if preview_token != report['preview_token']:
        raise ValueError('Group restore preview expired. Preview the replacement again')

    # Never resurrect a previously issued page cursor or search hit, even on undo.
    if plan.incoming is not None:
        for group in plan.incoming['groups']:
            group['version'] = uuid.uuid4().int
            group['revision'] = _revision(group)
    with recording_lock(groups.vault):
        _check_unchanged(groups, plan)
        copies = _save_previous(groups.vault, plan)
        # Editors outside the recording service do not participate in its lock.
        _check_unchanged(groups, plan)
        _publish(groups, plan)
    return dict(restored=True, numbers_restored=plan.merged is not None, **copies,
                warnings=report['warnings'], **_counts(plan.incoming, plan.merged))
