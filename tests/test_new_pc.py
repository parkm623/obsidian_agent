"""One settings approval after a dedicated Google grant on a fresh PC."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib
import unittest
from unittest.mock import Mock, patch

from obsidian_agent import new_pc, sync_drive
from obsidian_agent.display_numbers import numbered_sources
from obsidian_agent.record_io import digest, encoded
from obsidian_agent.project_registry import ProjectRegistry
from tests.test_drive_sync import SyncCase


def folder(name='primary', **edits):
    item = dict(id=name, mimeType=sync_drive._FOLDER_TYPE, trashed=False,
                ownedByMe=True, shared=False, appProperties={'obsidianAgentSync': 'v1'})
    return dict(item, **edits)


class DiscoveryTests(unittest.TestCase):
    def test_transient_download_retries_once_but_integrity_failures_stop_immediately(self):
        source = Mock(folder_id='private')
        progress = Mock()
        drive = new_pc._ProgressDrive(source, progress)
        temporary = sync_drive.DriveConnectionError('Drive sync request failed or was interrupted')
        source.download.side_effect = [temporary, None]
        with TemporaryDirectory() as d:
            target = Path(d) / 'part'
            drive.download({}, target)
            progress.assert_called_once_with(1)
            source.download.reset_mock()
            source.download.side_effect = ValueError('Sync download size or checksum mismatch')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                drive.download({}, target)
            self.assertEqual(source.download.call_count, 1)
            source.download.reset_mock()
            source.download.side_effect = temporary
            with self.assertRaises(ValueError):
                drive.download({}, target)
            self.assertEqual(source.download.call_count, 2)
            self.assertEqual(progress.call_count, 1)

    def test_login_only_offers_private_application_folders_across_pages(self):
        pages = [dict(files=[folder(), folder('other', shared=True), folder('backup', appProperties={})],
                      nextPageToken='next'), dict(files=[folder('second'), folder('bad', ownedByMe=False)])]
        with patch.object(sync_drive, '_access_token', return_value='grant'), \
                patch.object(sync_drive, '_request', side_effect=pages) as call:
            self.assertEqual(new_pc.folders(Path('personal.json')), ['primary', 'second'])
            self.assertIn('pageToken=next', call.call_args.args[0])
            self.assertNotIn('grant', call.call_args.args[0])
            self.assertIn('obsidianAgentSync', call.call_args.args[0])
            self.assertEqual(call.call_args.args[1]['Authorization'], 'Bearer grant')

    def test_missing_multiple_or_incomplete_pages_never_create_a_folder(self):
        for data in ([dict(files=[])], [dict(files=[folder()], incompleteSearch=True)],
                     [dict(files=[], nextPageToken='same')]*2, [dict(files=[folder(),folder()])]):
            with self.subTest(data=data), patch.object(sync_drive,'_access_token',return_value='grant'), \
                    patch.object(sync_drive,'_request',side_effect=data):
                with self.assertRaises(ValueError):
                    new_pc.folders(Path('personal.json'))

    def test_cancel_discards_new_token_without_touching_an_existing_login(self):
        with TemporaryDirectory() as d:
            home = Path(d).resolve()
            old = home / 'old'
            old.write_bytes(b'old')
            client = home / 'client.json'
            client.write_bytes(b'{}')
            def login():
                self.assertEqual(os.environ['OBSIDIAN_AGENT_SYNC_CLIENT_FILE'], str(client))
                self.assertNotIn('OBSIDIAN_AGENT_SYNC_ACCESS_TOKEN',os.environ)
                Path(os.environ['OBSIDIAN_AGENT_SYNC_TOKEN_FILE']).write_bytes(b'new')
            with patch.dict(os.environ, OBSIDIAN_AGENT_SYNC_TOKEN_FILE=str(old),
                            OBSIDIAN_AGENT_SYNC_ACCESS_TOKEN='dont-use'), \
                    patch.object(sync_drive, 'authorize_sync', side_effect=login):
                with new_pc.Session(home/'setup', home, client) as session:
                    token = session.token
                    session.login()
                    self.assertEqual(token.read_bytes(), b'new')
                self.assertFalse(token.exists())
                self.assertEqual(old.read_bytes(), b'old')
                self.assertEqual(os.environ['OBSIDIAN_AGENT_SYNC_ACCESS_TOKEN'],'dont-use')


class FirstRun(SyncCase):
    def setUp(self):
        super().setUp()
        self.session = self.enterContext(new_pc.Session(self.root/'private', self.root, self.root/'client.json'))
        self.session.token.write_bytes(b'fake')
        self.session.targets = {'codex':self.root/'.codex/config.toml'}
        self.session.drive = self.cloud
        self.ui = lambda: new_pc.Selection(self.b, {self.pid:self.code_b}, [self.pid], [], False)
        self.record(self.a,'start','대화 원문')
        numbered_sources(self.a, self.pid)
        path = self.registry.area(self.pid) / '계획.md'
        path.write_bytes(b'plan')
        rows = self.registry.list()
        rows[0]['sync_notes'] = True
        rows[0]['revision'] = digest(encoded({k:v for k,v in rows[0].items() if k!='revision'}))
        self.registry._save(rows)
        self.sync(self.a)
        self.cloud.writes.clear()

    def test_empty_vault_restore_writes_local_profile_and_checkboxes_then_regular_sync(self):
        from obsidian_agent import new_pc_restore,project_note
        self.session.preview = new_pc_restore.inspect_drive(self.cloud)
        self.assertEqual(self.session.preview['note_projects'], [self.pid])
        self.assertFalse(any(self.b.iterdir()))
        result = self.session.install(self.ui())
        self.assertEqual(result['records'], 1)
        self.assertEqual(self.cloud.writes, [])
        self.assertEqual(self.raw(self.a), self.raw(self.b))
        reg = ProjectRegistry(self.b)
        self.assertEqual((reg.area(self.pid)/'계획.md').read_bytes(),b'plan')
        conf = tomllib.loads(self.session.config.read_text(encoding='utf8'))
        self.assertEqual(Path(conf['vault_path']), self.b)
        self.assertEqual(Path(conf['drive_sync']['token_file']), self.session.token)
        self.assertEqual(conf['drive_sync']['folder_id'],self.cloud.folder_id)
        self.assertNotIn('project_ids',conf['drive_sync'])
        self.assertNotIn('drive_restore',conf)
        self.assertTrue((self.b/project_note.NOTE).is_file())
        with patch.dict(os.environ,OBSIDIAN_AGENT_CONFIG=str(self.session.config),OBSIDIAN_VAULT_PATH=str(self.b)):
            self.assertFalse(project_note.preview_project_note_changes(self.b)['changes'])
        self.assertEqual(self.sync(self.b)['note_sync']['status'],'synced')
        self.assertEqual(self.cloud.writes,[])
        self.assertEqual(self.raw(self.a), self.raw(self.b))
        self.session.close()
        self.assertTrue(self.session.token.exists())

    def test_existing_vault_or_unapproved_target_prevent_all_writes(self):
        from obsidian_agent import new_pc_restore
        self.session.preview = new_pc_restore.inspect_drive(self.cloud)
        choices = self.ui()
        choices.clients.append('injected')
        with self.assertRaises(ValueError):
            self.session.install(choices)
        (self.b/'existing.md').write_bytes(b'original')
        with self.assertRaises(ValueError):
            self.session.install(self.ui())
        self.assertEqual(self.cloud.writes,[])
        self.assertEqual((self.b/'existing.md').read_bytes(),b'original')
        self.assertFalse(self.session.config.exists())

    def test_one_login_and_one_confirmation_installs_both_clients_in_synthetic_home(self):
        import tkinter as tk
        import time
        from obsidian_agent.new_pc_ui import Wizard
        try:
            window = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        window.withdraw()
        self.addCleanup(window.destroy)
        self.session.token.unlink()
        self.cloud.list_note_files = self.cloud.list_files
        def login():
            self.session.token.write_bytes(b'test-grant')
        authorize = self.enterContext(patch.object(sync_drive, 'authorize_sync', side_effect=login))
        self.enterContext(patch.object(new_pc, 'folders', return_value=[self.cloud.folder_id]))
        self.enterContext(patch.object(sync_drive, 'connect', return_value=self.cloud))
        self.enterContext(patch('obsidian_agent.new_pc_clients.discover_roots',
                                return_value={self.pid:self.code_b}))
        wizard = Wizard(window,self.session)
        def wait(predicate):
            end = time.monotonic()+20
            while not predicate() and not wizard.code and time.monotonic()<end:
                window.update()
                time.sleep(0.012)
            self.assertTrue(predicate(),wizard.title.cget('text'))
        wait(lambda: hasattr(wizard,'form'))
        self.assertFalse(self.session.config.exists())
        self.assertFalse(any(self.b.iterdir()))
        self.assertFalse(any(p.exists() for p in self.session.targets.values()))
        wizard.form.vault.set(str(self.b))
        wizard.confirm()
        wait(lambda: not wizard.busy)
        authorize.assert_called_once_with()
        self.assertEqual(wizard.title.cget('text'),'새 보관함 복원 완료')
        self.assertEqual(self.cloud.writes,[])
        self.assertEqual(self.raw(self.a),self.raw(self.b))
        self.assertTrue(all(p.is_file() for p in self.session.targets.values()))
        self.assertTrue((self.code_b/'.codex/hooks.json').is_file())
        self.assertTrue((self.code_b/'.claude/settings.local.json').is_file())
