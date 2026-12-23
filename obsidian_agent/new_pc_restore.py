"""First installation from the private sync log. Never publish to Drive on the user's behalf."""
from pathlib import Path
import tempfile

from obsidian_agent import drive_restore, drive_sync, note_exchange, note_files, note_transport, sync_log
from obsidian_agent.drive_backup import _identifier
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import digest, encoded
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from obsidian_agent.restore_vault import local_path, validate_roots, verify_project
from obsidian_agent.sync_settings import portable_settings


class _Preview(dict):
    """Only the reviewable fields are serialized. A plain dict also works, without the cache."""


class _ReadOnly:
    """Pin one listing for the install. Reuse only content-addressed metadata from the preview."""

    def __init__(self, drive, preview=None):
        self.folder_id = _identifier(drive.folder_id)
        self._source = drive
        self._files = list(drive.list_files())
        listing = getattr(drive, 'list_note_files', None)
        self._notes = list(listing()) if listing else self._files
        self._cache = dict(getattr(preview, '_cache', {}))
        self.items = frozenset((i['name'], i['sha256Checksum'], str(i['size'])) for i in self._files + self._notes
                               if i['name'].startswith((sync_log._PREFIX, note_transport._NOTE_PREFIX)))
        self.fingerprint = digest(encoded([self.folder_id, sorted(self.items)]))

    def list_files(self):
        return self._files

    def list_note_files(self):
        return self._notes

    def download(self, item, destination):
        name = item['name']
        if name in self._cache:
            # sync_log verifies bytes against the fresh listing on every read.
            with destination.open('xb') as out:
                out.write(self._cache[name])
            return
        self._source.download(item, destination)
        match = sync_log._FILE.fullmatch(name)
        if match and not match[1]:
            self._cache[name] = destination.read_bytes()

    def upload(self, name, data):
        raise ValueError('A new PC may only download. Resolve outstanding changes on the source PC first')


def _inspect(snapshot):
    catalog = sync_log._catalog(snapshot)
    commits, scope = {}, None
    for name in sorted(catalog):
        part, sha = sync_log._FILE.fullmatch(name).groups()
        if part:
            continue
        commit = sync_log._download(snapshot, catalog, name)
        if scope is None:
            selection = commit['scope']
            scope = drive_sync._scope(None if selection == 'enrolled' else selection)
        sync_log._validate(commit, scope)
        for packet in commit['packets']:
            if not isinstance(packet, list) or not packet or any(
                    sync_log._name(ref, True) not in catalog for ref in packet):
                raise ValueError('Missing recording packet in Drive')
        commits[sha] = commit
    heads, remote = sync_log.remote_settings(commits)
    projects = remote['projects']
    if not projects:
        raise ValueError('No synchronized projects in the selected Drive folder')
    if len(heads) != 1:
        raise ValueError('Multiple project settings versions. Sync the original PC before restoring')
    if any(not drive_sync._included(row, scope, remote['drive']) for row in projects.values()):
        raise ValueError('Unexpected project outside Drive scope')
    store = note_transport.Store(snapshot, projects)
    notes = sorted(pid for pid, row in projects.items() if row['enabled'] and store.commits(pid))
    numbers = remote['numbers']
    preview = _Preview(scope=scope, projects=projects, note_projects=notes, folder_id=snapshot.folder_id,
                       project_numbers={pid: n for pid, n in numbers['projects'].items() if pid in projects},
                       groups=len(remote['groups']['groups']), fingerprint=snapshot.fingerprint,
                       numbers=len(numbers['projects']) + sum(map(len, numbers['chats'].values())))
    preview._cache = snapshot._cache
    preview.drive_policy = remote['drive']
    preview._heads = heads
    preview._items = snapshot.items
    return preview, remote


def _check_review(before, after):
    if before == after:
        return
    # The source PC may have saved new turns in the meantime. Only allow additions
    # to the record log, with all original objects and the exact settings head intact.
    if (isinstance(before, _Preview) and before._heads == after._heads
            and before._items < after._items
            and all(name.startswith(sync_log._PREFIX) for name, _, _ in after._items - before._items)
            and dict(before, fingerprint=after['fingerprint']) == after):
        return
    raise ValueError('Drive settings or files changed. Review the project list and retry')


def inspect_drive(drive):
    """Read registration metadata only. Do not download transcripts or note contents before approval."""
    try:
        return _inspect(_ReadOnly(drive))[0]
    except (TypeError, KeyError, AttributeError, RecursionError, OverflowError) as exc:
        raise ValueError('Invalid Drive sync catalog') from exc


def _set_preferences(stage, target, selected):
    registry = ProjectRegistry(stage)
    rows = registry.list()
    for row in rows:
        if row['project_id'] in selected:
            row['sync_notes'] = True
        row['vault_root'] = str(target)
        del row['revision']
        row['revision'] = digest(encoded(row))
    registry._save(rows)
    return {r['project_id']: r for r in rows if r['project_id'] in selected}


def _download_notes(stage, snapshot, selected):
    if not selected:
        return 0
    for pid in selected:
        # A project with no receipts can still have a project-home memo.
        if not RecordStore(stage, pid)._path('views.json').exists():
            project_records(stage, pid)
    result = note_exchange.exchange(stage, snapshot, selected)
    if result['status'] != 'synced':
        raise ValueError('Could not verify all selected notes. Resolve note conflicts or retry')
    count = 0
    for pid in selected:
        _, state = note_exchange._state(stage, pid, snapshot.folder_id)
        local = note_files.scan(stage, pid)
        for key, item in state['base'].items():
            if key not in local or digest(local[key]) != item['sha']:
                raise ValueError('Restored note differs from Drive')
        count += len(state['base'])
    return count


def _stage(stage, target, snapshot, preview, remote, roots, selected):
    ids = None if preview['scope'] == 'enrolled' else preview['scope']
    result = drive_sync.sync_once(stage, snapshot, project_ids=ids, project_roots=roots)
    if result['status'] != 'synced' or portable_settings(stage, remote['projects']) != remote:
        raise ValueError('Incomplete project settings, groups, fixed numbers or conversation views')
    approved = _set_preferences(stage, target, selected)
    notes = _download_notes(stage, snapshot, approved)
    records = links = 0
    for pid in remote['projects']:
        count, verified = verify_project(stage, pid)
        records += count
        links += verified
    if records != result['tracked_records'] or records != result['downloaded_records']:
        raise ValueError('Not all Drive recordings were restored')
    return dict(status='restored', projects=len(remote['projects']), records=records, links=links,
                groups=preview['groups'], numbers=preview['numbers'], notes=notes)


def restore(drive, preview, vault, *, roots, note_projects):
    """Publish a complete verified snapshot with one same-volume rename into an empty destination."""
    target = local_path(vault)
    if drive_restore._populated(target):
        raise ValueError('Choose a new or empty local vault')
    try:
        snapshot = _ReadOnly(drive, preview)
        confirmed, remote = _inspect(snapshot)
        _check_review(preview, confirmed)
        paths = validate_roots(target, roots, confirmed['projects'])
        if (not isinstance(note_projects, list) or len(set(note_projects)) != len(note_projects)
                or any(not confirmed['projects'].get(pid, {}).get('enabled') for pid in note_projects)):
            raise ValueError('Choose notes only from active synchronized projects')
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.oa-', dir=target.parent) as temp:
            stage = Path(temp) / 'vault'
            stage.mkdir()
            report = _stage(stage, target, snapshot, confirmed, remote, paths, note_projects)
            latest = _ReadOnly(drive, confirmed)
            if latest.fingerprint != snapshot.fingerprint:
                _check_review(confirmed, _inspect(latest)[0])
            validate_roots(target, paths, confirmed['projects'])
            drive_restore._publish(stage, target)
            return report
    except (TypeError, KeyError, AttributeError, RecursionError, OverflowError) as exc:
        raise ValueError('Invalid Drive snapshot') from exc
