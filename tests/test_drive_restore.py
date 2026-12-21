"""Exercise the same fresh-vault path as the MCP server, offline and without real credentials."""
from dataclasses import replace
from io import BytesIO
import json
import os
from pathlib import Path
import runpy
import sys
from unittest.mock import patch
import uuid
from zipfile import ZipFile

from obsidian_agent.config import load_settings
from obsidian_agent.daily_chat import policy_path, select_source
from obsidian_agent.display_numbers import numbered_sources, read_numbers
from obsidian_agent.drive_backup import configure_default, list_targets
from obsidian_agent.drive_restore import bootstrap, main, restore_from_drive
from obsidian_agent.group_backup import export_group_settings
from obsidian_agent.portable_backup import rehearse
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import atomic, digest, encoded
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from obsidian_agent.search_scope import list_group_conversations
from tests.record_helpers import RecordCase


class FakeDrive:
    folder_id = 'test-folder'

    def __init__(self):
        self.files, self.payloads, self.downloads = [], {}, []
        self.listings = 0

    def add(self, name, raw, modified='2026-12-15T00:00:00.000Z'):
        key = str(len(self.files))
        self.payloads[key] = raw
        self.files.append(dict(id=key, name=name, parents=[self.folder_id], trashed=False,
                               size=str(len(raw)), sha256Checksum=digest(raw), version='1',
                               modifiedTime=modified))
        return self.files[-1]

    def list_files(self):
        self.listings += 1
        return [dict(item) for item in self.files]

    def download(self, item, destination):
        self.downloads.append(item['name'])
        with destination.open('xb') as out:
            out.write(self.payloads[item['id']])


class RestoreTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.target = self.root / 'restored'
        self.drive = FakeDrive()
        self.pid = self.reg['project_id']
        self.other = self.registry.register(None, 'second', ['claude'])['project_id']
        configure_default(self.vault, self.drive.folder_id, 'job', [self.pid, self.other])
        atomic(policy_path(self.vault), encoded(dict(schema=1, sources={})))
        select_source(self.vault, self.other, 'claude', 'remote-identity')
        for pid in (self.pid, self.other):
            src = self.source()
            if pid == self.other:
                src['client'] = 'claude'
            RecordStore(self.vault, pid).append(b'{"prompt":"hello"}\r\n', src)
            project_records(self.vault, pid)
            numbered_sources(self.vault, pid)
        groups = ProjectGroups(self.vault)
        g = groups.create('test group')
        self.gid = g['group_id']
        g = groups.add_member(self.gid, self.pid, 'all', g['revision'])
        cid = next(iter(read_numbers(self.vault)[1][self.other]))
        groups.add_member(self.gid, self.other, 'selected', g['revision'], [cid])
        groups.set_default(self.pid, self.gid)
        for pid in (self.pid, self.other):
            report = rehearse(self.vault, pid, self.root / pid)
            self.drive.add(f'obsidian-{pid}-2026-12-15-2100.zip', Path(report['archive']).read_bytes())
        export_group_settings(self.vault, str(self.root / 'groups.json'))
        data = (self.root / 'groups.json').read_bytes()
        self.drive.add('obsidian-group-settings-' + digest(data) + '.json', data)
        self.settings = replace(load_settings(self.root), vault_source='config', vault_path=self.target,
                                config={'vault_path': str(self.target),
                                        'drive_restore': {'enabled': True, 'folder_id': self.drive.folder_id}})

    def snapshot(self, vault):
        return {p.relative_to(vault): p.read_bytes() for p in vault.rglob('*') if p.is_file()}

    def test_new_pc_keeps_original_bytes_scopes_settings_and_can_back_up_again(self):
        before = self.snapshot(self.vault)
        self.target.mkdir()
        root = self.root / 'local-code'
        root.mkdir()
        self.drive.add(f'obsidian-{self.pid}-2026-12-14-2100.zip', b'old')
        self.drive.add('personal.zip', b'unrelated')
        result = restore_from_drive(self.target, self.drive, project_roots={self.pid: str(root)})
        self.assertEqual((result['project_count'], result['record_count'], result['verified_message_links']), (2, 2, 2))
        self.assertEqual(len(self.drive.downloads), 3)
        self.assertEqual(self.snapshot(self.vault), before)
        self.assertEqual(self.snapshot(root), {})
        self.assertEqual(read_numbers(self.target), read_numbers(self.vault))
        restored = ProjectGroups(self.target).get(self.gid)
        original = ProjectGroups(self.vault).get(self.gid)
        self.assertNotEqual(restored['revision'], original['revision'])  # invalidate old search cursors
        for key in ('name', 'group_id', 'members'):
            self.assertEqual(restored[key], original[key])
        self.assertEqual(list_group_conversations(self.target, project_id=self.pid)['group_id'], self.gid)
        self.assertEqual(policy_path(self.target).read_bytes(), policy_path(self.vault).read_bytes())
        self.assertEqual(len(list_targets(self.target, 'job')), 2)
        registry = ProjectRegistry(self.target)
        self.assertEqual(registry.get(self.pid)['project_root'], str(root))
        self.assertEqual(registry.get(self.other)['vault_root'], str(self.target))
        self.assertEqual(registry.resolve(root, 'codex')['project_id'], self.pid)
        for pid in (self.pid, self.other):
            old, new = RecordStore(self.vault, pid), RecordStore(self.target, pid)
            self.assertEqual(new.list(), old.list())
            for path in [*old._path('raw').glob('*'), *old._path('receipts').glob('*')]:
                self.assertEqual(path.read_bytes(), (self.target / path.relative_to(self.vault)).read_bytes())
            self.assertTrue(new._path('index.sqlite3').is_file())
            self.assertTrue(rehearse(self.target, pid, self.root / ('again-' + pid))['local_restore_verified'])

    def test_mcp_bootstrap_disabled_existing_and_second_start_never_contact_drive(self):
        with patch('obsidian_agent.drive_restore.get_access_token', return_value='token') as token, \
                patch('obsidian_agent.drive_restore.GoogleDrive', return_value=self.drive):
            bootstrap(replace(self.settings, config={}))
            bootstrap(replace(self.settings, vault_path=self.vault,
                              config=dict(self.settings.config, vault_path=str(self.vault))))
            token.assert_not_called()
            report = bootstrap(self.settings)
            self.assertEqual(report['unbound_project_ids'], [self.pid])
            self.assertIsNone(ProjectRegistry(self.target).get(self.pid)['project_root'])
            before = self.snapshot(self.target)
            bootstrap(self.settings)
            token.assert_called_once()
            self.assertEqual(before, self.snapshot(self.target))

    def test_server_entry_restores_before_mcp_run_and_does_not_print_to_stdio(self):
        from mcp.server.fastmcp import FastMCP
        from obsidian_agent import drive_restore
        server = Path(__file__).resolve().parents[1] / 'server.py'
        config = self.root / 'restore.toml'
        config.write_text(f'vault_path = "{self.target.as_posix()}"\n[drive_restore]\n'
                          'enabled = true\nfolder_id = "test-folder"\n', encoding='utf-8')
        env = dict(OBSIDIAN_AGENT_CONFIG=str(config), OBSIDIAN_VAULT_PATH=str(self.target))
        seen = []

        def check_start():
            seen.append(len(ProjectRegistry(self.target).list()))

        with patch.dict(os.environ, env), patch.object(sys, 'argv', [str(server)]), \
                patch.object(drive_restore, 'get_access_token', return_value='mock') as token, \
                patch.object(drive_restore, 'GoogleDrive', return_value=self.drive), \
                patch.object(FastMCP, 'run', side_effect=check_start), patch('builtins.print') as stdout:
            with self.assertRaises(SystemExit) as exit_status:
                runpy.run_path(str(server), run_name='__main__')
            self.assertEqual(exit_status.exception.code, 0)
            with patch.dict(sys.modules):
                sys.modules.pop('server', None)
                self.assertEqual(drive_restore.launch(), 0)
            stdout.assert_not_called()
            token.assert_called_once()
            self.assertEqual(seen, [2, 2])

    def test_nested_registrations_restore_even_when_child_uuid_sorts_first(self):
        with patch('obsidian_agent.project_registry.uuid.uuid4', return_value=uuid.UUID(int=1)):
            child = self.registry.register(None, 'demo/inner', ['claude'])['project_id']
        store = RecordStore(self.vault, child)
        store.append(b'{"prompt":"hello"}', self.source())
        project_records(self.vault, child)
        report = rehearse(self.vault, child, self.root / child)
        self.drive.add(f'obsidian-{child}-2026-12-15-2100.zip', Path(report['archive']).read_bytes())
        restored = restore_from_drive(self.target, self.drive)
        self.assertEqual(restored['record_count'], 3)
        for pid in (child, self.pid):
            self.assertEqual(RecordStore(self.target, pid).list(), RecordStore(self.vault, pid).list())

    def test_no_overwrite_no_network_on_nonempty(self):
        self.target.mkdir()
        (self.target / 'private.md').write_text('mine')
        with self.assertRaises(ValueError):
            restore_from_drive(self.target, self.drive)
        self.assertEqual(self.drive.listings, 0)
        self.assertEqual((self.target / 'private.md').read_text(), 'mine')

    def test_corruption_or_interruption_never_publishes_and_retry_works(self):
        self.target.mkdir()
        original = self.drive.payloads['1']
        self.drive.payloads['1'] = original[:-1] + b'x'
        with self.assertRaises(ValueError):
            restore_from_drive(self.target, self.drive)
        self.drive.payloads['1'] = original
        with patch.object(self.drive, 'download', side_effect=OSError('offline')), self.assertRaises(OSError):
            restore_from_drive(self.target, self.drive)
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertFalse(list(self.root.glob('.oa-*')))
        restore_from_drive(self.target, self.drive)
        self.assertEqual(len(ProjectRegistry(self.target).list()), 2)

    def test_inconsistent_or_ambiguous_backups_are_not_partially_restored(self):
        first, second, groups = self.drive.files
        for subset in ([first, groups], [first, second], [first, second, groups, dict(first, id='extra')]):
            with self.subTest(count=len(subset)), patch.object(self.drive, 'files', subset):
                with self.assertRaises(ValueError):
                    restore_from_drive(self.target, self.drive)
                self.assertFalse(self.target.exists())

    def test_latest_changes_during_restore_and_concurrent_local_files_block_publication(self):
        before = self.drive.list_files()
        after = [dict(i, version='2') for i in before]
        with patch.object(self.drive, 'list_files', side_effect=[before, after]), self.assertRaises(ValueError):
            restore_from_drive(self.target, self.drive)
        self.assertFalse(self.target.exists())

        def competing_write():
            self.target.mkdir(exist_ok=True)
            (self.target / 'new.md').write_text('mine')
            return before

        with patch.object(self.drive, 'list_files', side_effect=competing_write), self.assertRaises(ValueError):
            restore_from_drive(self.target, self.drive)
        self.assertEqual(self.snapshot(self.target), {Path('new.md'): b'mine'})

    def test_bad_mapping_and_implicit_or_relative_vault_are_rejected(self):
        for mapped in ({self.pid: 'relative'}, {'unknown': str(self.repo)}, {self.pid: str(self.root)}):
            with self.assertRaises(ValueError):
                restore_from_drive(self.target, self.drive, project_roots=mapped)
        with patch('obsidian_agent.drive_restore.get_access_token') as token:
            with self.assertRaises(ValueError):
                bootstrap(replace(self.settings, vault_source='default'))
            with self.assertRaises(ValueError):
                bootstrap(replace(self.settings, config=dict(self.settings.config, vault_path='local')))
            token.assert_not_called()
        self.assertFalse(self.target.exists())

    def test_authorize_and_restore_once_then_bind_the_local_checkout_offline(self):
        from obsidian_agent import drive_restore
        with patch.object(drive_restore, 'load_settings', return_value=self.settings), \
                patch.object(drive_restore, 'authorize_drive') as authorize, \
                patch.object(drive_restore, 'get_access_token', return_value='mock') as token, \
                patch.object(drive_restore, 'GoogleDrive', return_value=self.drive), patch('builtins.print'):
            main(['--authorize'])
            authorize.assert_called_once()
            self.assertIsNone(ProjectRegistry(self.target).resolve(self.repo, 'codex'))
            before = self.snapshot(self.target)
            options = self.settings.config['drive_restore']
            options['project_roots'] = {self.pid: str(self.repo)}
            main(['--bind-roots'])
            main(['--bind-roots'])
            self.assertEqual(ProjectRegistry(self.target).resolve(self.repo, 'codex')['project_id'], self.pid)
            other = self.root / 'unrelated'
            other.mkdir()
            options['project_roots'] = {self.pid: str(other)}
            with patch('sys.stderr'), self.assertRaises(SystemExit):
                main(['--bind-roots'])
            token.assert_called_once()
            after = self.snapshot(self.target)
            for name, content in before.items():
                if name.name != 'projects.json':
                    self.assertEqual(after[name], content)

    def test_group_only_update_after_zip_is_used_but_earlier_unrelated_exports_are_ignored(self):
        raw = b'irrelevant historical settings'
        self.drive.add('obsidian-group-settings-' + digest(raw) + '.json', raw, '2026-12-11T15:00:00Z')
        groups = ProjectGroups(self.vault)
        groups.set_default(self.pid, None)
        path = self.root / 'new.json'
        export_group_settings(self.vault, str(path))
        raw = path.read_bytes()
        self.drive.add('obsidian-group-settings-' + digest(raw) + '.json', raw, '2026-12-16T15:00:00Z')
        report = restore_from_drive(self.target, self.drive)
        self.assertEqual(report['default_count'], 0)
        self.assertFalse(ProjectGroups(self.target).list(self.pid)[0]['is_default'])

    def test_legacy_archive_and_v2_export_keep_unused_reservations(self):
        from obsidian_agent.display_numbers import number_registry
        for item in self.drive.files[:2]:
            stream = BytesIO()
            with ZipFile(BytesIO(self.drive.payloads[item['id']])) as src, ZipFile(stream, 'w') as dst:
                manifest = json.loads(src.read('manifest.json'))
                manifest.pop('group_settings_sha256')
                manifest.pop('group_settings_invalid')
                for key in list(manifest['files']):
                    if key.endswith(('daily-chat.json', 'drive-backup.json')):
                        del manifest['files'][key]
                    else:
                        dst.writestr(key, src.read(key))
                dst.writestr('manifest.json', encoded(manifest))
            raw = stream.getvalue()
            self.drive.payloads[item['id']] = raw
            item.update(size=len(raw), sha256Checksum=digest(raw))
        reserved = self.registry.register(None, 'not-backed', ['claude'])['project_id']
        projects, chats = read_numbers(self.vault)
        projects[reserved], chats[reserved] = 3, {}
        atomic(self.vault / '.obsidian_agent/display-numbers.json', encoded(number_registry(projects, chats)))
        path = self.root / 'reserved.json'
        export_group_settings(self.vault, str(path))
        raw = path.read_bytes()
        self.drive.add('obsidian-group-settings-' + digest(raw) + '.json', raw, '2026-12-16T15:00:00Z')
        report = restore_from_drive(self.target, self.drive)
        self.assertEqual(report['project_number_count'], 3)
        self.assertFalse(report['daily_policy_restored'])
        self.assertFalse(report['drive_policy_restored'])
        self.assertEqual(read_numbers(self.target), (projects, chats))
        self.assertEqual(len(ProjectRegistry(self.target).list()), 2)
        self.assertEqual(list_targets(self.target, 'job'), [])
