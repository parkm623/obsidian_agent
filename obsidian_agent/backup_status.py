"""Persist verified backup evidence separately from originals and derived notes."""
import json
import re
import zipfile
from datetime import datetime
from pathlib import Path
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_io import atomic, checked, digest, encoded, read_json, recording_lock


def _root(vault, project_id):
    registry = ProjectRegistry(vault)
    registry.get(project_id)
    return checked(registry.vault, registry.vault / '.obsidian_agent/backup-status' / project_id)


def _stamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError('Backup evidence needs a timezone')
    return stamp


def import_backup_receipt(vault, project_id, receipt_path):
    root = _root(vault, project_id)
    path = Path(receipt_path).absolute()
    receipt = read_json(path)
    checksum = receipt.get('archive_sha256', '')
    if receipt.get('project_id') != project_id or not re.fullmatch('[a-f0-9]{64}', checksum):
        raise ValueError('Backup project or checksum mismatch')
    _stamp(receipt['snapshot_at'])
    for key in ('local_restore_verified', 'cloud_upload_verified', 'remote_download_hash_verified', 'remote_restore_verified'):
        if receipt.get(key) is not True:
            raise ValueError('Backup and remote restore must both be verified')
    archive = checked(path.parent, path.parent / 'downloaded-from-drive.zip')
    raw = archive.read_bytes()
    if digest(raw) != checksum or len(raw) != receipt['archive_bytes']:
        raise ValueError('Downloaded archive checksum mismatch')
    verification = read_json(checked(path.parent, path.parent / receipt['verification_report']))
    if (verification.get('archive_sha256') != checksum or verification.get('context_nonempty') is not True
            or verification.get('record_count') != receipt['record_count']
            or verification.get('verified_message_links') != receipt['verified_message_links']):
        raise ValueError('Remote restore evidence mismatch')
    records = {}
    with zipfile.ZipFile(archive) as z:
        manifest = json.loads(z.read('manifest.json'))
        if manifest.get('project_id') != project_id:
            raise ValueError('Archive belongs to another project')
        if len(z.namelist()) != len(manifest['files']) + 1 or set(z.namelist()) != set(manifest['files']) | {'manifest.json'}:
            raise ValueError('Unexpected archive entries')
        prefix = 'vault/' + ProjectRegistry(vault).area(project_id).relative_to(Path(vault).absolute()).as_posix() + '/.obsidian_agent/records/receipts/'
        for name, info in manifest['files'].items():
            data = z.read(name)
            if digest(data) != info['sha256'] or len(data) != info['size']:
                raise ValueError('Archived file checksum mismatch')
            if name.startswith(prefix) and name.endswith('.json'):
                row = json.loads(data)
                claimed = row.pop('receipt_sha256')
                if (row['project_id'] != project_id or digest(encoded(row)) != claimed
                        or name != prefix + row['record_id'] + '.json'
                        or digest(z.read('vault/' + row['raw_path'])) != row['raw_sha256']):
                    raise ValueError('Archived record integrity mismatch')
                records[row['record_id']] = claimed
    if len(records) != receipt['record_count']:
        raise ValueError('Archived record count mismatch')
    snapshot = {key: receipt[key] for key in ('snapshot_at', 'archive_sha256', 'archive_bytes', 'record_count',
                'verified_message_links', 'drive_file_id', 'drive_file_url', 'drive_folder_id')}
    evidence = dict(schema=1, project_id=project_id, snapshot=snapshot, record_receipts=records,
                    remote_restore_verified=True, cloud_upload_verified=True)
    with recording_lock(vault):
        atomic(checked(root, root / (checksum + '.json')), encoded(evidence))
    return snapshot


def import_scheduler_receipt(vault, project_id, receipt_path):
    root = _root(vault, project_id)
    receipt = read_json(receipt_path)
    if (receipt.get('project_id') != project_id or receipt.get('scheduler_trigger_verified') is not True
            or receipt.get('execution_mode') != 'actual heartbeat invocation'):
        raise ValueError('Expected actual scheduler evidence for this project')
    _stamp(receipt['trigger_received_at'])
    # A duplicate skip is proof of trigger delivery, not of scheduled upload.
    completed = False
    checksum = receipt.get('archive_sha256', '')
    if (receipt.get('result') == 'backup_verified' and receipt.get('new_upload_performed') is True
            and receipt.get('new_remote_restore_performed') is True and re.fullmatch('[a-f0-9]{64}', checksum)):
        backup_path = checked(root, root / (checksum + '.json'))
        completed = backup_path.exists() and read_json(backup_path).get('remote_restore_verified') is True
    evidence = dict(schema=1, project_id=project_id, trigger_verified=True,
                    last_trigger_at=receipt['trigger_received_at'], last_result=receipt['result'],
                    automation_id=receipt['automation_id'], new_backup_execution_verified=completed)
    with recording_lock(vault):
        target = checked(root, root / 'scheduler.json')
        previous = read_json(target) if target.exists() else {}
        if previous and _stamp(previous['last_trigger_at']) > _stamp(evidence['last_trigger_at']):
            return previous
        evidence['last_new_backup_verified_at'] = (evidence['last_trigger_at'] if completed
                                                   else previous.get('last_new_backup_verified_at'))
        evidence['new_backup_execution_verified'] = completed or previous.get('new_backup_execution_verified', False)
        atomic(target, encoded(evidence))
    return evidence


def get_backup_status(vault, project_id, rows=None):
    root = _root(vault, project_id)
    result = dict(separate_backup_verified=False, restore_test_verified=False,
                  last_verified_snapshot=None, records_not_in_snapshot=None,
                  scheduler=dict(trigger_verified=False, new_backup_execution_verified=False), errors=[],
                  coverage='Verified snapshot only; later records, changed notes and uncollected material are not implied backed up')
    snapshots = []
    for path in root.glob('*.json'):
        try:
            data = read_json(checked(root, path))
            if not isinstance(data, dict) or data.get('project_id') != project_id or data.get('schema') != 1:
                raise ValueError('Wrong backup status scope')
            if path.name == 'scheduler.json':
                if any(type(data[key]) is not bool for key in ('trigger_verified', 'new_backup_execution_verified')):
                    raise ValueError('Invalid scheduler flags')
                _stamp(data['last_trigger_at'])
                result['scheduler'] = {k: data[k] for k in ('trigger_verified', 'new_backup_execution_verified',
                                                            'last_trigger_at', 'last_result', 'automation_id')}
                result['scheduler']['last_new_backup_verified_at'] = data.get('last_new_backup_verified_at')
            else:
                if (data.get('cloud_upload_verified') is not True or data.get('remote_restore_verified') is not True
                        or not re.fullmatch('[a-f0-9]{64}', path.stem)
                        or path.stem != data['snapshot']['archive_sha256']
                        or not isinstance(data.get('record_receipts'), dict)
                        or len(data['record_receipts']) != data['snapshot']['record_count']):
                    raise ValueError('Incomplete evidence')
                snapshots.append((_stamp(data['snapshot']['snapshot_at']), data))
        except (ValueError, KeyError, TypeError, OSError):
            result['errors'].append('invalid_backup_evidence:' + path.name)
    if snapshots:
        latest = max(snapshots, key=lambda item: item[0])[1]
        rows = RecordStore(vault, project_id).list() if rows is None else rows
        result.update(separate_backup_verified=True, restore_test_verified=True,
                      last_verified_snapshot=latest['snapshot'],
                      records_not_in_snapshot=sum(latest['record_receipts'].get(row['record_id']) != row['receipt_sha256'] for row in rows))
    return result
