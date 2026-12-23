"""App-private folders and append-only archives for public Drive installations."""
from contextlib import closing
from datetime import datetime
import hashlib
from http import client
from pathlib import Path
import re
import stat
from urllib.parse import parse_qs, urlencode, urlsplit

from obsidian_agent import sync_drive
from obsidian_agent.drive_backup import _identifier
from obsidian_agent.drive_restore import _GROUPS, _ZIP
from obsidian_agent.record_io import checked, encoded
from obsidian_agent.restore_drive import _read_object


_MARKER = 'obsidianAgentPublic'
_ROLES = {'sync': 'obsidianAgentSync', 'backup': 'obsidianAgentBackup'}
_NAMES = {'sync': 'Obsidian Agent Sync', 'backup': 'Obsidian Agent Backups'}
_FOLDER = sync_drive._FOLDER_TYPE
_FIELDS = sync_drive._FOLDER_FIELDS
_FILES = '/drive/v3/files'
_HOST = 'www.googleapis.com'
_UPLOAD = '/upload/drive/v3/files'
_CHUNK = 4 * 1024**2


def _headers(token_file):
    token = sync_drive.public_access_token(8, token_file=str(token_file))
    return {'Authorization': 'Bearer ' + token}


def _list(headers, query, fields):
    params = dict(q=query, fields=f'nextPageToken,incompleteSearch,files({fields})',
                  spaces='drive', pageSize=200)
    seen, pages = set(), set()
    while True:
        page = sync_drive._request(_FILES + '?' + urlencode(params), headers, timeout=8)
        if page.get('incompleteSearch', False) is not False or not isinstance(page.get('files'), list):
            raise ValueError('Incomplete public Drive listing')
        for item in page['files']:
            if not isinstance(item, dict) or _identifier(item.get('id')) in seen:
                raise ValueError('Invalid or duplicated Drive file')
            seen.add(item['id'])
            yield item
        if 'nextPageToken' not in page:
            break
        token = page['nextPageToken']
        if not isinstance(token, str) or not token or token in pages:
            raise ValueError('Invalid Drive page token')
        pages.add(token)
        params['pageToken'] = token


def _private(item):
    return (isinstance(item, dict) and item.get('trashed') is False
            and item.get('ownedByMe') is True and item.get('shared') is False)


def _identity(folder):
    """Both folder IDs are reserved before writing either one. Never infer a pair by name."""
    if not _private(folder) or folder.get('mimeType') != _FOLDER:
        raise ValueError('Expected a private Drive folder')
    props = folder.get('appProperties')
    if not isinstance(props, dict) or props.get(_MARKER) != 'v1':
        raise ValueError('Not a public-install folder')
    ids = dict(sync=_identifier(props.get('obsidianAgentPair')),
               backup=_identifier(props.get('obsidianAgentBackupId')))
    roles = [role for role, key in _ROLES.items() if key in props]
    if (ids['sync'] == ids['backup'] or len(roles) != 1
            or props[_ROLES[roles[0]]] != 'v1' or folder.get('id') != ids[roles[0]]):
        raise ValueError('Invalid Drive folder pairing')
    return roles[0], ids


def validate_sync_folder(folder_resource, backup_id):
    role, ids = _identity(folder_resource)
    if role != 'sync' or ids['backup'] != _identifier(backup_id):
        raise ValueError('Sync folder does not match the public backup folder')
    return ids['sync']


def _pairs(headers):
    query = f"trashed = false and mimeType = '{_FOLDER}' and appProperties has {{ key='{_MARKER}' and value='v1' }}"
    pairs, identities = {}, {}
    for folder in _list(headers, query, _FIELDS):
        properties = folder.get('appProperties', {})
        if not isinstance(properties, dict):
            raise ValueError('Malformed Drive folder metadata')
        if _MARKER not in properties:
            continue
        role, ids = _identity(folder)
        if any(identities.setdefault(value, ids) != ids for value in ids.values()):
            raise ValueError('Conflicting Drive folder IDs')
        pair = pairs.setdefault(ids['sync'], dict(sync=None, backup=None, pair=ids['sync']))
        pair[role] = folder['id']
    return pairs, identities


def list_pairs(token_file: Path):
    """Read-only discovery. A missing peer is pending setup, not an empty new account."""
    pairs, _ = _pairs(_headers(token_file))
    return [pairs[key] for key in sorted(pairs)]


def _verify(headers, ids):
    for expected, value in ids.items():
        folder = sync_drive._file_request(_FILES + '/' + value, _FIELDS, headers, timeout=8)
        if _identity(folder) != (expected, ids):
            raise ValueError('Unexpected public Drive folder')


def ensure_pair(token_file: Path, selected):
    """Confirm a fresh selection and complete only the missing side of an interrupted setup."""
    headers = _headers(token_file)
    pairs, identities = _pairs(headers)
    if selected is None:
        if pairs:
            raise ValueError('A Drive folder appeared since preview. Review again')
        result = sync_drive._request(_FILES + '/generateIds?count=2&space=drive', headers, timeout=8)
        generated = result.get('ids')
        if not isinstance(generated, list) or len(generated) != 2 or generated[0] == generated[1]:
            raise ValueError('Missing distinct reserved folder IDs')
        ids = dict(sync=_identifier(generated[0]), backup=_identifier(generated[1]))
        current = dict(sync=None, backup=None)
    else:
        if not isinstance(selected, dict) or pairs.get(_identifier(selected.get('pair'))) != selected:
            raise ValueError('Stale public Drive folder selection')
        ids = identities[selected['pair']]
        current = selected
    for role, key in _ROLES.items():
        if current[role] is not None:
            continue
        # Pre-generated IDs prevent the same interrupted POST from creating a second folder.
        props = {_MARKER: 'v1', key: 'v1', 'obsidianAgentPair': ids['sync'], 'obsidianAgentBackupId': ids['backup']}
        data = dict(id=ids[role], name=_NAMES[role], mimeType=_FOLDER, appProperties=props)
        folder = sync_drive._file_request(_FILES, _FIELDS, {**headers, 'Content-Type': 'application/json'},
                                          encoded(data), timeout=8)
        if _identity(folder) != (role, ids):
            raise ValueError('Unexpected new Drive folder')
    _verify(headers, ids)
    final, _ = _pairs(headers)
    pair = dict(ids, pair=ids['sync'])
    if final.get(ids['sync']) != pair or final.keys() - pairs.keys() - {ids['sync']}:
        raise ValueError('Concurrent Drive folder creation. Review again')
    return pair


def _archive(name, size, sha):
    if not isinstance(name, str) or not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha):
        raise ValueError('Missing backup name or hash')
    project = _ZIP.fullmatch(name)
    if project and 0 < size <= 4 * 1024**3:
        datetime.strptime(project[2], '%Y-%m-%d-%H%M')
        return 'application/zip'
    group = _GROUPS.fullmatch(name)
    if group and group[1] == sha and 0 < size <= 16 * 1024**2:
        return 'application/json'
    raise ValueError('Invalid backup filename, size or hash')


def _location(value):
    if not isinstance(value, str) or any(ord(c) <= 32 or ord(c) >= 127 for c in value):
        raise ValueError('Missing or invalid Google Drive upload URL')
    parsed = urlsplit(value)
    sessions = parse_qs(parsed.query).get('upload_id', [])
    if (parsed.scheme != 'https' or parsed.netloc != _HOST or parsed.path != _UPLOAD
            or parsed.fragment or len(sessions) != 1):
        raise ValueError('Untrusted Google Drive upload URL')
    return _UPLOAD + '?' + parsed.query


def _send(method, path, headers, body):
    """Manually process the resumable protocol. Never forward a grant to a redirect."""
    try:
        with closing(client.HTTPSConnection(_HOST, timeout=30)) as connection:
            connection.request(method, path, body=body, headers=headers)
            with connection.getresponse() as response:
                if method == 'POST' and response.status == 200:
                    return _location(response.getheader('Location'))
                if method == 'PUT':
                    if response.status in (200, 201):
                        return _read_object(response)
                    if response.status == 308:
                        match = re.fullmatch(r'bytes=0-([0-9]{1,10})', response.getheader('Range') or '')
                        if match:
                            return int(match[1]) + 1
                raise ValueError(f'Google backup transfer failed (HTTP {response.status})')
    except (client.HTTPException, OSError):
        raise sync_drive.DriveConnectionError('Google backup transfer interrupted') from None


class _BackupStore:
    def __init__(self, ids, token_file):
        self._ids = ids
        self._token_file = token_file
        self._headers = None
        self.folder_id = ids['backup']
        self._catalog = None

    def _open(self):
        if self._headers is None:
            headers = _headers(self._token_file)
            _verify(headers, self._ids)
            self._headers = headers

    def _validate(self, item):
        if (not _private(item) or item.get('parents') != [self.folder_id]
                or not re.fullmatch(r'[0-9]{1,10}', str(item.get('size')))
                or not isinstance(item.get('modifiedTime'), str)
                or datetime.fromisoformat(item['modifiedTime']).tzinfo is None
                or not re.fullmatch(r'[0-9]+', str(item.get('version')))):
            raise ValueError('Unexpected backup metadata')
        _identifier(item.get('id'))
        mime = _archive(item.get('name'), int(item['size']), item.get('sha256Checksum'))
        if item.get('mimeType') != mime:
            raise ValueError('Unexpected backup MIME type')
        return item

    def list_files(self):
        self._open()
        query = f"'{self.folder_id}' in parents and trashed = false and name contains 'obsidian-'"
        self._catalog = None
        catalog = {}
        for item in _list(self._headers, query, sync_drive._FILE_FIELDS):
            self._validate(item)
            if item['name'] in catalog:
                raise ValueError('Ambiguous Drive backup filename')
            catalog[item['name']] = item
        self._catalog = catalog
        return list(catalog.values())

    def upload(self, name, path):
        path = Path(path).absolute()
        info = checked(path.anchor, path).lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('Expected a regular backup file')
        size = info.st_size
        with path.open('rb') as stream:
            sha = hashlib.file_digest(stream, 'sha256').hexdigest()
            mime = _archive(name, size, sha)
            if self._catalog is None:
                self.list_files()
            if name in self._catalog:
                existing = self._catalog[name]
                if existing['sha256Checksum'] != sha or int(existing['size']) != size:
                    raise ValueError('Conflicting Drive backup filename')
                return existing
            metadata = encoded(dict(name=name, parents=[self.folder_id], mimeType=mime))
            target = _UPLOAD + '?' + urlencode(dict(uploadType='resumable', fields=sync_drive._FILE_FIELDS))
            headers = {**self._headers, 'Content-Type': 'application/json', 'X-Upload-Content-Type': mime,
                       'X-Upload-Content-Length': str(size)}
            # A disconnected response could still mean Google received the entire archive.
            # Only reuse this listing if the final upload metadata matches our file.
            previous, self._catalog = self._catalog, None
            upload_url = _send('POST', target, headers, metadata)
            offset = 0
            while offset < size:
                stream.seek(offset)
                chunk = stream.read(min(size - offset, _CHUNK))
                if not chunk:
                    raise ValueError('Local backup truncated during upload')
                end = offset + len(chunk)
                headers = {**self._headers, 'Content-Type': mime,
                           'Content-Range': f'bytes {offset}-{end-1}/{size}', 'Content-Length': str(len(chunk))}
                result = _send('PUT', upload_url, headers, chunk)
                if isinstance(result, dict):
                    item = self._validate(result)
                    if (end != size or item['name'] != name or int(item['size']) != size
                            or item['sha256Checksum'] != sha):
                        raise ValueError('Backup upload mismatch')
                    self._catalog = previous
                    self._catalog[name] = item
                    return item
                if not offset < result <= end:
                    raise ValueError('Invalid resumable acknowledgement')
                offset = result
        raise ValueError('Missing final Drive backup acknowledgement')


def backup_store(sync_folder_id: str, backup_folder_id: str, token_file: Path, *, lazy=False):
    """Optionally defer the grant and folder checks until a backup is actually due."""
    ids = dict(sync=_identifier(sync_folder_id), backup=_identifier(backup_folder_id))
    if ids['sync'] == ids['backup']:
        raise ValueError('Use separate backup and sync folders')
    store = _BackupStore(ids, token_file)
    if not lazy:
        store._open()
    return store
