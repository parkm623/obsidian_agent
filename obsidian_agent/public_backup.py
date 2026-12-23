"""Incremental, once-per-active-day archives for explicitly enabled public installs.

The existing connected-Drive scheduler and its receipts are independent. Only
the immutable record stream and consented note keys enter a clean projection.
"""
from datetime import datetime
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import zipfile

from obsidian_agent import note_files, portable_backup
from obsidian_agent.drive_backup import list_targets, load_policy
from obsidian_agent.group_backup import _backup_bytes
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import atomic, checked, digest, encoded, now, read_json, recording_lock
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from obsidian_agent.restore_vault import verify_project
from obsidian_agent.shared_work import project_lock
from obsidian_agent.sync_settings import portable_settings


AUTOMATION = 'public-drive-v1'


def _scope(vault, folder):
    policy = load_policy(vault)
    if (not policy or not policy['enabled'] or policy['automation_id'] != AUTOMATION
            or policy['folder_id'] != folder):
        return {}
    ids = {target['project_id'] for target in list_targets(vault, AUTOMATION)}
    return {row['project_id']: row for row in ProjectRegistry(vault).list() if row['project_id'] in ids}


def _snapshot(vault, pid, row):
    # Do not enumerate the user's notes, preferences or manual backup directory
    # unless they explicitly selected note sync on this device.
    source = RecordStore(vault, pid)
    receipts = source.list()
    notes = {}
    if row.get('sync_notes') is True:
        notes = {k: v for k, v in note_files.scan(vault, pid).items() if k.startswith('file/') or v}
    if not receipts and not notes:
        return None
    registration = portable_backup._registration(dict(row, project_root=None, vault_root='.'))
    files = portable_backup._settings(vault, registration)
    chat = source._path('mcp-chat.json')
    if chat.exists():
        # portable_settings validates this schema. Keep only the enablement
        # marker, never arbitrary device metadata such as configured_at.
        files['vault/' + chat.relative_to(vault).as_posix()] = encoded(dict(schema=1))
    return files, receipts, notes


def _fingerprint(snapshot, groups):
    files, receipts, notes = snapshot
    return digest(encoded([groups, {k: digest(v) for k, v in files.items()},
                           [row['receipt_sha256'] for row in receipts], {k: digest(v) for k, v in notes.items()}]))


def _archive(directory, vault, pid, snapshot, group_sha):
    """Generate new views from receipt bytes so excluded memos cannot enter the ZIP via a view."""
    files, receipts, notes = snapshot
    area = directory / pid
    stage = area / 'vault'
    for name, data in files.items():
        path = checked(area, area / name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    source = RecordStore(vault, pid)
    target = RecordStore(stage, pid)
    for kind in ('raw', 'receipts'):
        target._path(kind).mkdir(exist_ok=True, parents=True)
    for row in receipts:
        rid = row['record_id']
        RecordStore._validate_record_id(rid)
        raw = source._read_raw(row)
        target._path('raw/' + row['raw_sha256'] + '.json').write_bytes(raw)
        target._path('receipts/' + rid + '.json').write_bytes(encoded(row))
    if project_records(stage, pid)['conflicts']:
        raise ValueError('Incomplete archive projection')
    for key, data in notes.items():
        note_files.apply(stage, pid, key, data, b'' if key.startswith('memo/') else None)
    registration, captured, _ = portable_backup._snapshot(target.registry, pid)
    manifest = dict(schema=1, project_id=pid, project_name=registration['project_name'],
                    created_at=now(), group_settings_sha256=group_sha, group_settings_invalid=False,
                    scope='received records and opted-in notes', excluded=[],
                    files={k: dict(size=len(v), sha256=digest(v)) for k, v in captured.items()})
    archive = area / 'archive.zip'
    restored = area / 'restored'
    portable_backup._round_trip(archive, captured, manifest, restored)
    if verify_project(restored / 'vault', pid)[0] != len(receipts):
        raise ValueError('Incomplete archive rehearsal')
    return archive


def _load(path, folder):
    if not path.exists():
        return dict(folder=folder, schema=1, projects={})
    data = read_json(path)
    if (data.pop('sha256', None) != digest(encoded(data)) or data['folder'] != folder
            or data['schema'] != 1 or not isinstance(data['projects'], dict)):
        raise ValueError('Invalid automatic archive checkpoint')
    return data


def _save(path, state):
    atomic(path, encoded(dict(state, sha256=digest(encoded(state)))))


def _verified(folder, item, name, sha, size):
    return (isinstance(item, dict) and item.get('name') == name and item.get('sha256Checksum') == sha
            and str(item.get('size')) == str(size) and item.get('parents') == [folder]
            and item.get('ownedByMe') is True and item.get('shared') is False and item.get('trashed') is False)


def _send(store, name, path, sha):
    size = path.stat().st_size
    if not _verified(store.folder_id, store.upload(name, path), name, sha, size):
        raise ValueError('Archive metadata verification failed')


def _run(vault, store, stamp, report):
    folder = store.folder_id
    rows = _scope(vault, folder)
    if not rows:
        report['status'] = 'disabled'
        return
    day = stamp.date().isoformat()
    path = checked(vault, vault / '.obsidian_agent/public-backup.json')
    state = _load(path, folder)
    history = state['projects']
    due = [pid for pid in rows if history.get(pid, {}).get('day') != day]
    report['skipped'] = len(rows)
    if not due:
        return
    # Snapshot metadata under the capture lock, never a Drive request.
    with recording_lock(vault):
        if rows != _scope(vault, folder):
            raise ValueError('Backup selection changed')
        snapshots = {pid: _snapshot(vault, pid, rows[pid]) for pid in due}
        ready = {pid for pid in rows if pid not in snapshots or snapshots[pid] is not None}
        if not ready.intersection(due):
            return
        settings = portable_settings(vault, ready)
        group_data = _backup_bytes(settings['groups'], settings['numbers'])
    catalog = {}
    for item in store.list_files():
        if item['name'] in catalog:
            raise ValueError('Ambiguous Drive archive name')
        catalog[item['name']] = item
    # A project can become eligible after the first run. Pin the day's group
    # revision so references can't jump ahead of an already archived project
    # and ZIPs from the same minute always agree at restore time.
    groups = state.get('groups', {})
    if groups.get('day') != day:
        groups = dict(day=day, sha=digest(group_data), size=len(group_data))
    group_sha = groups['sha']
    group_name = f'obsidian-group-settings-{group_sha}.json'
    if group_name in catalog and not _verified(folder, catalog[group_name], group_name, group_sha, groups['size']):
        raise ValueError('Unverified group snapshot')
    if group_name not in catalog and digest(group_data) != group_sha:
        raise ValueError('Missing group snapshot')
    pending = {}
    with tempfile.TemporaryDirectory(prefix='oa-archive-') as temp:
        directory = Path(temp)
        for pid, snapshot in snapshots.items():
            if not snapshot:
                continue
            fingerprint = _fingerprint(snapshot, group_sha)
            previous = history.get(pid)
            if previous and previous['name'] in catalog:
                name = previous['name']
                if not _verified(folder, catalog[name], name, previous['sha'], previous['size']):
                    raise ValueError('Unexpected change in previous archive')
                if previous['attempt_day'] == day or previous['fingerprint'] == fingerprint:
                    previous.update(day=day)
                    continue
            name = f"obsidian-{pid}-{stamp.strftime('%Y-%m-%d-%H%M')}.zip"
            if name in catalog:
                raise ValueError('Archive name already used. Retry after the next minute')
            archive = _archive(directory, vault, pid, snapshot, group_sha)
            with archive.open('rb') as handle:
                sha = hashlib.file_digest(handle, 'sha256').hexdigest()
            pending[pid] = (archive, dict(name=name, sha=sha, size=archive.stat().st_size,
                                          fingerprint=fingerprint, day=None, attempt_day=day))
        if rows != _scope(vault, folder):
            raise ValueError('Backup selection changed')
        if group_name not in catalog:
            path_groups = directory / 'groups.json'
            path_groups.write_bytes(group_data)
            _send(store, group_name, path_groups, group_sha)
            report['groups_uploaded'] = 1
        state['groups'] = groups
        for pid, (archive, entry) in pending.items():
            if rows != _scope(vault, folder):
                raise ValueError('Backup selection changed')
            # Remember the expected checksum before sending. A lost acknowledgement
            # can be reconciled using the fresh listing without creating a second ZIP.
            history[pid] = entry
            _save(path, state)
            _send(store, entry['name'], archive, entry['sha'])
            report['uploaded'] += 1
            report['skipped'] -= 1
            entry['day'] = day
            _save(path, state)
    if not pending:
        _save(path, state)


def run(vault, store, *, clock=None):
    """Back up once on the first eligible sync event of the local day. Never block chat success."""
    report = dict(status='synced', uploaded=0, skipped=0, groups_uploaded=0)
    try:
        vault = ProjectRegistry(vault).vault
        with project_lock(vault, '_public_backup'):
            stamp = clock() if clock is not None else datetime.now().astimezone()
            _run(vault, store, stamp, report)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, sqlite3.Error,
            OverflowError, zipfile.BadZipFile, zipfile.LargeZipFile):
        report.update(status='pending', reason='archive_not_verified')
    return report
