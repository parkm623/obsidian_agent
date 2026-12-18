"""Project identification must be read-only, including backup and pending state."""
import json
import os
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from obsidian_agent.capture_note import refresh_capture_note
from obsidian_agent.capture_status import get_capture_status
from obsidian_agent.daily_chat import enqueue, policy_path, select_source
from obsidian_agent.display_numbers import numbered_sources
from obsidian_agent.drive_backup import configure_default
from obsidian_agent.group_backup import export_group_settings
from obsidian_agent.group_drive import GroupDrive
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_io import atomic, encoded
from tests.record_helpers import RecordCase


class ProjectIdentityBackupTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))
        self.pid = self.reg['project_id']
        chat = McpChat(self.vault, self.pid)
        chat.configure()
        chat.sync('existing', '1', '원문 질문\n  그대로', service='claude')
        chat.reply('existing', '1', '원문 답변 ✓')
        atomic(policy_path(self.vault), encoded({'sources': {}}))
        for service in ('claude', 'chatgpt'):
            select_source(self.vault, self.pid, service, service + '-workspace')
        source = self.source()
        source['messages'][0]['message_id'] = 'prompt'
        raw = encoded(dict(cwd=str(self.repo), session_id='s1', turn_id='t1',
                           hook_event_name='UserPromptSubmit', prompt='hello'))
        enqueue(self.store, source, raw)
        refresh_capture_note(self.vault, self.pid)

    def resolve_all(self):
        from obsidian_agent.project_identity import resolve_project

        for service, evidence in [('codex', dict(cwd=str(self.repo))), ('claude', dict(cwd=str(self.repo))),
                                  ('claude', dict(source_project='claude-workspace')),
                                  ('chatgpt', dict(source_project='chatgpt-workspace'))]:
            with self.subTest(service=service, evidence=evidence):
                self.assertEqual(resolve_project(self.vault, service, **evidence)['project_id'], self.pid)
        self.assertIsNone(resolve_project(self.vault, 'chatgpt', source_project='claude-workspace'))

    def test_resolving_does_not_change_vault_or_verified_group_backup(self):
        def vault_files():
            return {p: p.read_bytes() for p in self.vault.rglob('*') if p.is_file()}

        configure_default(self.vault, 'folder', 'job')
        chat, = numbered_sources(self.vault, self.pid)
        groups = ProjectGroups(self.vault)
        group = groups.create('chosen', [dict(project_id=self.pid, mode='selected',
                                               source_conversation_ids=[chat['source_conversation_id']])])
        groups.set_default(self.pid, group['group_id'])
        drive = GroupDrive(self.vault, 'job', 'folder', include_numbers=True)
        work = self.root / 'staged'
        staged = drive.prepare(work)
        self.assertEqual((staged['group_count'], staged['default_count'], staged['project_number_count'],
                          staged['chat_number_count']), (1, 1, 1, 1))
        download = self.root / 'download.json'
        download.write_bytes(Path(staged['path']).read_bytes())
        drive.verify(work, download, file_id='verified', parent_id='folder',
                     name=staged['name'], size=staged['size'])
        status = get_capture_status(self.vault, self.pid)
        self.assertEqual((status['record_count'], status['pending_count'], status['invalid_queue_count']), (2, 1, 0))
        before = vault_files()
        self.resolve_all()
        self.assertEqual(vault_files(), before)
        self.assertEqual(drive.status()['previous_file_id'], 'verified')
        manual = self.root / 'manual.json'
        export_group_settings(self.vault, manual)
        self.assertEqual(manual.read_bytes(), download.read_bytes())

    def test_project_zip_and_restored_message_links_are_unchanged(self):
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
        self.resolve_all()
        job, after = archive('after')
        self.assertEqual(after, before)
        restored = verify(job['archive'], job['archive_sha256'], self.root / 'restored')
        self.assertEqual((restored['record_count'], restored['verified_message_links']), (2, 2))
