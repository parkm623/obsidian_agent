"""Read-only Google Drive access for one-shot restores. Only the CLI opens a browser."""
import argparse
from contextlib import contextmanager
import hashlib
from http import client
import json
import os
from pathlib import Path
import re
from urllib.parse import urlencode

from obsidian_agent.drive_backup import _identifier
from obsidian_agent.record_io import checked, encoded, read_json


_SCOPE = 'https://www.googleapis.com/auth/drive.readonly'
_TOKEN_URI = 'https://oauth2.googleapis.com/token'
_FIELDS = 'nextPageToken,incompleteSearch,files(id,name,parents,mimeType,trashed,size,sha256Checksum,modifiedTime,version)'
_MAX_JSON = 4 * 1024 * 1024


def _bearer(token):
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9._~+/-]+=*', token):
        raise ValueError('Invalid Drive access token')
    return token


@contextmanager
def _request(host, method, path, headers, body=None):
    # http.client never follows redirects. Do not replay a bearer/refresh token
    # elsewhere or include a response body in a client-visible exception.
    connection = client.HTTPSConnection(host, timeout=30)
    try:
        connection.request(method, path, headers=headers, body=body)
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError(f'Google request failed (HTTP {response.status})')
            yield response
    except (client.HTTPException, OSError):
        raise ValueError('Google request failed or interrupted') from None
    finally:
        connection.close()


def _read_object(response):
    raw = response.read(_MAX_JSON + 1)
    if len(raw) > _MAX_JSON:
        raise ValueError('Oversize Google response')
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError('Invalid Google response') from None
    if not isinstance(value, dict):
        raise ValueError('Invalid Google response')
    return value


@contextmanager
def _private_output(path):
    output = open(path, 'xb', opener=lambda name, flags: os.open(name, flags, 0o600))
    try:
        with output:
            yield output
    except BaseException:
        path.unlink(missing_ok=True)
        raise


class GoogleDrive:
    def __init__(self, folder_id: str, access_token: str):
        self.folder_id = _identifier(folder_id)
        self._headers = {'Authorization': 'Bearer ' + _bearer(access_token)}

    def _file_id(self, item):
        if (not isinstance(item, dict) or item.get('parents') != [self.folder_id]
                or item.get('trashed') is not False):
            raise ValueError('Unexpected Drive file outside the restore folder')
        return _identifier(item.get('id'))

    def list_files(self) -> list[dict]:
        params = dict(q=f"'{self.folder_id}' in parents and trashed = false", fields=_FIELDS,
                      supportsAllDrives='true', includeItemsFromAllDrives='true', pageSize=200)
        files, pages = {}, set()
        while True:
            path = '/drive/v3/files?' + urlencode(params)
            with _request('www.googleapis.com', 'GET', path, self._headers) as response:
                page = _read_object(response)
            if page.get('incompleteSearch', False) is not False or not isinstance(page.get('files'), list):
                raise ValueError('Incomplete Drive listing')
            for item in page['files']:
                key = self._file_id(item)
                if key in files:
                    raise ValueError('Duplicate file in Drive listing')
                files[key] = item
            if 'nextPageToken' not in page:
                return list(files.values())
            token = page['nextPageToken']
            if not isinstance(token, str) or not token or token in pages:
                raise ValueError('Invalid Drive page token')
            pages.add(token)
            params['pageToken'] = token

    def download(self, item: dict, destination: Path) -> None:
        file_id = self._file_id(item)
        size, checksum = item.get('size'), item.get('sha256Checksum')
        if (not isinstance(size, (int, str)) or not re.fullmatch(r'[0-9]{1,19}', str(size))
                or not isinstance(checksum, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', checksum)):
            raise ValueError('Drive size and SHA-256 are required')
        remaining = int(size)
        digest = hashlib.sha256()
        path = f'/drive/v3/files/{file_id}?alt=media&supportsAllDrives=true'
        destination = Path(destination).absolute()
        with _private_output(checked(destination.anchor, destination)) as output:
            with _request('www.googleapis.com', 'GET', path, self._headers) as response:
                while chunk := response.read(min(1024 * 1024, remaining + 1)):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise ValueError('Oversize Drive download')
                    output.write(chunk)
                    digest.update(chunk)
                if remaining or digest.hexdigest() != checksum.lower():
                    raise ValueError('Drive download failed size or SHA-256 verification')


def _credential_path(variable):
    path = Path(os.environ.get(variable, ''))
    if not path.is_absolute() or path.drive.startswith('\\'):
        raise ValueError(f'Set {variable} to an absolute local path')
    return checked(path.anchor, path)


def _credential_data(path):
    try:
        data = read_json(path)
    except (OSError, ValueError, RecursionError):
        raise ValueError('Drive credentials missing or invalid. Run Drive authorization.') from None
    if not isinstance(data, dict):
        raise ValueError('Invalid Drive credentials')
    return data


def get_access_token() -> str:
    """Non-interactive. Only use credentials explicitly configured for this device."""
    if 'OBSIDIAN_AGENT_DRIVE_ACCESS_TOKEN' in os.environ:
        return _bearer(os.environ['OBSIDIAN_AGENT_DRIVE_ACCESS_TOKEN'])
    data = _credential_data(_credential_path('OBSIDIAN_AGENT_DRIVE_TOKEN_FILE'))
    keys = ('client_id', 'client_secret', 'refresh_token')
    if (data.get('scopes') != [_SCOPE] or data.get('token_uri') != _TOKEN_URI
            or any(not isinstance(data.get(key), str) or not data[key] for key in keys)):
        raise ValueError('Invalid Drive read-only credentials')
    body = urlencode(dict(grant_type='refresh_token', **{key: data[key] for key in keys}))
    headers = {'Content-Type': 'application/x-www-form-urlencoded'}
    with _request('oauth2.googleapis.com', 'POST', '/token', headers, body) as response:
        result = _read_object(response)
    if result.get('scope', _SCOPE) != _SCOPE:
        raise ValueError('Unexpected Drive token scope')
    return _bearer(result.get('access_token'))


def authorize_drive() -> None:
    """Explicit desktop OAuth consent. The loopback server exits after this flow."""
    source = _credential_path('OBSIDIAN_AGENT_DRIVE_CLIENT_FILE')
    target = _credential_path('OBSIDIAN_AGENT_DRIVE_TOKEN_FILE')
    if target.exists() or not target.parent.is_dir():
        raise ValueError('Use a new token file in an existing private directory')
    config = _credential_data(source).get('installed')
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
        creds = flow.run_local_server(host='127.0.0.1', port=0, timeout_seconds=180,
                                      authorization_prompt_message=None, prompt='consent')
        if not creds.refresh_token or (creds.granted_scopes is not None and list(creds.granted_scopes) != [_SCOPE]):
            raise ValueError
        raw = encoded(dict(client_id=config['client_id'], client_secret=config['client_secret'],
                           scopes=[_SCOPE], token_uri=_TOKEN_URI, refresh_token=creds.refresh_token))
    except Exception:
        raise ValueError('Drive read-only authorization failed or was cancelled') from None
    try:
        with _private_output(target) as output:
            output.write(raw)
    except OSError:
        raise ValueError('Unable to save Drive credentials in the selected directory') from None


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['authorize'])
    parser.parse_args()
    try:
        authorize_drive()
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print('Drive read-only access authorized on this device.')
