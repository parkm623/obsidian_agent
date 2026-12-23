"""External OAuth first run. Never import a personal vault, token or backup schedule."""
import json
from pathlib import Path
import tempfile

from obsidian_agent import drive_restore, public_drive, sync_drive
from obsidian_agent.daily_chat import policy_path
from obsidian_agent.drive_backup import configure_default
from obsidian_agent.new_pc import Session, _ProgressDrive, _environment, _toml
from obsidian_agent.new_pc_clients import client_targets, discover_roots
from obsidian_agent.new_pc_restore import inspect_drive
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_api import RecordingService
from obsidian_agent.record_io import atomic, digest, encoded
from obsidian_agent.record_views import project_records
from obsidian_agent.restore_archive import _parts
from obsidian_agent.shared_work import _project_name


AUTOMATION = 'public-drive-v1'
_NEW = '새 계정'


def _first_project(stage, vault, folder, choices, backup_id):
    configure_default(stage, backup_id, AUTOMATION)
    atomic(policy_path(stage), encoded(dict(schema=1, sources={})))
    if not folder:
        return
    row = RecordingService(stage).register(str(folder), folder.name, choices.clients)
    row['vault_root'] = str(vault)
    if 'first' in choices.note_projects:
        row['sync_notes'] = True
    del row['revision']
    row['revision'] = digest(encoded(row))
    ProjectRegistry(stage)._save([row])
    project_records(stage, row['project_id'])


class PublicSession(Session):
    public = True

    def __init__(self, base, home, client_id):
        self.client_id = sync_drive.public_client_id(client_id)
        super().__init__(base, home, None)
        self.token = self.profile / 'drive-token.dpapi'

    def login(self):
        sync_drive.authorize_public(self.client_id, self.token)

    def discover(self):
        self.targets = client_targets(self.home)
        pairs = public_drive.list_pairs(self.token)
        self.pairs = {p['pair']: p for p in pairs} if pairs else {_NEW: None}
        self.options = list(self.pairs)
        return self.options

    def _connect(self, pair):
        return sync_drive.connect(pair['sync'], token_file=str(self.token), public_backup_id=pair['backup'])

    def inspect(self, folder, progress):
        if folder not in self.pairs:
            raise ValueError('Unknown folder selection')
        self.drive = self.preview = None
        self.selected = self.pairs[folder]
        pair = self.selected
        if pair and pair['sync'] and pair['backup']:
            self.drive = _ProgressDrive(self._connect(pair), progress)
            if self.drive.list_files():
                preview = inspect_drive(self.drive)
                policy = preview.drive_policy or {}
                if (preview['scope'] != 'enrolled' or policy.get('folder_id') != pair['backup']
                        or policy.get('automation_id') != AUTOMATION):
                    raise ValueError('Unexpected public backup policy')
                self.preview = preview
                return preview, discover_roots(preview['projects'], self.home)
        # No Google folder, registration or file is created until the user accepts.
        self.preview = dict(first_run=True, scope='enrolled', numbers=0, groups=0,
                            project_numbers={}, note_projects=[], projects={
                                'first':dict(project_name='첫 프로젝트', enabled=True, clients=['codex','claude'])})
        return self.preview, {}

    def validate(self, choices):
        vault, roots = super().validate(choices)
        if self.preview.get('first_run'):
            folder = roots.get('first')
            if folder:
                if (not choices.clients or folder.name.startswith('.') or _project_name(folder.name) != folder.name
                        or len(_parts(folder.name)) != 1):
                    raise ValueError('Invalid project name or missing client')
            elif choices.note_projects:
                raise ValueError('Select the first project before enabling file sync')
        return vault, roots

    def _configuration(self):
        self.pair = public_drive.ensure_pair(self.token, self.selected)
        if self.preview.get('first_run'):
            if self.selected is not None:
                backup = public_drive.backup_store(self.pair['sync'], self.pair['backup'], self.token)
                if backup.list_files():
                    raise ValueError('Existing archives require recovery before creating a new vault')
            self.drive = _ProgressDrive(self._connect(self.pair), lambda n: None)
            if self.drive.list_files() or self.drive.list_note_files():
                raise ValueError('Drive changed during setup. Review again')
        backup_id = json.dumps(self.pair['backup'])
        return (_toml(self.vault_target, self.pair['sync'], 'enrolled', self.token)
                + f'public_backup_folder_id = {backup_id}\n'.encode())

    def _restore(self, vault, roots, choices):
        if not self.preview.get('first_run'):
            return super()._restore(vault, roots, choices)
        with tempfile.TemporaryDirectory(prefix='.oa-', dir=vault.parent) as tmp:
            stage = Path(tmp) / 'vault'
            stage.mkdir()
            _first_project(stage, vault, roots.get('first'), choices, self.pair['backup'])
            drive_restore._publish(stage, vault)
        return dict(status='created', projects=len(roots), groups=0, numbers=len(roots),
                    records=0, links=0, notes=0)

    def install(self, choices):
        from obsidian_agent.config import load_settings
        from obsidian_agent.drive_sync import run_sync
        result = super().install(choices)
        if result['status'] == 'created' and result['projects']:
            with _environment(OBSIDIAN_AGENT_CONFIG=self.config, OBSIDIAN_VAULT_PATH=self.vault_target):
                result['initial_sync'] = run_sync(load_settings(self.app),'setup')['status']
        return result
