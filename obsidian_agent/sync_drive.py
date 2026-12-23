"""Append-only Google Drive transport for one sync attempt. Login is explicit and per device."""
import argparse
from contextlib import closing
from http import client
import json
import os
from pathlib import Path
import re
from urllib.parse import urlencode
from uuid import uuid4

from obsidian_agent.drive_backup import _identifier
from obsidian_agent.record_io import checked, digest, encoded
from obsidian_agent.restore_drive import (_TOKEN_URI, _bearer, _credential_data, _credential_path,
                                           _private_output, _read_object)


MAX_BATCH_BYTES = 4 * 1024 * 1024
_SCOPE = 'https://www.googleapis.com/auth/drive.file'
_FOLDER_TYPE = 'application/vnd.google-apps.folder'
_FOLDER_FIELDS = 'id,mimeType,appProperties,trashed,ownedByMe,shared'
_FILE_FIELDS = 'id,name,parents,mimeType,trashed,ownedByMe,shared,size,sha256Checksum,modifiedTime,version'
_PREFIX = 'obsidian-sync-v1-'
_BATCH = re.compile(_PREFIX + r'(?:part-)?([a-f0-9]{64})\.json')
_NOTE_PREFIX = 'obsidian-notes-v1-'
_NOTE_BATCH = re.compile(_NOTE_PREFIX + r'(?P<part>part-)?(?P<pid>[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})-'
                         r'(?P<sha>[a-f0-9]{64})\.json')


def _batch_sha(name):
    if isinstance(name, str):
        if match := _BATCH.fullmatch(name):
            return match[1]
        if match := _NOTE_BATCH.fullmatch(name):
            return match['sha']
    return None


def authorize_sync() -> None:
    """Obtain a dedicated drive.file grant without changing the restore client's credentials."""
    client = _credential_path('OBSIDIAN_AGENT_SYNC_CLIENT_FILE')
    target = _credential_path('OBSIDIAN_AGENT_SYNC_TOKEN_FILE')
    if target.exists() or not target.parent.is_dir():
        raise ValueError('Use a new sync token file in an existing private directory')
    config = _credential_data(client).get('installed')
    if (not isinstance(config, dict) or config.get('token_uri') != _TOKEN_URI
            or config.get('auth_uri') not in ('https://accounts.google.com/o/oauth2/auth',
                                              'https://accounts.google.com/o/oauth2/v2/auth')
            or not config.get('client_id') or not config.get('client_secret')):
        raise ValueError('Expected a Google desktop OAuth client JSON')
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        raise ValueError('Install obsidian-agent[drive] for desktop authorization') from None
    try:
        flow = InstalledAppFlow.from_client_config({'installed': config}, scopes=[_SCOPE],
                                                    autogenerate_code_verifier=True)
        grant = flow.run_local_server(host='127.0.0.1', port=0, timeout_seconds=180,
                                      authorization_prompt_message=None, prompt='consent')
        if not grant.refresh_token or (grant.granted_scopes is not None and list(grant.granted_scopes) != [_SCOPE]):
            raise ValueError
        raw = encoded(dict(client_id=config['client_id'], client_secret=config['client_secret'],
                           scopes=[_SCOPE], token_uri=_TOKEN_URI, refresh_token=grant.refresh_token))
    except Exception:
        raise ValueError('Drive sync authorization failed or was cancelled') from None
    try:
        with _private_output(target) as output:
            output.write(raw)
    except OSError:
        raise ValueError('Unable to save sync credentials in the selected directory') from None


def public_client_id(value):
    if not isinstance(value, str) or not re.fullmatch(
            r'[A-Za-z0-9][A-Za-z0-9_-]{0,254}\.apps\.googleusercontent\.com', value):
        raise ValueError('Invalid public desktop client ID')
    return value


def authorize_public(client_id, token_file):
    """Desktop public client using a loopback redirect and a fresh PKCE verifier."""
    from obsidian_agent.device_token import protect
    client_id = public_client_id(client_id)
    target = Path(token_file)
    if (not target.is_absolute() or target.drive.startswith('\\') or target.exists()
            or not checked(target.anchor, target).parent.is_dir()):
        raise ValueError('Use a new local device token file')
    from google_auth_oauthlib.flow import InstalledAppFlow

    class PublicFlow(InstalledAppFlow):
        def fetch_token(self, **kwargs):
            # requests-oauthlib defaults to HTTP Basic unless the ID goes in the body.
            return super().fetch_token(include_client_id=True, **kwargs)

    config = dict(client_id=client_id, client_secret=None, token_uri=_TOKEN_URI,
                  auth_uri='https://accounts.google.com/o/oauth2/v2/auth')
    try:
        flow = PublicFlow.from_client_config({'installed': config}, scopes=[_SCOPE],
                                             autogenerate_code_verifier=True)
        grant = flow.run_local_server(host='127.0.0.1', port=0, timeout_seconds=180,
                                      authorization_prompt_message=None, prompt='consent select_account')
        if not grant.refresh_token or (grant.granted_scopes is not None and list(grant.granted_scopes) != [_SCOPE]):
            raise ValueError
        raw = encoded(dict(profile='external-v1', client_id=client_id, token_uri=_TOKEN_URI,
                           scopes=[_SCOPE], refresh_token=grant.refresh_token))
    except Exception:
        raise ValueError('Drive sync authorization failed or was cancelled') from None
    with _private_output(target) as output:
        output.write(protect(raw))


def public_access_token(timeout, *, token_file):
    """Require an explicit, separate external profile. Personal environment overrides do not apply."""
    from obsidian_agent.device_token import unprotect
    path = Path(token_file)
    if not path.is_absolute() or path.drive.startswith('\\'):
        raise ValueError('Expected an absolute public sync token path')
    path = checked(path.anchor, path)
    if path.stat().st_size > 65536:
        raise ValueError('Invalid public Drive credentials')
    data = json.loads(unprotect(path.read_bytes()))
    if (not isinstance(data, dict) or data.get('profile') != 'external-v1'
            or 'client_secret' in data or data.get('scopes') != [_SCOPE]
            or data.get('token_uri') != _TOKEN_URI or not isinstance(data.get('refresh_token'), str)
            or not data['refresh_token']):
        raise ValueError('Invalid public Drive credentials')
    body = urlencode(dict(grant_type='refresh_token', client_id=public_client_id(data.get('client_id')),
                          refresh_token=data['refresh_token']))
    headers = {'Content-Type': 'application/x-www-form-urlencoded'}
    result = _request('/token', headers, body, host='oauth2.googleapis.com', timeout=timeout)
    if result.get('scope', _SCOPE) != _SCOPE:
        raise ValueError('Unexpected Drive sync token scope')
    return _bearer(result.get('access_token'))


class DriveConnectionError(ValueError):
    """Transport interrupted before a response could be read and validated."""


def _request(path, headers, body=None, *, timeout, host='www.googleapis.com', size=None):
    # No automatic redirects, token replay, retries or exceptions containing response bodies.
    try:
        with closing(client.HTTPSConnection(host, timeout=timeout)) as connection:
            connection.request('GET' if body is None else 'POST', path, headers=headers, body=body)
            with connection.getresponse() as response:
                if response.status != 200:
                    raise ValueError(f'Drive sync failed (HTTP {response.status})')
                return _read_object(response) if size is None else response.read(size + 1)
    except (client.HTTPException, OSError):
        raise DriveConnectionError('Drive sync request failed or was interrupted') from None


def _access_token(timeout, token_file=None):
    # Only a new personal profile opts into the relay. An existing login
    # (including an inherited token override) must never go to that host.
    if isinstance(token_file, str) and Path(token_file).name == 'personal-login.dpapi':
        from obsidian_agent.personal_pc import access_token
        return access_token(timeout, token_file)
    if 'OBSIDIAN_AGENT_SYNC_ACCESS_TOKEN' in os.environ:
        return _bearer(os.environ['OBSIDIAN_AGENT_SYNC_ACCESS_TOKEN'])
    if 'OBSIDIAN_AGENT_SYNC_TOKEN_FILE' in os.environ or token_file is None:
        path = _credential_path('OBSIDIAN_AGENT_SYNC_TOKEN_FILE')
    else:
        # Hooks can be launched by an app that predates the environment update.
        # Never change process-wide credentials while other MCP calls are running.
        path = Path(token_file) if isinstance(token_file, str) else Path()
        if not path.is_absolute() or path.drive.startswith('\\'):
            raise ValueError('Expected an absolute local sync token path')
        path = checked(path.anchor, path)
    data = _credential_data(path)
    keys = ('client_id', 'client_secret', 'refresh_token')
    if (data.get('scopes') != [_SCOPE] or data.get('token_uri') != _TOKEN_URI
            or any(not isinstance(data.get(key), str) or not data[key] for key in keys)):
        raise ValueError('Invalid Drive sync credentials')
    body = urlencode(dict(grant_type='refresh_token', **{key: data[key] for key in keys}))
    headers = {'Content-Type': 'application/x-www-form-urlencoded'}
    result = _request('/token', headers, body, host='oauth2.googleapis.com', timeout=timeout)
    if result.get('scope', _SCOPE) != _SCOPE:
        raise ValueError('Unexpected Drive sync token scope')
    return _bearer(result.get('access_token'))


def _file_request(path, fields, headers, body=None, *, timeout):
    url = path + ('&' if '?' in path else '?') + urlencode(dict(fields=fields))
    return _request(url, headers, body, timeout=timeout)


def _folder_id(item):
    if (item.get('mimeType') != _FOLDER_TYPE or item.get('trashed') is not False
            or item.get('ownedByMe') is not True or item.get('shared') is not False
            or not isinstance(item.get('appProperties'), dict)
            or item['appProperties'].get('obsidianAgentSync') != 'v1'):
        raise ValueError('Use an unshared sync folder created by this application')
    return _identifier(item.get('id'))


def create_folder() -> str:
    """Create once on the first PC. Reuse its ID and the same account and app on the other PCs."""
    headers = {'Authorization': 'Bearer ' + _access_token(8), 'Content-Type': 'application/json'}
    metadata = dict(name='Obsidian Agent Sync', mimeType=_FOLDER_TYPE,
                    appProperties={'obsidianAgentSync': 'v1'})
    return _folder_id(_file_request('/drive/v3/files', _FOLDER_FIELDS, headers, encoded(metadata), timeout=8))


class _SyncDrive:
    def __init__(self, folder_id, timeout, token_file=None, *, public_backup_id=None):
        self.folder_id = _identifier(folder_id)
        self._timeout = timeout
        token = (_access_token(timeout, token_file) if public_backup_id is None
                 else public_access_token(timeout, token_file=token_file))
        self._headers = {'Authorization': 'Bearer ' + token}
        folder = _file_request('/drive/v3/files/' + self.folder_id, _FOLDER_FIELDS, self._headers, timeout=timeout)
        if _folder_id(folder) != self.folder_id:
            raise ValueError('Sync folder identity mismatch')
        if public_backup_id is not None:
            from obsidian_agent.public_drive import validate_sync_folder
            validate_sync_folder(folder, public_backup_id)

    def _file_id(self, item):
        if (not isinstance(item, dict) or item.get('parents') != [self.folder_id]
                or item.get('trashed') is not False):
            raise ValueError('Unexpected file outside sync folder')
        return _identifier(item.get('id'))

    def _batch(self, item):
        self._file_id(item)
        name, size = item.get('name'), str(item.get('size'))
        expected = _batch_sha(name)
        if (not expected or item.get('mimeType') != 'application/json'
                or item.get('ownedByMe') is not True or item.get('shared') is not False
                or item.get('sha256Checksum') != expected or not re.fullmatch('[0-9]{1,7}', size)
                or not 0 < int(size) <= MAX_BATCH_BYTES):
            raise ValueError('Invalid sync batch metadata')
        return item

    def list_files(self) -> list[dict]:
        return self._list(_PREFIX)

    def list_note_files(self) -> list[dict]:
        return self._list(_NOTE_PREFIX)

    def _list(self, prefix):
        params = dict(q=f"'{self.folder_id}' in parents and trashed = false and name contains '{prefix}'",
                      fields=f'nextPageToken,incompleteSearch,files({_FILE_FIELDS})', pageSize=200)
        files, ids, pages = [], set(), set()
        while True:
            page = _request('/drive/v3/files?' + urlencode(params), self._headers, timeout=self._timeout)
            if page.get('incompleteSearch', False) is not False or not isinstance(page.get('files'), list):
                raise ValueError('Incomplete sync listing')
            for item in page['files']:
                file_id = self._file_id(item)
                if file_id in ids:
                    raise ValueError('Duplicate file ID in sync listing')
                ids.add(file_id)
                if str(item.get('name')).startswith(prefix):
                    files.append(self._batch(item))
            if 'nextPageToken' not in page:
                return files
            token = page['nextPageToken']
            if not isinstance(token, str) or not token or token in pages:
                raise ValueError('Invalid sync page token')
            pages.add(token)
            params['pageToken'] = token

    def download(self, item: dict, destination: Path) -> None:
        size = int(self._batch(item)['size'])
        destination = Path(destination).absolute()
        with _private_output(checked(destination.anchor, destination)) as output:
            data = _request('/drive/v3/files/' + item['id'] + '?alt=media', self._headers,
                            timeout=self._timeout, size=size)
            if len(data) != size or digest(data) != item['sha256Checksum']:
                raise ValueError('Sync download size or checksum mismatch')
            output.write(data)

    def upload(self, name: str, data: bytes) -> dict:
        """Create only. Reconcile uncertain outcomes by content hash on the next sync."""
        expected = _batch_sha(name)
        if (not isinstance(data, bytes) or not 0 < len(data) <= MAX_BATCH_BYTES
                or expected != digest(data)):
            raise ValueError('Sync batch name must match its content and size limit')
        boundary = uuid4().hex
        metadata = encoded(dict(name=name, mimeType='application/json', parents=[self.folder_id]))
        headers = {**self._headers, 'Content-Type': 'multipart/related; boundary=' + boundary}
        separator = b'--' + boundary.encode('ascii')
        part = separator + b'\r\nContent-Type: application/json\r\n\r\n'
        body = part + metadata + b'\r\n' + part + data + b'\r\n' + separator + b'--\r\n'
        result = _file_request('/upload/drive/v3/files?uploadType=multipart', 'id', headers, body,
                               timeout=self._timeout)
        file_id = _identifier(result.get('id'))
        item = self._batch(_file_request('/drive/v3/files/' + file_id, _FILE_FIELDS, self._headers,
                                         timeout=self._timeout))
        if item['id'] != file_id or item['name'] != name or int(item['size']) != len(data):
            raise ValueError('Uploaded sync batch metadata does not match')
        return item


def connect(folder_id: str, *, timeout: float = 8, token_file: str | None = None,
            public_backup_id=None) -> _SyncDrive:
    """Noninteractive. Each invocation checks the app-private folder before writing."""
    if type(timeout) not in (int, float) or not 0 < timeout <= 8:
        raise ValueError('Set a positive sync request timeout up to 8 seconds')
    if public_backup_id is not None:
        return _SyncDrive(folder_id, timeout, token_file, public_backup_id=_identifier(public_backup_id))
    return _SyncDrive(folder_id, timeout, token_file)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('authorize', help='Grant drive.file access for this PC')
    commands.add_parser('create-folder', help='Create one private sync folder on the first PC')
    args = parser.parse_args(argv)
    try:
        if args.command == 'authorize':
            authorize_sync()
            print('Drive sync authorized on this device.')
        else:
            print(json.dumps(dict(folder_id=create_folder())))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
