"""Assemble portable registrations and check record integrity inside an unpublished vault."""
from datetime import datetime
from pathlib import Path
import unicodedata

from obsidian_agent.daily_chat import policy_path
from obsidian_agent.drive_backup import _identifier, load_policy
from obsidian_agent.group_backup import preview_group_restore, restore_group_settings
from obsidian_agent.portable_backup import _bindings, _registration
from obsidian_agent.project_identity import valid_service
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import atomic, checked, digest, encoded, read_json, recording_lock
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import message_key


def local_path(value):
    if not isinstance(value, (str, Path)):
        raise ValueError('An explicit absolute local path is required')
    path = Path(value).expanduser()
    if (not path.is_absolute() or path == Path(path.anchor) or str(value).startswith(('\\', '//'))
            or any(':' in part or part.endswith(('.', ' ')) for part in path.parts[1:])):
        raise ValueError('An explicit absolute local path is required')
    return checked(path.anchor, path)


def validate_roots(target, roots, project_ids):
    if not isinstance(roots, dict) or not roots.keys() <= set(project_ids):
        raise ValueError('Only project IDs present in the restore may be mapped')
    result = {}
    for pid, folder in roots.items():
        path = local_path(folder)
        if not path.is_dir() or any(path.is_relative_to(p) or p.is_relative_to(path)
                                    for p in [target, *result.values()]):
            raise ValueError('Local project roots must exist and cannot overlap the vault or each other')
        result[pid] = path
    return result


def bind_roots(vault, roots):
    """A user-invoked, local-only step for checkouts created after the initial restore."""
    path = checked(vault, vault / '.obsidian_agent/drive-restore.json')
    if not path.is_file() or not roots:
        raise ValueError('Provide project_roots for a vault restored from Drive')
    registry = ProjectRegistry(vault)
    with recording_lock(vault):
        report = read_json(path)
        rows = registry.list()
        by_id = {row['project_id']: row for row in rows}
        requested = validate_roots(vault, roots, by_id)
        all_roots = {pid: row['project_root'] for pid, row in by_id.items() if row['project_root']}
        validate_roots(vault, dict(all_roots, **requested), by_id)
        added = []
        for pid, folder in requested.items():
            row = by_id[pid]
            if row['project_root'] == str(folder):
                continue
            if (pid not in report.get('unbound_project_ids', []) or row['project_root'] is not None
                    or not set(row['clients']) <= {'codex', 'claude'}):
                raise ValueError('Only unmapped restored workspaces can be connected')
            row['project_root'] = str(folder)
            row.pop('revision')
            row['revision'] = digest(encoded(row))
            added.append(pid)
        if added:
            registry._save(rows)
        return dict(connected_project_ids=added)


def _row(raw, pid, target, root, folder_id):
    if (raw.get('project_id') != pid or raw.get('schema') != 1 or type(raw.get('enabled')) is not bool
            or not isinstance(raw.get('clients'), list) or not raw['clients']
            or not all(map(valid_service, raw['clients'])) or not isinstance(raw.get('intervals'), list)
            or not raw['intervals'] or not isinstance(raw.get('vault_root'), str)
            or (raw.get('project_root') is not None and not isinstance(raw['project_root'], str))):
        raise ValueError('Invalid project registration')
    if raw.get('revision') != digest(encoded({k: v for k, v in raw.items() if k != 'revision'})):
        raise ValueError('Project registration revision mismatch')
    row = _registration(raw)
    datetime.fromisoformat(row['activated_at'])
    for interval in row['intervals']:
        datetime.fromisoformat(interval['start'])
        if interval['end'] is not None:
            datetime.fromisoformat(interval['end'])
    enrollment = row.get('drive_backup')
    if enrollment is not None:
        if (enrollment['provider'] != 'google_drive' or enrollment['folder_id'] != folder_id
                or type(enrollment['enabled']) is not bool):
            raise ValueError('Unexpected backup destination in project registration')
        _identifier(enrollment['automation_id'])
    if root is not None and not set(row['clients']) <= {'codex', 'claude'}:
        raise ValueError('Unsupported workspace client')
    # A path recorded on a donor computer is never evidence of local project identity.
    row.update(project_root=str(root) if root else None, vault_root=str(target))
    row.pop('revision')
    row['revision'] = digest(encoded(row))
    return row


def _validate_sources(sources):
    seen = set()
    for bindings in sources.values():
        for identity in _bindings(bindings).items():
            if identity in seen:
                raise ValueError('Source assigned to multiple projects')
            seen.add(identity)


def restore_registrations(vault, target, projects, roots, folder_id):
    rows, names, unbound, daily = [], set(), [], {}
    drive_policy = None
    daily_enabled = False
    for pid, part in projects.items():
        original = part['registration']
        row = _row(original, pid, target, roots.get(pid), folder_id)
        key = unicodedata.normalize('NFC', row['project_name']).casefold()
        if key in names:
            raise ValueError('Duplicate project name in restore')
        names.add(key)
        rows.append(row)
        if original['project_root'] and pid not in roots:
            unbound.append(pid)
        if part['daily'] is not None:
            policy = part['daily']
            if (policy.get('schema') != 1 or not isinstance(policy.get('sources'), dict)
                    or not policy['sources'].keys() <= {pid}):
                raise ValueError('Daily sources outside selected project')
            daily_enabled = True
            daily.update(policy['sources'])
        policy = part['drive']
        if policy is not None:
            if (policy.get('folder_id') != folder_id or (drive_policy and policy != drive_policy)
                    or set(policy) != {'schema', 'provider', 'enabled', 'default_for_new_projects',
                                       'folder_id', 'automation_id'}):
                raise ValueError('Inconsistent Drive backup policies')
            drive_policy = policy
    _validate_sources({row['project_id']: row.get('relay_sources', {}) for row in rows})
    _validate_sources(daily)
    ProjectRegistry(vault)._save(rows)
    if daily_enabled:
        atomic(policy_path(vault), encoded(dict(schema=1, sources=daily)))
    if drive_policy:
        atomic(vault / '.obsidian_agent/drive-backup.json', encoded(drive_policy))
        load_policy(vault)
    return dict(unbound_project_ids=unbound, daily_policy_restored=daily_enabled,
                drive_policy_restored=drive_policy is not None,
                legacy_project_ids=[pid for pid, p in projects.items() if 'group_settings_sha256' not in p])


def _note_path(store, value):
    if (not isinstance(value, str) or not value.startswith(store.area.relative_to(store.vault).as_posix() + '/')
            or '\\' in value or ':' in value or '..' in value.split('/') or not value.endswith('.md')):
        raise ValueError('Message view outside the selected project')
    return checked(store.area, store.vault / value)


def verify_project(vault, pid):
    store = RecordStore(vault, pid)
    rows = store.verified_rows()
    if len(rows) != sum(1 for _ in store._path('receipts').glob('*.json')):
        raise ValueError('Invalid receipt sequence')
    raw = {p.name for p in store._path('raw').glob('*.json')}
    if raw != {r['raw_sha256'] + '.json' for r in rows}:
        raise ValueError('Unreferenced raw records in backup')
    # Validate each immutable record once. Group headings by note so large chat
    # histories do not reread the same views.json and Markdown for every message.
    path = store._path('views.json')
    manifest = read_json(path) if path.exists() else {}
    for canonical, item in manifest.get('files', {}).items():
        _note_path(store, canonical)
        _note_path(store, item['actual_path'])
    messages = manifest.get('messages', {})
    for item in messages.values():
        _note_path(store, item['note_path'])
    notes, links = {}, 0
    for row in rows:
        RecordStore.validate_source(row['source'])
        for message in row['source']['messages']:
            ref = messages.get(message_key(row['record_id'], message['message_id']))
            if not ref:
                raise ValueError('Missing message link in backup')
            notes.setdefault(ref['note_path'], set()).add('## ' + ref['heading'])
            links += 1
    for relative, headings in notes.items():
        text = _note_path(store, relative).read_text(encoding='utf-8')
        if any(heading not in text for heading in headings):
            raise ValueError('Missing message heading in backup')
    if store.rebuild_index()['indexed'] != len(rows):
        raise ValueError('Incomplete record index')
    return len(rows), links


def restore_groups(vault, source):
    if source is None:
        return dict(groups_included=False, numbers_included=False, group_count=0, default_count=0,
                    project_number_count=0, chat_number_count=0)
    preview = preview_group_restore(vault, str(source))
    if not preview['can_restore']:
        raise ValueError('Group membership or source conversation is missing or inconsistent')
    restore_group_settings(vault, str(source), preview['preview_token'])
    return {key: preview[key] for key in ('groups_included', 'numbers_included', 'group_count',
                                          'default_count', 'project_number_count', 'chat_number_count')}
