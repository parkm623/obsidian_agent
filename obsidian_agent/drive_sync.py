"""One-shot, opt-in exchange for multiple PCs. No scheduler or connectivity watcher."""
import argparse
import json
from pathlib import Path
import sqlite3
import zlib

from obsidian_agent import sync_drive, sync_log
from obsidian_agent.config import load_settings
from obsidian_agent.drive_backup import _identifier, load_policy
from obsidian_agent.drive_restore import _configured_target
from obsidian_agent.project_groups import _valid_id
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import atomic, checked, digest, encoded, now, read_json, recording_lock
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from obsidian_agent.shared_work import project_lock
from obsidian_agent.sync_apply import apply_settings, plan_settings
from obsidian_agent.sync_pause import merge_active, pull_records
from obsidian_agent.sync_records import export_records, fingerprint, plan_records, record_key
from obsidian_agent.sync_settings import portable_settings

_ROOT = Path(__file__).resolve().parents[1]


def _file(vault, name):
    return checked(vault, Path(vault) / '.obsidian_agent/drive-sync' / name)


def _scope(project_ids):
    if project_ids is None:
        return 'enrolled'
    if (not isinstance(project_ids, list) or not project_ids or not all(map(_valid_id, project_ids))
            or len(set(project_ids)) != len(project_ids)):
        raise ValueError('Provide an explicit list of unique project IDs')
    return sorted(project_ids)


def _included(row, scope, policy):
    return not row.get('drive_paused', False) and _selected(row, scope, policy)


def _selected(row, scope, policy):
    pid = row['project_id']
    if scope != 'enrolled':
        return pid in scope
    enrollment = row.get('drive_backup', {})
    return (policy and enrollment.get('enabled') is True and enrollment.get('provider') == 'google_drive'
            and all(enrollment.get(key) == policy[key] for key in ('folder_id','automation_id')))


def _load(vault, folder, scope):
    path = _file(vault, 'state.json')
    if not path.exists():
        return dict(schema=1, folder_id=folder, scope=scope, commits={}, head=None, known={}, receipts={})
    state = read_json(path)
    checksum = state.pop('sha256', None)
    if (checksum != digest(encoded(state)) or state['schema'] != 1 or state['folder_id'] != folder
            or state['scope'] != scope):
        raise ValueError('Local sync state damaged or folder or scope changed')
    return state


def _remember(known, records):
    for item in records:
        key, sha = record_key(item), fingerprint(item)
        if known.setdefault(key, sha) != sha:
            raise ValueError('Conflicting synchronized recording')


def _refresh(vault, path, paused):
    if not path.exists():
        return []
    issues = []
    pending = read_json(path)
    for pid in pending['projects']:
        if pid in paused:
            continue
        result = project_records(vault, pid)
        RecordStore(vault, pid).rebuild_index()
        if result['conflicts']:
            issues.append(pid)
    if not issues:
        deferred = paused.intersection(pending['projects'])
        if deferred:
            atomic(path, encoded(dict(pending, projects=sorted(deferred))))
        else:
            path.unlink()
    return issues


def _exchange(vault, drive, scope, roots, paused):
    folder = _identifier(drive.folder_id)
    state = _load(vault, folder, scope)
    original = digest(encoded(state))
    commits = state['commits']
    known = state['known']
    objects, heads, remote, incoming = pull_records(drive, state, paused)
    previous_keys = set(known)
    _remember(known, incoming)
    pending = _file(vault, 'rebuild.json')
    recovery = read_json(pending) if pending.exists() else {}
    if recovery and (recovery['folder_id'] != folder or recovery['scope'] != scope):
        raise ValueError('Previous sync must finish in its original folder')
    # No Drive calls while a capture, settings editor, or backup reader could be waiting.
    with recording_lock(vault):
        policy = load_policy(vault)
        if folder in {p['folder_id'] for p in (policy, remote['drive']) if p}:
            raise ValueError('The backup and sync folders must be separate')
        if scope == 'enrolled' and policy and not policy['enabled']:
            raise ValueError('Drive enrollment is stopped')
        registrations = ProjectRegistry(vault).list()
        if paused != {r['project_id'] for r in registrations if r.get('drive_paused', False)}:
            raise ValueError('Drive selection changed during synchronization')
        local_ids = {r['project_id'] for r in registrations if _included(r, scope, policy)}
        if scope == 'enrolled' and not policy:
            # A crash may leave the new registry in place before its policy has been saved.
            for row in registrations:
                pid = row['project_id']
                if (pid in recovery.get('installing', []) and _included(row, scope, remote['drive'])
                        and row.get('drive_backup') == remote['projects'].get(pid, {}).get('drive_backup')):
                    local_ids.add(pid)
        if any(not _included(r, scope, remote['drive']) for r in remote['projects'].values()):
            raise ValueError('Unexpected project outside the authorized sync scope')
        local = portable_settings(vault, local_ids)
        base, merged, publish = merge_active(vault, state, local, remote, paused)
        if not merged['projects']:
            if incoming:
                raise ValueError('No projects for incoming recordings')
            return dict(status='empty', uploaded_records=0, downloaded_records=0)
        if paused and isinstance(roots, dict):
            roots = {pid: root for pid, root in roots.items() if pid not in paused}
        plan = plan_settings(vault, local, merged, roots, base=base)
        additions = plan_records(vault, merged['projects'], incoming, registrations=plan.registrations)
        active = [pid for pid in local_ids if merged['projects'][pid]['enabled']]
        outgoing = list(export_records(vault, active, known, receipt_cache=state['receipts'],
                                       required=previous_keys))
        installing = (merged['projects'].keys() - local_ids) | set(recovery.get('installing', []))
        if additions or installing:
            dirty = {item.project_id for item in additions} | set(recovery.get('projects', []))
            atomic(pending, encoded(dict(projects=sorted(dirty), installing=sorted(installing),
                                         folder_id=folder, scope=scope)))
        apply_settings(vault, plan, additions)

    # Keep unfinished projections recoverable if a process exits after appending receipts.
    issues = _refresh(vault, pending, paused)
    changed = publish != remote or len(heads) != 1
    new = sync_log.push(drive, objects, commits, scope, outgoing, publish if changed else None, heads)
    state['head'] = new if changed else heads[0]
    _remember(known, outgoing)
    checksum = digest(encoded(state))
    if checksum != original:
        atomic(_file(vault, 'state.json'), encoded(dict(state, sha256=checksum)))
    result = dict(status='view_conflict' if issues else 'synced', project_count=len(merged['projects']),
                downloaded_records=len(additions), uploaded_records=len(outgoing),
                settings_uploaded=changed, settings_applied=merged != local,
                view_conflict_project_ids=issues, tracked_records=len(known))
    # The file opt-in is local to this PC. A remote registration cannot grant it.
    selected = {r['project_id']: r for r in plan.registrations
                if r.get('sync_notes') is True and r['enabled']
                and r['project_id'] in local_ids and _included(r, scope, policy)}
    if selected:
        from obsidian_agent import note_exchange
        result['note_sync'] = note_exchange.exchange(vault, drive, selected)
    return result


def _attempt(vault, connect, scope, roots, *, save_pending=False, backup=None):
    vault = ProjectRegistry(vault).vault
    with project_lock(vault, '_drive_sync'):
        rows = ProjectRegistry(vault).list()
        paused = {r['project_id'] for r in rows if r.get('drive_paused', False)}
        if paused:
            if scope == 'enrolled':
                policy = load_policy(vault)
                selected = {r['project_id'] for r in rows if _selected(r, scope, policy)}
            else:
                selected = set(scope)
            # An empty new vault must still be able to discover its registrations.
            if selected and selected <= paused:
                return dict(status='disabled', reason='projects_paused', uploaded_records=0, downloaded_records=0)
        if save_pending:
            _save_pending(vault, scope)
        result = _exchange(vault, connect(), scope, roots, paused)
        if backup and result['status'] == 'synced':
            # One public-device archive attempt per eligible day under the same
            # lock as the local opt-out. Keep the durable conversation result.
            try:
                result['backup'] = backup()
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, sqlite3.Error):
                result['backup'] = dict(status='pending', reason='archive_not_verified')
        return result


def sync_once(vault, drive, *, project_ids=None, project_roots=None):
    """Synchronize one configured folder. Network errors never cause a local delete."""
    return _attempt(vault, lambda: drive, _scope(project_ids), project_roots)


def sync_status(vault):
    path = _file(vault, 'status.json')
    return read_json(path) if path.exists() else dict(status='not_run')


def sync_desktop_delivery(settings, pid, receipt):
    """Exchange on a saved turn and verify this delivery against the committed Drive state."""
    options = settings.config.get('drive_sync')
    if not isinstance(options, dict) or options.get('enabled') is not True:
        return dict(status='disabled')
    try:
        vault = settings.vault_path
        scope = _scope(options.get('project_ids'))
        if not _included(ProjectRegistry(vault).get(pid), scope, load_policy(vault)):
            return dict(status='not_enrolled')
        status = run_sync(settings, 'desktop')['status']
        if status not in ('synced', 'view_conflict', 'empty'):
            return dict(status=status)
        known = _load(vault, options['folder_id'], scope)['known']
        store = RecordStore(vault, pid)
        for saved in (receipt, receipt.get('previous_reply')):
            if saved:
                row, _ = store.read(saved['record_id'])
                item = dict(receipt=row)
                if known.get(record_key(item)) != fingerprint(item):
                    return dict(status='pending')
        return dict(status='synced')
    except (ValueError, TypeError, KeyError, OSError, AttributeError):
        return dict(status='pending')


def _reason(exc):
    # Never send remote responses, paths, credentials or transcript content to an MCP client.
    if isinstance(exc, OSError):
        return 'io_or_network'
    message = str(exc).lower()
    if 'number' in message:
        return 'number_conflict'
    if 'conflict' in message and ('receipt' in message or 'recording' in message):
        return 'record_conflict'
    if 'concurrent' in message or 'group' in message or 'membership' in message:
        return 'settings_conflict'
    if 'credential' in message or 'token' in message or 'http 401' in message or 'http 403' in message:
        return 'authorization'
    if 'google' in message or 'http' in message or 'drive sync request' in message:
        return 'drive_unavailable'
    return 'validation_or_scope'


def _has_pending(vault, pid):
    pending = checked(vault, vault / '.obsidian_agent/daily-chat' / pid / 'pending')
    return next(pending.glob('*.json'), None) is not None


def _save_pending(vault, scope):
    from obsidian_agent.daily_chat import daily_enabled, flush
    if not daily_enabled(vault):
        return
    policy = load_policy(vault)
    if scope == 'enrolled' and policy and not policy['enabled']:
        return
    for row in ProjectRegistry(vault).list():
        if not row['enabled'] or not _included(row, scope, policy):
            continue
        pid = row['project_id']
        if _has_pending(vault, pid):
            flush(vault, pid)


def run_sync(settings, reason='manual'):
    options = settings.config.get('drive_sync')
    if not isinstance(options, dict) or options.get('enabled') is not True:
        return dict(status='disabled')
    try:
        vault = _configured_target(settings)
        if not vault.is_dir():
            raise ValueError('An existing local vault is required')
        from obsidian_agent.project_note import process_project_note, refresh_if_clean
        submission = process_project_note(vault, sync_settings=options)
        if submission.get('submitted') or submission.get('status') == 'restart_required':
            result = dict(status='blocked', reason=submission['status'], trigger=reason, checked_at=now())
            atomic(_file(vault, 'status.json'), encoded(result))
            return result
        folder = _identifier(options.get('folder_id'))
        scope = _scope(options.get('project_ids'))
    except (ValueError, OSError, TypeError):
        return dict(status='blocked', reason='configuration')
    try:
        connection = {'token_file': options['token_file']} if 'token_file' in options else {}
        backup = None
        policy = load_policy(vault)
        if 'public_backup_folder_id' in options or (policy or {}).get('automation_id') == 'public-drive-v1':
            from obsidian_agent import public_backup, public_drive
            destination = _identifier(options.get('public_backup_folder_id'))
            if (scope != 'enrolled' or not policy or not policy['enabled'] or destination == folder
                    or destination != policy['folder_id'] or policy['automation_id'] != 'public-drive-v1'
                    or not isinstance(options.get('token_file'), str)):
                raise ValueError('Public backup configuration mismatch')
            connection['public_backup_id'] = destination
            def backup():
                store = public_drive.backup_store(folder, destination, Path(options['token_file']), lazy=True)
                return public_backup.run(vault, store)
        if reason == 'chat':
            connection['timeout'] = 2
        # Desktop turns are already durable. Leave unrelated code-hook queues to their own events.
        result = _attempt(vault, lambda: sync_drive.connect(folder, **connection), scope,
                          options.get('project_roots'), save_pending=reason not in ('chat', 'desktop'), backup=backup)
        if result.get('settings_applied'):
            refresh_if_clean(vault)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError,
            sqlite3.Error, zlib.error) as exc:
        code = _reason(exc)
        result = dict(status='conflict' if code.endswith('_conflict') else 'pending', reason=code)
    result.update(trigger=reason, checked_at=now())
    try:
        atomic(_file(vault, 'status.json'), encoded(result))
    except (OSError, ValueError):
        result['status_write_failed'] = True
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('run', 'status', 'flush-local'))
    parser.add_argument('--project-id')
    args = parser.parse_args(argv)
    settings = load_settings(_ROOT)
    if args.action == 'flush-local':
        from obsidian_agent.daily_chat import daily_enabled, flush
        if not _valid_id(args.project_id):
            parser.error('flush-local requires one project ID')
        vault = _configured_target(settings)
        if daily_enabled(vault) and _has_pending(vault, args.project_id):
            flush(vault, args.project_id)
        return 0
    if args.project_id is not None:
        parser.error('--project-id is only valid with flush-local')
    result = run_sync(settings) if args.action == 'run' else sync_status(settings.vault_path)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['status'] in ('synced', 'empty', 'disabled', 'not_run') else 1


if __name__ == '__main__':
    raise SystemExit(main())
