"""Canonical, read-only settings snapshots and three-way merges for Drive synchronization."""
from copy import deepcopy
from datetime import datetime

from obsidian_agent import display_numbers
from obsidian_agent.daily_chat import policy_path
from obsidian_agent.drive_backup import _identifier, load_policy
from obsidian_agent.group_backup import _merge_numbers
from obsidian_agent.portable_backup import _recording_preferences, _registration
from obsidian_agent.project_groups import (ProjectGroups, _check_reused_ids, _revision, _valid_id,
                                            _validate as validate_groups)
from obsidian_agent.project_identity import valid_service
from obsidian_agent.record_io import checked, read_json
from obsidian_agent.restore_archive import _parts
from obsidian_agent.restore_vault import _validate_sources
from obsidian_agent.shared_work import _project_name


_POLICY = {'schema', 'provider', 'enabled', 'default_for_new_projects', 'folder_id', 'automation_id'}
_PROJECT = {'schema', 'project_id', 'project_name', 'clients', 'enabled', 'activated_at', 'intervals'}
_ABSENT = object()


def empty_settings():
    return dict(schema=1, projects={}, mcp_chat={}, daily=None, drive=None,
                groups=dict(schema=1, groups=[], defaults={}), numbers=display_numbers.number_registry({}, {}))


def canonical_group(group):
    # Restore deliberately invalidates local search cursors by changing the version.
    result = dict(group, version=1)
    result['revision'] = _revision(result)
    return result


def _local_config(path, *, schema_required):
    data = read_json(path)
    if not isinstance(data, dict):
        raise ValueError('Invalid local configuration')
    schema = data.get('schema', None if schema_required else 1)
    if type(schema) is not int or schema != 1:
        raise ValueError('Unsupported local configuration')
    return data


def portable_settings(vault, project_ids):
    """Only include complete in-scope groups. Fixed number reservations remain vault-wide."""
    groups = ProjectGroups(vault)
    scope = set(project_ids)
    result = empty_settings()
    projects = result['projects']
    for row in groups.registry.list():
        pid = row['project_id']
        if pid not in scope:
            continue
        if pid in projects:
            raise ValueError('Duplicate project registration')
        portable = _registration(row)
        for key in ('project_root', 'vault_root', 'revision'):
            del portable[key]
        projects[pid] = portable
        path = checked(groups.vault, groups.registry.area(pid) / '.obsidian_agent/records/mcp-chat.json')
        if path.exists():
            _local_config(path, schema_required=True)
            result['mcp_chat'][pid] = {'schema': 1}
    path = policy_path(groups.vault)
    if path.exists():
        saved = _local_config(path, schema_required=False)
        if not isinstance(saved.get('sources'), dict):
            raise ValueError('Invalid daily chat policy')
        result['daily'] = dict(schema=1, sources={k: v for k, v in saved['sources'].items() if k in projects})
    policy = load_policy(groups.vault)
    if policy:
        result['drive'] = {key: policy[key] for key in _POLICY}
    saved = groups._load()
    selected = {g['group_id']: canonical_group(g) for g in saved['groups']
                if all(m['project_id'] in projects for m in g['members'])}
    result['groups'] = dict(schema=1, groups=[selected[gid] for gid in sorted(selected)],
                            defaults={pid: gid for pid, gid in saved['defaults'].items() if gid in selected})
    result['numbers'] = display_numbers.number_registry(*display_numbers.read_numbers(groups.vault))
    return validate_settings(result)


def _shape(data, keys):
    if (not isinstance(data, dict) or set(data) != keys or type(data.get('schema')) is not int
            or data['schema'] != 1):
        raise ValueError('Unknown settings schema or fields')


def _stamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError('Expected a timestamp with an offset')
    return stamp


def _drive(data):
    if data['provider'] != 'google_drive' or type(data['enabled']) is not bool:
        raise ValueError('Invalid Drive policy')
    _identifier(data['folder_id'])
    _identifier(data['automation_id'])


def _project(pid, row):
    optional = set(row) & {'relay_sources', 'drive_backup'}
    _shape(row, _PROJECT | optional | _recording_preferences(row).keys())
    name = _project_name(row['project_name'])
    parts = _parts(name)
    clients = row['clients']
    if (not _valid_id(pid) or row['project_id'] != pid or name != row['project_name']
            or any(part.startswith('.') for part in parts) or type(row['enabled']) is not bool
            or not isinstance(clients, list) or not clients or not all(map(valid_service, clients))
            or sorted(set(clients)) != clients or len(clients) > 1 and set(clients) != {'codex', 'claude'}):
        raise ValueError('Invalid synchronized project')
    intervals = row['intervals']
    if not isinstance(intervals, list) or not intervals:
        raise ValueError('Missing project recording intervals')
    previous = _stamp(row['activated_at'])
    for i, span in enumerate(intervals):
        if (not isinstance(span, dict) or set(span) != {'start', 'end'} or _stamp(span['start']) < previous
                or (span['end'] is None) != (i == len(intervals) - 1 and row['enabled'])):
            raise ValueError('Invalid project recording interval')
        if span['end'] is not None:
            previous = _stamp(span['end'])
            if previous < _stamp(span['start']):
                raise ValueError('Invalid project interval end')
    if 'drive_backup' in row:
        enrollment = row['drive_backup']
        if set(enrollment) != {'provider', 'enabled', 'folder_id', 'automation_id', 'enrolled_at'}:
            raise ValueError('Unexpected project enrollment fields')
        _drive(enrollment)
        _stamp(enrollment['enrolled_at'])
    return parts


def validate_settings(data):
    """Reject unknown fields and any references outside the synchronized registrations."""
    try:
        _shape(data, set(empty_settings()))
        rows, chat = data['projects'], data['mcp_chat']
        if not isinstance(rows, dict) or not isinstance(chat, dict) or not chat.keys() <= rows.keys():
            raise ValueError('Invalid project scope')
        if len({_project(pid, row) for pid, row in rows.items()}) != len(rows):
            raise ValueError('Duplicate project name')
        for config in chat.values():
            _shape(config, {'schema'})
        _validate_sources({pid: row.get('relay_sources', {}) for pid, row in rows.items()})
        if data['drive'] is not None:
            _shape(data['drive'], _POLICY)
            _drive(data['drive'])
            if type(data['drive']['default_for_new_projects']) is not bool:
                raise ValueError('Invalid Drive registration default')
        if data['daily'] is not None:
            _shape(data['daily'], {'schema', 'sources'})
            sources = data['daily']['sources']
            if not isinstance(sources, dict) or not sources.keys() <= rows.keys():
                raise ValueError('Daily sources outside synchronized projects')
            _validate_sources(sources)
        validate_groups(data['groups'])
        for group in data['groups']['groups']:
            if group['version'] != 1 or any(m['project_id'] not in rows for m in group['members']):
                raise ValueError('Invalid synchronized group scope or version')
        display_numbers.validate_numbers(data['numbers'])
    except (KeyError, AttributeError, TypeError, OverflowError, RecursionError) as exc:
        raise ValueError('Invalid portable settings') from exc
    return data


def _pick(base, local, remote):
    if local == remote or remote == base:
        return local
    if local == base:
        return remote
    raise ValueError('Concurrent changes to the same setting')


def _mapping(base, local, remote):
    result = {}
    for key in sorted(base.keys() | local.keys() | remote.keys()):
        value = _pick(base.get(key, _ABSENT), local.get(key, _ABSENT), remote.get(key, _ABSENT))
        if value is not _ABSENT:
            result[key] = value
    return result


def _merge_project(old, left, right):
    if old and (not left or not right):
        raise ValueError('Cannot remove an existing project by synchronization')
    if not left or not right:
        return left or right
    for field in ('project_name', 'activated_at'):
        if left[field] != right[field] or old and old[field] != left[field]:
            raise ValueError('Project identity changed')
    # A legacy client omitting an opt-out did not explicitly switch it back on.
    inherited = _recording_preferences(old)
    left, right = {**inherited, **left}, {**inherited, **right}
    sources = _mapping(*(row.get('relay_sources', {}) for row in (old, left, right)))
    row = _mapping(*({k: v for k, v in entry.items() if k != 'relay_sources'} for entry in (old, left, right)))
    if sources:
        row['relay_sources'] = sources
    return row


def _merge_daily(old, left, right):
    if left is None or right is None:
        return _pick(old, left, right)
    maps = [(policy or {}).get('sources', {}) for policy in (old, left, right)]
    bindings = {pid: _mapping(*(m.get(pid, {}) for m in maps)) for pid in set().union(*maps)}
    return dict(schema=1, sources={pid: values for pid, values in bindings.items() if values})


def _merge_groups(old, left, right):
    # Never union two concurrent edits to one search scope. A union could silently widen it.
    by_id = [{g['group_id']: g for g in registry['groups']} for registry in (old, left, right)]
    merged = _mapping(*by_id)
    for gid, group in merged.items():
        members = {m['project_id']: m for m in by_id[0].get(gid, {}).get('members', ())}
        for member in group['members']:
            _check_reused_ids(members.get(member['project_id'], {}), member)
    defaults = _mapping(*(registry['defaults'] for registry in (old, left, right)))
    return dict(schema=1, groups=list(merged.values()), defaults=defaults)


def merge_settings(base, local, remote):
    """Merge independently edited settings. Return a detached result or leave all inputs untouched."""
    if base is None:
        base = empty_settings()
    states = (base, local, remote)
    for data in states:
        validate_settings(data)
    result = empty_settings()
    rows = [s['projects'] for s in states]
    for pid in sorted(set().union(*rows)):
        result['projects'][pid] = _merge_project(*(registry.get(pid, {}) for registry in rows))
    result['mcp_chat'] = {pid: config for state in states for pid, config in state['mcp_chat'].items()}
    result['daily'] = _merge_daily(*(state['daily'] for state in states))
    result['drive'] = _pick(*(state['drive'] for state in states))
    result['groups'] = _merge_groups(*(state['groups'] for state in states))
    numbers = base['numbers']
    for state in (local, remote):
        numbers, _, conflicts = _merge_numbers(numbers, state['numbers'])
        if conflicts:
            raise ValueError('Fixed number conflict')
    result['numbers'] = numbers
    return deepcopy(validate_settings(result))
