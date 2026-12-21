import json
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_STORED, ZipFile

from obsidian_agent.daily_chat import policy_path, select_source
from obsidian_agent.display_numbers import numbered_sources
from obsidian_agent.drive_backup import configure_default
from obsidian_agent.group_backup import export_group_settings
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.portable_backup import main, rehearse
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_io import atomic, digest, encoded, read_json
from tests.record_helpers import RecordCase


class PortableBackupTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.work = self.root / 'new-work'
        self.state = self.vault / '.obsidian_agent'
        chat = McpChat(self.vault, self.pid)
        chat.configure()
        chat.sync('existing', '1', '질문\r\n  공백 그대로', service='claude')
        chat.reply('existing', '1', '답변 ✓')

    def vault_bytes(self):
        return {p.relative_to(self.vault): p.read_bytes() for p in self.vault.rglob('*') if p.is_file()}

    def test_daily_snapshot_is_project_scoped_and_preserves_raw_notes_and_links(self):
        other = self.registry.register(None, 'other', ['claude'])['project_id']
        atomic(policy_path(self.vault), encoded({'sources': {}, 'secret': 'NEVER_EXPORT'}))
        select_source(self.vault, self.pid, 'claude', 'workspace')
        select_source(self.vault, other, 'claude', 'NEVER_EXPORT')
        policy = configure_default(self.vault, 'folder', 'job', [self.pid])
        atomic(self.state / 'drive-backup.json', encoded(dict(policy, access_token='NEVER_EXPORT')))
        rows = self.registry.list()
        rows[0]['drive_backup']['refresh_token'] = 'NEVER_EXPORT'
        rows[0]['credentials'] = 'NEVER_EXPORT'
        self.registry._save(rows)
        for name in ('project-groups.json', 'display-numbers.json', 'credentials.json', 'daily-chat/queue.json'):
            atomic(self.state / name, b'NEVER_EXPORT')
        for name in ('credentials.json', 'client-setup.json', 'desktop-chat-binding.json', 'index.sqlite3-wal'):
            atomic(self.store.root / name, b'NEVER_EXPORT')
        atomic(self.store.area / '.obsidian_agent/hook-pilot/settings.json', b'NEVER_EXPORT')
        atomic(self.store.area / 'settings.toml', b'NEVER_EXPORT')
        atomic(self.vault / '.obsidian/app.json', b'NEVER_EXPORT')
        atomic(self.registry.area(other) / 'private.md', b'NEVER_EXPORT')
        atomic(self.store.area / '메모.md', '추가 메모\r\n'.encode())
        before = self.vault_bytes()
        report = rehearse(self.vault, self.pid, self.work)
        self.assertEqual(before, self.vault_bytes())
        self.assertEqual(report, read_json(self.work / 'report.json'))
        self.assertTrue(report['local_restore_verified'])
        self.assertFalse(report['cloud_upload_verified'])
        self.assertEqual((report['record_count'], report['verified_message_links']), (2, 2))
        self.assertEqual(digest(Path(report['archive']).read_bytes()), report['archive_sha256'])
        with ZipFile(report['archive']) as z:
            manifest = json.loads(z.read('manifest.json'))
            self.assertEqual(manifest['schema'], 1)
            self.assertTrue(manifest['group_settings_invalid'])
            self.assertIsNone(manifest['group_settings_sha256'])
            self.assertEqual(set(z.namelist()), set(manifest['files']) | {'manifest.json'})
            for key in z.namelist():
                self.assertNotIn(b'NEVER_EXPORT', z.read(key))
                self.assertFalse(key.endswith('.toml'))
            for path, raw in before.items():
                if 'raw' in path.parts or 'receipts' in path.parts or (path.suffix == '.md' and 'demo' in path.parts):
                    self.assertEqual(z.read('vault/' + path.as_posix()), raw)
            state = 'vault/.obsidian_agent/'
            self.assertEqual(json.loads(z.read(state + 'daily-chat.json')),
                             {'schema': 1, 'sources': {self.pid: {'claude': 'workspace'}}})
            self.assertEqual(json.loads(z.read(state + 'drive-backup.json')), policy)
            reg, = json.loads(z.read(state + 'projects.json'))['projects']
            self.assertEqual(reg['project_id'], self.pid)
            self.assertEqual(reg.pop('revision'), digest(encoded(reg)))
            self.assertEqual(reg['drive_backup']['folder_id'], 'folder')

    def test_standard_mode_does_not_create_daily_policy_or_enroll_drive(self):
        select_source(self.vault, self.pid, 'chatgpt', 'bound', require_daily=False)
        with patch('builtins.print') as output:
            main([str(self.vault), self.pid, str(self.work)])
        report = json.loads(output.call_args.args[0])
        restored = Path(report['restored_vault']) / '.obsidian_agent'
        self.assertFalse((restored / 'daily-chat.json').exists())
        self.assertFalse((restored / 'drive-backup.json').exists())
        self.assertEqual(read_json(restored / 'projects.json')['projects'], [self.registry.get(self.pid)])
        with ZipFile(report['archive']) as z:
            manifest = json.loads(z.read('manifest.json'))
            self.assertIsNone(manifest['group_settings_sha256'])
            self.assertFalse(manifest.get('group_settings_invalid'))

    def test_attachments_and_note_history_are_preserved_while_keys_are_excluded(self):
        preserved = ['assets/image.png', 'assets/doc.pdf', 'notes/결정.txt', 'data.json', 'README',
                     '.obsidian_agent/보조 기록/저장 내역.md',
                     '.obsidian_agent/records/manual-fragments/old.md',
                     '.obsidian_agent/records/migration-snapshots/migrated.sqlite3']
        excluded = ['.env.local', 'assets/token.json', 'credentials.json', 'server.key', 'oauth-client-secret.json']
        for name in preserved + excluded:
            atomic(self.store.area / name, b'\x00\xff\r\n')
        report = rehearse(self.vault, self.pid, self.work)
        with ZipFile(report['archive']) as z:
            for name in preserved:
                self.assertEqual(z.read('vault/projects/demo/' + name), b'\x00\xff\r\n')
            for name in excluded:
                self.assertNotIn('vault/projects/demo/' + name, z.namelist())

    def test_parent_backup_does_not_traverse_nested_project_or_list_its_exclusions(self):
        child = self.registry.register(None, 'demo/notes/private-child', ['claude'])
        private = self.registry.area(child['project_id'])
        atomic(private / 'do-not-read.md', b'private chat')
        atomic(private / '.obsidian_agent/records/client-setup.json', b'private setup')
        atomic(private.parent / 'public.md', b'in parent')
        iterdir = Path.iterdir

        def scoped(path):
            self.assertFalse(path.is_relative_to(private))
            return iterdir(path)

        with patch.object(Path, 'iterdir', scoped):
            report = rehearse(self.vault, self.pid, self.work)
        with ZipFile(report['archive']) as z:
            self.assertEqual(z.read('vault/projects/demo/notes/public.md'), b'in parent')
            self.assertNotIn('private-child', str(z.namelist()))
            self.assertNotIn(b'private-child', z.read('manifest.json'))

    def test_safe_legacy_references_are_archived_without_applying_them(self):
        configs = {'graph.json': {'colorGroups': [{'query': 'tag:#example', 'color': {'a': 1}}]},
                   'appearance.json': {'theme': 'moonstone'}, 'app.json': {'alwaysUpdateLinks': True},
                   'core-plugins.json': {'graph': True, 'backlink': False}}
        for name, obj in configs.items():
            atomic(self.vault / '.obsidian' / name, encoded(obj))
        docs = ['docs/mcp-chat.md', 'docs/claude-project-instructions.md']
        for name in docs:
            atomic(self.repo / name, b'Packaged help')
        atomic(self.repo / 'obsidian_agent.toml', b'private local paths')
        with patch('obsidian_agent.portable_backup.__file__', str(self.repo / 'obsidian_agent/portable_backup.py')):
            report = rehearse(self.vault, self.pid, self.work)
        with ZipFile(report['archive']) as z:
            for name, obj in configs.items():
                self.assertEqual(z.read('vault/.obsidian/' + name), encoded(obj))
            for name in docs:
                self.assertEqual(z.read('setup-reference/' + name), b'Packaged help')
            self.assertNotIn('setup-reference/obsidian_agent.toml', z.namelist())
        self.assertFalse((Path(report['restored_vault']) / '.obsidian').exists())

    def test_invalid_or_sensitive_references_are_omitted(self):
        for name, raw in [('graph.json', b'{"colors":[{"accessToken":"private"}]}'),
                          ('appearance.json', b'{"theme":"x","theme":"y"}'),
                          ('app.json', b'{"keys":{"api_key":"private"}}'),
                          ('core-plugins.json', b'[{"plugin":"x"}]'), ('plugins/secret.json', b'{}')]:
            atomic(self.vault / '.obsidian' / name, raw)
        report = rehearse(self.vault, self.pid, self.work)
        with ZipFile(report['archive']) as z:
            self.assertFalse(any(name.startswith('vault/.obsidian/') for name in z.namelist()))

    def test_high_ratio_file_is_restorable_and_unsafe_zip_names_fail_rehearsal(self):
        raw = b'z' * (1024 * 1024 + 1)
        atomic(self.store.area / 'large.txt', raw)
        report = rehearse(self.vault, self.pid, self.work)
        with ZipFile(report['archive']) as z:
            item = z.getinfo('vault/projects/demo/large.txt')
            self.assertEqual(item.compress_type, ZIP_STORED)
            self.assertEqual(z.read(item), raw)
        from obsidian_agent.portable_backup import _round_trip
        with self.assertRaisesRegex(ValueError, 'Unsafe project backup path'):
            _round_trip(self.root / 'invalid.zip', {'vault/projects/demo/NUL.txt': b'bad'},
                        {}, self.root / 'invalid')

    def test_group_backup_fingerprint_matches_export_without_embedding_settings_or_assigning_numbers(self):
        groups = ProjectGroups(self.vault)
        group = groups.create('separate', [dict(project_id=self.pid, mode='all')])
        groups.set_default(self.pid, group['group_id'])
        for label in ('only-groups', 'with-numbers'):
            if label == 'with-numbers':
                numbered_sources(self.vault, self.pid)
            exported = export_group_settings(self.vault, self.root / (label + '.json'))
            before = self.vault_bytes()
            report = rehearse(self.vault, self.pid, self.root / label)
            self.assertEqual(self.vault_bytes(), before)
            with ZipFile(report['archive']) as z:
                manifest = json.loads(z.read('manifest.json'))
                self.assertEqual(manifest['group_settings_sha256'], exported['sha256'])
                self.assertNotIn('vault/.obsidian_agent/project-groups.json', z.namelist())
                self.assertNotIn('vault/.obsidian_agent/display-numbers.json', z.namelist())
                self.assertNotIn(group['group_id'], str(manifest))

    def test_daily_mode_survives_without_a_binding(self):
        atomic(policy_path(self.vault), encoded({'sources': {'other': {'claude': 'private'}}}))
        report = rehearse(self.vault, self.pid, self.work)
        self.assertEqual(read_json(policy_path(report['restored_vault'])), {'schema': 1, 'sources': {}})

    def test_reject_invalid_or_changing_policy_before_creating_archive(self):
        atomic(policy_path(self.vault), encoded({'sources': {self.pid: {'claude': {'token': 'secret'}}}}))
        with self.assertRaises(ValueError):
            rehearse(self.vault, self.pid, self.work)
        self.assertFalse(self.work.exists())
        atomic(policy_path(self.vault), encoded({'sources': {}}))
        policy = configure_default(self.vault, 'folder', 'job')
        with patch('obsidian_agent.portable_backup.load_policy', side_effect=[policy, None]):
            with self.assertRaisesRegex(ValueError, 'changed'):
                rehearse(self.vault, self.pid, self.work)
        self.assertFalse(self.work.exists())

    def test_reject_output_inside_live_vault_or_existing_directory(self):
        for destination in (self.vault / 'new-work', self.repo):
            with self.assertRaises(ValueError):
                rehearse(self.vault, self.pid, destination)
