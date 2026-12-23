"""First-run setup for a new device. Only the one-shot installer opens a login window."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlencode

from obsidian_agent import project_note, sync_drive
from obsidian_agent.restore_drive import _private_output
from obsidian_agent.restore_vault import local_path, validate_roots


@dataclass
class Selection:
    vault: Path
    roots: dict[str, Path]
    note_projects: list[str]
    clients: list[str]
    hooks: bool


@contextmanager
def _environment(**changes):
    """Used only inside this dedicated setup process, never from a running MCP server."""
    before = {key: os.getenv(key) for key in changes}
    try:
        for key, value in changes.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = str(value)
        yield
    finally:
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def folders(token):
    """Look up folders by this OAuth app's private property. Never use a display name match."""
    bearer = sync_drive._access_token(8, token_file=str(token))
    params = dict(q="trashed = false and 'me' in owners and mimeType = 'application/vnd.google-apps.folder' "
                    "and appProperties has { key='obsidianAgentSync' and value='v1' }",
                  fields=f'nextPageToken,incompleteSearch,files({sync_drive._FOLDER_FIELDS})',
                  pageSize=100, spaces='drive')
    candidates, seen = [], set()
    while True:
        page = sync_drive._request('/drive/v3/files?' + urlencode(params),
                                   {'Authorization': 'Bearer ' + bearer}, timeout=8)
        if page.get('incompleteSearch', False) is not False or not isinstance(page.get('files'), list):
            raise ValueError('Incomplete sync folder search')
        for item in page['files']:
            if not isinstance(item, dict):
                raise ValueError('Invalid folder response')
            try:
                folder = sync_drive._folder_id(item)
            except ValueError:
                continue
            if folder in candidates:
                raise ValueError('Duplicate sync folder')
            candidates.append(folder)
        if 'nextPageToken' not in page:
            break
        more = page['nextPageToken']
        if not isinstance(more, str) or not more or more in seen:
            raise ValueError('Invalid folder search page')
        seen.add(more)
        params['pageToken'] = more
    if not candidates:
        raise ValueError('No private sync folder found')
    return candidates


class _ProgressDrive:
    """Expose only the three read methods and folder ID needed by the installer."""
    def __init__(self, drive, progress):
        self._drive = drive
        self.folder_id = drive.folder_id
        self.progress = progress
        self.downloads = 0

    def list_files(self):
        return self._drive.list_files()

    def list_note_files(self):
        return self._drive.list_note_files()

    def download(self, item, destination):
        try:
            self._drive.download(item, destination)
        except sync_drive.DriveConnectionError:
            # Only retry a single interrupted read into a still unused temporary path.
            if destination.exists():
                raise
            self._drive.download(item, destination)
        self.downloads += 1
        self.progress(self.downloads)


def _toml(vault, folder, scope, token):
    fields = {'folder_id': folder, 'token_file': str(token)}
    if scope != 'enrolled':
        fields['project_ids'] = scope
    lines = [f'vault_path = {json.dumps(str(vault), ensure_ascii=False)}', '', '[drive_sync]', 'enabled = true']
    lines.extend(f'{name} = {json.dumps(value, ensure_ascii=False)}' for name, value in fields.items())
    return ('\n'.join(lines) + '\n').encode('utf-8')


class Session:
    """Reserve an isolated local device profile. Cancelled logins never enroll a project."""
    def __init__(self, base, home, client):
        self.home = home
        self.client = local_path(client) if client is not None else None
        self.app = Path(__file__).resolve().parents[1]
        base = local_path(base)
        base.mkdir(parents=True, exist_ok=True)
        self.profile = Path(tempfile.mkdtemp(prefix='device-', dir=base))
        self.token = self.profile / 'sync-token.json'
        self.config = self.profile / 'obsidian_agent.toml'
        self.targets = {}
        self.options = []
        self.preview = self.drive = None
        self.published = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        if not self.published and self.profile.exists():
            self.token.unlink(missing_ok=True)
            self.config.unlink(missing_ok=True)
            self.profile.rmdir()

    def login(self):
        with _environment(OBSIDIAN_AGENT_SYNC_CLIENT_FILE=self.client,
                          OBSIDIAN_AGENT_SYNC_TOKEN_FILE=self.token,
                          OBSIDIAN_AGENT_SYNC_ACCESS_TOKEN=None):
            sync_drive.authorize_sync()

    def discover(self):
        from obsidian_agent.new_pc_clients import client_targets
        self.targets = client_targets(self.home)
        with _environment(OBSIDIAN_AGENT_SYNC_TOKEN_FILE=None, OBSIDIAN_AGENT_SYNC_ACCESS_TOKEN=None):
            self.options = folders(self.token)
        return self.options

    def inspect(self, folder, progress):
        from obsidian_agent.new_pc_clients import discover_roots
        from obsidian_agent.new_pc_restore import inspect_drive
        if folder not in self.options:
            raise ValueError('Unknown sync folder')
        self.preview = self.drive = None
        with _environment(OBSIDIAN_AGENT_SYNC_TOKEN_FILE=None, OBSIDIAN_AGENT_SYNC_ACCESS_TOKEN=None):
            connection = sync_drive.connect(folder, token_file=str(self.token))
        drive = _ProgressDrive(connection, progress)
        preview = inspect_drive(drive)
        roots = discover_roots(preview['projects'], self.home)
        self.drive, self.preview = drive, preview
        return preview, roots

    def validate(self, choices):
        if self.published or not self.preview or not self.token.is_file():
            raise ValueError('No active preview')
        vault = local_path(choices.vault)
        if vault.exists() and (not vault.is_dir() or any(vault.iterdir())):
            raise ValueError('The selected vault already has local files')
        if not vault.parent.is_dir():
            raise ValueError('Missing parent directory')
        projects = self.preview['projects']
        eligible = {pid for pid, row in projects.items() if row['enabled']}
        if (not set(choices.clients) <= self.targets.keys() or type(choices.hooks) is not bool
                or not set(choices.note_projects) <= eligible):
            raise ValueError('Selection not in preview')
        roots = validate_roots(vault, choices.roots, projects)
        for path in [vault, *roots.values()]:
            for private in (self.profile.parent, self.app):
                if path.is_relative_to(private) or private.is_relative_to(path):
                    raise ValueError('Selected location overlaps local setup files')
        return vault, roots

    def _configuration(self):
        return _toml(self.vault_target, self.drive.folder_id, self.preview['scope'], self.token)

    def _restore(self, vault, roots, choices):
        from obsidian_agent.new_pc_restore import restore
        return restore(self.drive, self.preview, vault, roots=roots, note_projects=choices.note_projects)

    def install(self, choices):
        from obsidian_agent.new_pc_clients import install_clients
        vault, roots = self.validate(choices)
        self.vault_target = vault
        targets = {client: self.targets[client] for client in choices.clients}
        data = self._configuration()
        with _private_output(self.config) as output:
            output.write(data)
        try:
            result = self._restore(vault, roots, choices)
        except BaseException:
            self.config.unlink(missing_ok=True)
            raise
        self.published = True
        # Keep a restored vault usable even if a running app locks a settings file.
        with _environment(OBSIDIAN_AGENT_CONFIG=self.config, OBSIDIAN_VAULT_PATH=vault):
            try:
                project_note.refresh_project_note(vault)
                result['panel'] = True
            except (OSError, ValueError, KeyError, TypeError):
                result['panel'] = False
        result['clients'] = install_clients(vault, self.config, targets, python=Path(sys.executable),
                                            app=self.app, hooks=choices.hooks)
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--client', type=Path)
    mode.add_argument('--public-client-id', type=sync_drive.public_client_id)
    args = parser.parse_args(argv)
    from obsidian_agent.new_pc_ui import launch
    home = Path.home()
    base = Path(os.environ.get('LOCALAPPDATA', home / '.local')) / 'ObsidianAgent' / 'NewPC'
    if args.public_client_id:
        from obsidian_agent.public_setup import PublicSession
        setup = PublicSession(base.parent / 'Public', home, args.public_client_id)
    else:
        setup = Session(base, home, args.client.absolute())
    with setup as session:
        return launch(session)


if __name__ == '__main__':
    raise SystemExit(main())
