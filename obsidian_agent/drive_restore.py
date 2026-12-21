"""One-shot Google Drive restore into an explicitly chosen new Obsidian vault."""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

from obsidian_agent.config import load_settings
from obsidian_agent.drive_backup import _identifier
from obsidian_agent.record_io import atomic, encoded, now
from obsidian_agent.restore_archive import extract_project, project_depth, rename_new
from obsidian_agent.restore_drive import GoogleDrive, authorize_drive, get_access_token
from obsidian_agent.restore_vault import (bind_roots, local_path, restore_groups, restore_registrations,
                                          validate_roots, verify_project)

_ROOT = Path(__file__).resolve().parents[1]
_ZIP = re.compile(r'obsidian-([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})-(\d{4}-\d\d-\d\d-\d{4})\.zip')
_GROUPS = re.compile(r'obsidian-group-settings-([a-f0-9]{64})\.json')


def _catalog(drive):
    projects, groups = {}, []
    for item in drive.list_files():
        name = item['name']
        match = _ZIP.fullmatch(name)
        if match:
            pid, stamp = match.groups()
            datetime.strptime(stamp, '%Y-%m-%d-%H%M')
            projects.setdefault(pid, {}).setdefault(stamp, []).append(item)
        elif _GROUPS.fullmatch(name):
            groups.append(item)
    if not projects:
        raise ValueError('No project ZIPs found in the configured Drive folder')
    selected = {}
    for pid, versions in sorted(projects.items()):
        latest = versions[max(versions)]
        if len(latest) != 1:
            raise ValueError('Duplicate latest project backup in Drive')
        selected[pid] = latest[0]
    return selected, sorted(groups, key=lambda item: item['id'])


def _settings_file(projects, catalog, groups):
    # Group files are deduplicated by content. Their modification date can precede
    # the latest ZIP by months, including when a prior configuration is reused.
    newest = max(_ZIP.fullmatch(item['name'])[2] for item in catalog.values())
    pointers = {part['group_settings_sha256'] for pid, part in projects.items()
                if 'group_settings_sha256' in part and _ZIP.fullmatch(catalog[pid]['name'])[2] == newest}
    def stamp(item):
        value = datetime.fromisoformat(item['modifiedTime'])
        if value.tzinfo is None:
            raise ValueError('Ambiguous Drive backup time')
        return value

    # A group-only job can run after the last set of ZIPs. Never silently
    # discard it, and still check every pinned conversation before publishing.
    latest = max(map(stamp, groups), default=None)
    last_zip = max(stamp(item) for item in catalog.values() if _ZIP.fullmatch(item['name'])[2] == newest)
    if not pointers or (latest and latest > last_zip):
        matches = [g for g in groups if stamp(g) == latest]
    elif len(pointers) > 1:
        raise ValueError('Group settings changed within the latest backup run')
    else:
        sha = pointers.pop()
        if sha is None:
            return None
        matches = [g for g in groups if g['name'] == f'obsidian-group-settings-{sha}.json']
    if len(matches) != 1:
        raise ValueError('Missing or ambiguous matching group settings backup')
    return matches[0]


def _download(drive, item, path):
    limit = 16 * 1024 ** 2 if path.suffix == '.json' else 4 * 1024 ** 3
    sha = item.get('sha256Checksum')
    if (not isinstance(sha, str) or not re.fullmatch('[0-9a-fA-F]{64}', sha)
            or not 0 < int(item.get('size', 0)) <= limit):
        raise ValueError('Missing Drive checksum or unsupported backup size')
    if path.suffix == '.json' and _GROUPS.fullmatch(item['name'])[1] != sha.lower():
        raise ValueError('Group backup filename does not match its checksum')
    drive.download(item, path)
    with path.open('rb') as handle:
        if path.stat().st_size != int(item['size']) or hashlib.file_digest(handle, 'sha256').hexdigest() != sha.lower():
            raise ValueError('Downloaded backup integrity mismatch')


def _populated(target):
    return target.exists() and (not target.is_dir() or any(target.iterdir()))


def _publish(stage, target):
    # Same filesystem rename. rmdir cannot remove a nonempty folder, even if
    # another client writes its first note immediately after the last check.
    if local_path(target) != target or _populated(target):
        raise ValueError('Restore destination changed during download')
    existed = target.exists()
    if existed:
        target.rmdir()
    try:
        rename_new(stage, target)
    except OSError:
        if existed:
            target.mkdir(exist_ok=True)
        raise


def restore_from_drive(destination, drive, *, project_roots=None):
    """Never merge into existing data. Fail before publication on any incomplete source."""
    target = local_path(destination)
    if _populated(target):
        raise ValueError('Use a new or empty vault for Drive restoration')
    catalog, groups = _catalog(drive)
    roots = validate_roots(target, {} if project_roots is None else project_roots, catalog)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.oa-', dir=target.parent) as temp:
        stage = Path(temp) / 'vault'
        archives = {}
        for index, (pid, item) in enumerate(catalog.items()):
            archive = Path(temp) / f'{index}.zip'
            _download(drive, item, archive)
            archives[pid] = archive
        # A child registration must be added after its parent. If its files
        # were already included in an older parent archive, do not merge them.
        projects = {pid: extract_project(archives[pid], stage)
                    for pid in sorted(archives, key=lambda key: project_depth(archives[key]))}
        try:
            report = restore_registrations(stage, target, projects, roots, drive.folder_id)
            records = links = 0
            for pid in projects:
                count, verified = verify_project(stage, pid)
                records += count
                links += verified
            settings = _settings_file(projects, catalog, groups)
            source = None
            if settings:
                source = Path(temp) / 'groups.json'
                _download(drive, settings, source)
            report.update(restore_groups(stage, source))
        except (TypeError, KeyError, AttributeError, RecursionError) as exc:
            raise ValueError('Invalid data in project backup') from exc
        if _catalog(drive) != (catalog, groups):
            raise ValueError('Drive backups changed during restore. Retry on next startup')
        report.update(schema=1, restored_at=now(), project_count=len(projects), record_count=records,
                      verified_message_links=links, project_archives={pid: item['name'] for pid, item in catalog.items()},
                      group_backup=settings['name'] if settings else None)
        atomic(stage / '.obsidian_agent/drive-restore.json', encoded(report))
        _publish(stage, target)
        return report


def _options(settings):
    options = settings.config.get('drive_restore', {})
    if not isinstance(options, dict) or type(options.get('enabled', False)) is not bool:
        raise ValueError('Invalid [drive_restore] configuration')
    return options


def _configured_target(settings):
    if settings.vault_source == 'default':
        raise ValueError('Drive restore requires an explicit vault_path')
    raw = (os.environ.get('OBSIDIAN_VAULT_PATH') if settings.vault_source == 'environment'
           else settings.config.get('vault_path'))
    target = local_path(raw)
    if target != settings.vault_path:
        raise ValueError('Drive restore requires an unambiguous vault path')
    return target


def _connect(options):
    folder = _identifier(options.get('folder_id'))
    return GoogleDrive(folder, get_access_token())


def bootstrap(settings):
    """Only invoked by the MCP entry point, never by imports, hooks or regular CLI calls."""
    options = _options(settings)
    if not options.get('enabled'):
        return None
    target = _configured_target(settings)
    if _populated(target):
        return None
    return restore_from_drive(target, _connect(options), project_roots=options.get('project_roots'))


def launch():
    """Installed console entry point. Prepare an empty vault before server initialization."""
    if len(sys.argv) == 1:
        bootstrap(load_settings(_ROOT))
    from server import cli_entry
    return cli_entry()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--list', action='store_true', help='List latest backup filenames without downloading')
    mode.add_argument('--authorize', action='store_true', help='Authorize this device and immediately restore')
    mode.add_argument('--bind-roots', action='store_true', help='Connect unmapped restored checkouts offline')
    args = parser.parse_args(argv)
    try:
        settings = load_settings(_ROOT)
        options = _options(settings)
        if args.list:
            projects, groups = _catalog(_connect(options))
            result = dict(projects={pid: item['name'] for pid, item in projects.items()},
                          group_backups=len(groups))
        elif args.bind_roots:
            result = bind_roots(_configured_target(settings), options.get('project_roots'))
        else:
            target = _configured_target(settings)
            if _populated(target):
                raise ValueError('Use a new or empty vault for Drive restoration')
            if args.authorize:
                _identifier(options.get('folder_id'))
                authorize_drive()
            result = restore_from_drive(target, _connect(options), project_roots=options.get('project_roots'))
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
