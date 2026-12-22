"""Plan local bindings and publish synchronized settings under the caller's recording lock."""
from dataclasses import dataclass
from pathlib import Path
import uuid

from obsidian_agent import display_numbers
from obsidian_agent.daily_chat import policy_path
from obsidian_agent.drive_backup import _policy_path, load_policy
from obsidian_agent.group_backup import _check_sources, _merge_numbers
from obsidian_agent.project_groups import ProjectGroups, _revision, _validate
from obsidian_agent.record_io import atomic, checked, digest, encoded, read_json
from obsidian_agent.restore_archive import _parts
from obsidian_agent.restore_vault import _validate_sources, validate_roots
from obsidian_agent.sync_records import apply_records
from obsidian_agent.sync_settings import canonical_group, portable_settings, validate_settings


@dataclass(frozen=True)
class _Plan:
    vault: Path
    previous: list
    registrations: list
    updates: list
    selected_groups: dict
    new_areas: list


def _available(vault, area):
    path = checked(vault, area)
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise ValueError('Cannot adopt unregistered local project contents')


def _preserve_destination(existing, incoming):
    if incoming is None or existing and any(
            existing[k] != incoming[k] for k in ('folder_id', 'automation_id')):
        raise ValueError('Existing Drive backup destination must be changed locally')
    return {**(existing or {}), **incoming}


def _registrations(vault, rows, current, merged, roots):
    originals = {r['project_id']: r for r in rows}
    if len(originals) != len(rows) or merged.keys() & originals.keys() != current.keys():
        raise ValueError('Project already registered outside synchronization scope')
    if not current.keys() <= merged.keys():
        raise ValueError('Synchronization cannot remove projects')
    paths = validate_roots(vault, {} if roots is None else roots, merged)
    local_names = [_parts(r['project_name']) for r in rows if r['project_id'] not in merged]
    new_areas = []
    updated = originals.copy()
    for pid, incoming in merged.items():
        previous = originals.get(pid, {})
        if previous.get('drive_paused', False):
            raise ValueError('Cannot apply synchronized settings to a locally paused project')
        root = previous.get('project_root')
        if previous:
            if any(previous[k] != incoming[k] for k in ('project_name', 'activated_at')):
                raise ValueError('Project identity changed during synchronization')
        else:
            name = _parts(incoming['project_name'])
            if any(name[:len(local)] == local or local[:len(name)] == name for local in local_names):
                raise ValueError('Project name overlaps a local-only project')
            area = vault / 'projects' / incoming['project_name']
            _available(vault, area)
            new_areas.append(area)
        if pid in paths:
            if (root and Path(root) != paths[pid]) or not set(incoming['clients']) <= {'codex', 'claude'}:
                raise ValueError('Conflicting project workspace binding')
            for other, row in originals.items():
                if other != pid and row.get('project_root'):
                    existing = Path(row['project_root'])
                    if paths[pid].is_relative_to(existing) or existing.is_relative_to(paths[pid]):
                        raise ValueError('Workspace overlaps another local project')
            root = str(paths[pid])
        if current.get(pid) == incoming and root == previous.get('project_root'):
            continue
        row = dict(previous, **incoming, project_root=root, vault_root=str(vault))
        if 'drive_backup' in row:
            row['drive_backup'] = _preserve_destination(previous.get('drive_backup'), incoming.get('drive_backup'))
        if 'relay_sources' not in incoming:
            row.pop('relay_sources', None)
        row.pop('revision', None)
        row['revision'] = digest(encoded(row))
        updated[pid] = row
    _validate_sources({pid: row.get('relay_sources', {}) for pid, row in updated.items()})
    return list(updated.values()), new_areas


def _group_update(live, current, merged, base):
    existing = {g['group_id']: g for g in live['groups']}
    selected = {g['group_id'] for g in current['groups']}
    incoming = {g['group_id']: g for g in merged['groups']}
    old = {g['group_id'] for g in base['groups']['groups']} if base else set()
    excluded = existing.keys() - selected
    if excluded & (incoming.keys() | old):
        raise ValueError('Group crosses the local synchronization scope')
    defaults = {pid: gid for pid, gid in live['defaults'].items() if gid in excluded}
    if defaults.keys() & merged['defaults'].keys():
        raise ValueError('Existing default points to a local-only group')
    updated = []
    for gid in [*existing, *sorted(incoming.keys() - existing.keys())]:
        if gid in excluded:
            updated.append(existing[gid])
        elif gid in incoming:
            if gid in existing and canonical_group(existing[gid]) == incoming[gid]:
                updated.append(existing[gid])
            else:
                # Never revive another machine's previously issued cursor or revision.
                group = dict(incoming[gid], version=uuid.uuid4().int)
                group['revision'] = _revision(group)
                updated.append(group)
    result = dict(schema=1, groups=updated, defaults={**defaults, **merged['defaults']})
    _validate(result)
    return result


def plan_settings(vault, current_portable, merged_portable, project_roots=None, *, base=None):
    groups = ProjectGroups(vault)
    vault = groups.vault
    current, merged = validate_settings(current_portable), validate_settings(merged_portable)
    if portable_settings(vault, current['projects']) != current:
        raise ValueError('Local settings changed during synchronization')
    previous = groups.registry.list()
    rows, new_areas = _registrations(vault, previous, current['projects'], merged['projects'], project_roots)
    updates = []

    def schedule(path, value):
        path = checked(vault, path)
        updates.append((path, path.read_bytes() if path.exists() else None, encoded(value)))

    if current['daily'] != merged['daily']:
        if merged['daily'] is None:
            raise ValueError('Cannot remove a local daily policy')
        path = policy_path(vault)
        daily = read_json(path) if path.exists() else dict(schema=1, sources={
            r['project_id']: r['relay_sources'] for r in previous if r.get('relay_sources')})
        sources = {pid: values for pid, values in daily['sources'].items() if pid not in merged['projects']}
        sources.update(merged['daily']['sources'])
        _validate_sources(sources)
        schedule(path, dict(daily, sources=sources))
    if current['drive'] != merged['drive']:
        schedule(_policy_path(vault), _preserve_destination(load_policy(vault), merged['drive']))
    for pid in merged['mcp_chat'].keys() - current['mcp_chat'].keys():
        area = vault / 'projects' / merged['projects'][pid]['project_name']
        schedule(area / '.obsidian_agent/records/mcp-chat.json', {'schema': 1})
    if current['numbers'] != merged['numbers']:
        numbers, _, conflicts = _merge_numbers(current['numbers'], merged['numbers'])
        if conflicts or numbers != merged['numbers']:
            raise ValueError('Conflicting or lost fixed number reservations')
        schedule(display_numbers._path(vault), numbers)
    live = groups._load()
    desired = _group_update(live, current['groups'], merged['groups'], base)
    if live != desired:
        schedule(groups.path, desired)
    return _Plan(vault, previous, rows, updates, merged['groups'], new_areas)


def apply_settings(vault, plan, record_plan):
    """Caller holds recording_lock. Replan after interruptions, including partially added records."""
    groups = ProjectGroups(vault)
    if groups.vault != plan.vault or groups.registry.list() != plan.previous:
        raise ValueError('Project registry changed during synchronization')
    for area in plan.new_areas:
        _available(plan.vault, area)
    for path, expected, _ in plan.updates:
        checked(plan.vault, path)
        if (path.read_bytes() if path.exists() else None) != expected:
            raise ValueError('Settings changed during synchronization')
    if plan.previous != plan.registrations:
        groups.registry._save(plan.registrations)
    touched = apply_records(plan.vault, record_plan)
    if touched or any(path == groups.path for path, _, _ in plan.updates):
        warnings, _ = _check_sources(plan.vault, plan.selected_groups, plan.registrations)
        if any(warning['status'] != 'project_stopped' for warning in warnings):
            raise ValueError('Selected source conversation is missing or its identity changed')
    for path, expected, raw in plan.updates:
        if (path.read_bytes() if path.exists() else None) != expected:
            raise ValueError('Concurrent settings edit during synchronization')
        atomic(checked(plan.vault, path), raw)
    return touched
