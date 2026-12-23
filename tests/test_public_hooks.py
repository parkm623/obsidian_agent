"""No real client or Drive access. Register projects in a synthetic post-install profile."""
import json
import os
from unittest.mock import patch

from obsidian_agent.drive_backup import configure_default
from tests.helpers import load_server
from tests.record_helpers import RecordCase


class PublicHooksTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ))
        self.config = self.root / 'local profile.toml'
        self.paths = [self.repo/'.codex/hooks.json', self.repo/'.claude/settings.local.json']

    def start(self, public=True):
        config = '[drive_sync]\nenabled = true\nfolder_id = "sync"\n'
        if public:
            config += 'public_backup_folder_id = "archives"\n'
            configure_default(self.vault, 'archives', 'public-drive-v1', [self.reg['project_id']])
        self.config.write_text(config, encoding='utf8')
        self.server = load_server(self.vault, self.config)
        self.enterContext(patch.object(self.server, 'run_sync'))

    def register(self, enabled=True):
        return self.server.register_recording_project(str(self.repo), 'demo', ['codex','claude'], enabled)

    def test_both_clients_use_the_confirmed_profile_once_per_event(self):
        self.start()
        self.register(False)
        self.assertFalse(any(path.exists() for path in self.paths))
        self.assertNotIn('warning', self.register())
        originals = [path.read_bytes() for path in self.paths]
        self.assertNotIn('warning', self.register())
        for file, before in zip(self.paths, originals):
            self.assertEqual(file.read_bytes(), before)
            events = json.loads(before)['hooks']
            self.assertEqual(set(events), {'SessionStart', 'UserPromptSubmit', 'Stop'})
            for groups in events.values():
                handlers = [h for group in groups for h in group['hooks']]
                self.assertEqual(len(handlers), 1)
                h = handlers[0]
                if 'args' in h:
                    self.assertEqual(h['args'][-2:], ['--agent-config', str(self.server.SETTINGS.config_path)])
                else:
                    self.assertIn('--agent-config', h['command'])
                    self.assertIn(str(self.server.SETTINGS.config_path), h['command'])

    def test_other_profiles_are_preserved_without_a_second_hook(self):
        self.start()
        other = self.paths[0]
        other.parent.mkdir()
        handler = {'type':'command','command':'python pilot_hook.py --agent-config another.toml'}
        before = json.dumps({'hooks':{'Stop':[{'hooks':[handler]}]}}).encode()
        other.write_bytes(before)
        self.assertIn('warning', self.register())
        self.assertEqual(other.read_bytes(), before)
        self.assertFalse(self.paths[1].exists())

    def test_personal_profile_keeps_existing_commands(self):
        self.start(public=False)
        self.assertNotIn('warning', self.register())
        for path in self.paths:
            self.assertNotIn(b'--agent-config', path.read_bytes())

    def test_new_personal_pc_binds_install_profile_to_later_hooks(self):
        self.start(public=False)
        self.server.SETTINGS.config['drive_sync']['token_file'] = str(self.root/'personal-login.dpapi')
        self.assertNotIn('warning', self.register())
        for path in self.paths:
            self.assertIn(b'--agent-config', path.read_bytes())
