"""Automatic context for a new chat must leave originals and backups intact."""
import asyncio
import json
import os
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from obsidian_agent.daily_chat import policy_path, read_note_context
from obsidian_agent.display_numbers import numbered_sources
from obsidian_agent.drive_backup import configure_default
from obsidian_agent.group_backup import export_group_settings
from obsidian_agent.group_drive import GroupDrive
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_io import atomic, encoded
from tests.helpers import load_server
from tests.record_helpers import RecordCase


class AutoContextBackupTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))
        self.pid = self.reg['project_id']
        chat = McpChat(self.vault, self.pid)
        chat.configure()
        chat.sync('old-chat', 'turn', 'Which color?', service='claude')
        chat.reply('old-chat', 'turn', 'cobalt keyword')
        atomic(policy_path(self.vault), encoded({'sources': {self.pid: {'claude': 'selected'}}}))

    def read_new_chat(self):
        policy = policy_path(self.vault).read_bytes()
        context = read_note_context(self.vault, self.pid, 'new-chat', 'codex', query='keyword')
        self.assertIn('cobalt keyword', context['text'])

        config = self.root / 'test.toml'
        config.write_text('', encoding='utf-8')
        server = load_server(self.vault, config)
        guide = server.get_project_recording_guide(self.pid)
        self.assertIn('claude', guide.get('project_bootstraps', {}))
        bootstrap = guide['project_bootstraps']['claude']
        self.assertEqual(len(bootstrap.splitlines()), 1)
        self.assertIn('selected', bootstrap)
        first = asyncio.run(server.resolve_recording_project(
            service='claude', source_project='selected', new_chat=True, query='keyword'))
        self.assertTrue(first['resolved'])
        self.assertEqual(first['project_id'], self.pid)
        self.assertFalse(first['already_read'])
        self.assertIn('cobalt keyword', first['text'])
        self.assertEqual(policy_path(self.vault).read_bytes(), policy)
        self.assertFalse(list((self.vault / '.obsidian_agent/daily-chat').glob('*/pending/*.json')))

    def test_new_chat_preserves_originals_groups_and_numbers(self):
        configure_default(self.vault, 'folder', 'job')
        source, = numbered_sources(self.vault, self.pid)
        groups = ProjectGroups(self.vault)
        group = groups.create('demo', [dict(project_id=self.pid, mode='selected',
                                            source_conversation_ids=[source['source_conversation_id']])])
        groups.set_default(self.pid, group['group_id'])
        drive = GroupDrive(self.vault, 'job', 'folder', include_numbers=True)
        work = self.root / 'first'
        staged = drive.prepare(work)
        self.assertEqual((staged['group_count'], staged['default_count'], staged['project_number_count'],
                          staged['chat_number_count']), (1, 1, 1, 1))
        expected = Path(staged['path']).read_bytes()
        downloaded = self.root / 'downloaded.json'
        downloaded.write_bytes(expected)
        drive.verify(work, downloaded, file_id='verified-file', parent_id='folder',
                     name=staged['name'], size=staged['size'])

        def project_files():
            return {p: p.read_bytes() for p in self.store.area.rglob('*') if p.is_file()}

        before = project_files()
        self.read_new_chat()
        self.assertEqual(project_files(), before)
        manual = self.root / 'manual.json'
        export_group_settings(self.vault, manual)
        self.assertEqual(manual.read_bytes(), expected)
        again = drive.prepare(self.root / 'second')
        self.assertEqual(again['previous_file_id'], 'verified-file')
        self.assertEqual(Path(again['path']).read_bytes(), expected)

    def test_new_chat_preserves_project_zip_and_restore(self):
        tools = Path(__file__).resolve().parents[1] / 'review'
        if not all((tools / name).is_file() for name in ('prepare_backup_rehearsal.py', 'verify_drive_backup.py')):
            self.skipTest('Local ZIP verification tools are unavailable')
        from review import prepare_backup_rehearsal
        from review.verify_drive_backup import verify

        self.enterContext(patch.object(prepare_backup_rehearsal, '__file__', str(self.root / 'review/prepare.py')))

        def archive(name):
            job = prepare_backup_rehearsal.rehearse(self.vault, self.pid, self.root / name)
            self.assertTrue(job['local_restore_verified'])
            with ZipFile(job['archive']) as data:
                return job, json.loads(data.read('manifest.json'))['files']

        _, before = archive('before')
        self.read_new_chat()
        job, after = archive('after')
        self.assertEqual(after, before)
        restored = verify(job['archive'], job['archive_sha256'], self.root / 'restored')
        self.assertEqual((restored['record_count'], restored['verified_message_links']), (2, 2))
