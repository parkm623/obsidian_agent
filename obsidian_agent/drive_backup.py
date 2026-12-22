"""Local opt-in enrollment in an existing connected-Drive automation.

This module neither uploads files nor creates scheduler jobs. Enrollment is
configuration; only independently checked receipts prove upload and recovery.
"""
import re
from pathlib import Path
from obsidian_agent.record_io import atomic, checked, digest, encoded, now, read_json, recording_lock


def _policy_path(vault):
    vault = Path(vault).absolute()
    return checked(vault, vault / '.obsidian_agent/drive-backup.json')


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', value):
        raise ValueError('Invalid Drive folder or automation identifier')
    return value


def load_policy(vault):
    path = _policy_path(vault)
    if not path.exists():
        return None
    policy = read_json(path)
    if (not isinstance(policy, dict) or policy.get('schema') != 1
            or policy.get('provider') != 'google_drive'
            or type(policy.get('enabled')) is not bool
            or type(policy.get('default_for_new_projects')) is not bool):
        raise ValueError('Invalid Drive backup policy')
    _identifier(policy.get('folder_id'))
    _identifier(policy.get('automation_id'))
    return policy


def default_enrollment(vault):
    policy = load_policy(vault)
    if not policy or not policy['enabled'] or not policy['default_for_new_projects']:
        return None
    return dict(provider='google_drive', enabled=True, folder_id=policy['folder_id'],
                automation_id=policy['automation_id'], enrolled_at=now())


def configure_default(vault, folder_id, automation_id, existing_project_ids=()):
    """Apply an explicitly authorized policy; only named existing projects opt in."""
    from obsidian_agent.project_registry import ProjectRegistry
    registry = ProjectRegistry(vault)
    policy = dict(schema=1, provider='google_drive', enabled=True, default_for_new_projects=True,
                  folder_id=_identifier(folder_id), automation_id=_identifier(automation_id))
    with recording_lock(vault):
        rows = registry.list()
        selected = set(existing_project_ids)
        if selected - {r['project_id'] for r in rows}:
            raise ValueError('Unknown existing project selection')
        for row in rows:
            if row['project_id'] not in selected:
                continue
            old = row.get('drive_backup') or {}
            enrollment = dict(provider='google_drive', enabled=True, folder_id=folder_id,
                              automation_id=automation_id, enrolled_at=old.get('enrolled_at') or now())
            if old != enrollment:
                row['drive_backup'] = enrollment
                row['revision'] = digest(encoded({k: v for k, v in row.items() if k != 'revision'}))
        # A retry after interruption is idempotent; both writes are guarded by
        # the same lock used for registration and stop/resume operations.
        registry._save(rows)
        atomic(_policy_path(vault), encoded(policy))
    return policy


def registration_status(vault, registration):
    enrollment = registration.get('drive_backup')
    enrolled = isinstance(enrollment, dict) and enrollment.get('enabled') is True and enrollment.get('provider') == 'google_drive'
    result = dict(enrolled=enrolled, eligible_for_scheduled_backup=False,
                  state='not_enrolled', configuration_only=True)
    if not enrolled:
        return result
    result.update(folder_id=enrollment.get('folder_id'), automation_id=enrollment.get('automation_id'),
                  state='waiting_configuration')
    if registration.get('drive_paused', False):
        result['state'] = 'paused_locally'
        return result
    try:
        policy = load_policy(vault)
    except (ValueError, OSError):
        result['state'] = 'invalid_configuration'
        return result
    if (policy and policy['enabled'] and enrollment.get('folder_id') == policy['folder_id']
            and enrollment.get('automation_id') == policy['automation_id']):
        result['eligible_for_scheduled_backup'] = registration['enabled'] is True
        result['state'] = 'enrolled' if registration['enabled'] else 'paused_with_recording'
    return result


def list_targets(vault, automation_id=None):
    from obsidian_agent.project_registry import ProjectRegistry
    # Invalid policy must fail the run visibly, never silently choose a fallback.
    load_policy(vault)
    targets = []
    for row in ProjectRegistry(vault).list():
        status = registration_status(vault, row)
        if not status['eligible_for_scheduled_backup']:
            continue
        if automation_id is not None and status['automation_id'] != automation_id:
            continue
        targets.append(dict(project_id=row['project_id'], project_name=row['project_name'],
                            folder_id=status['folder_id'], automation_id=status['automation_id'],
                            archive_prefix='obsidian-' + _identifier(row['project_id'])))
    return targets
