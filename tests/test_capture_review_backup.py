"""Local source comparisons must leave both backup formats unchanged."""
import hashlib
import json
import os
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from obsidian_agent.capture_note import refresh_capture_note
from obsidian_agent.capture_status import get_capture_status
from obsidian_agent.display_numbers import numbered_sources
from obsidian_agent.drive_backup import configure_default
from obsidian_agent.group_backup import export_group_settings
from obsidian_agent.group_drive import GroupDrive
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.project_groups import ProjectGroups
from tests.record_helpers import RecordCase


class CaptureReviewBackupTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))
        self.pid = self.reg['project_id']
        chat = McpChat(self.vault, self.pid)
        chat.configure()
        chat.sync('session', 'turn', 'question', service='claude')
        chat.reply('session', 'turn', 'answer')
        source, = numbered_sources(self.vault, self.pid)
        self.cid = source['source_conversation_id']

    def review(self):
        from obsidian_agent.capture_review import record_capture_review

        evidence = dict(kind='visible_messages',
                        conversation_url='https://claude.ai/chat/a62ad3d1-72ad-43fd-b4d7-ae8dc324cbb2',
                        messages=[dict(role='user', sha256=hashlib.sha256(b'question').hexdigest()),
                                  dict(role='assistant', sha256=hashlib.sha256(b'answer').hexdigest())])
        record_capture_review(self.vault, self.pid, self.cid, evidence)
        refresh_capture_note(self.vault, self.pid)
        chat, = get_capture_status(self.vault, self.pid)['chats']
        self.assertFalse(chat['unverified_source'])

    def test_review_preserves_project_files_and_verified_group_number_backup(self):
        configure_default(self.vault, 'folder', 'job')
        groups = ProjectGroups(self.vault)
        group = groups.create('demo', [dict(project_id=self.pid, mode='selected',
                                            source_conversation_ids=[self.cid])])
        groups.set_default(self.pid, group['group_id'])
        drive = GroupDrive(self.vault, 'job', 'folder', include_numbers=True)
        work = self.root / 'first'
        staged = drive.prepare(work)
        self.assertEqual((staged['group_count'], staged['default_count'], staged['project_number_count'],
                          staged['chat_number_count']), (1, 1, 1, 1))
        download = self.root / 'downloaded.json'
        expected = Path(staged['path']).read_bytes()
        download.write_bytes(expected)
        drive.verify(work, download, file_id='verified-file', parent_id='folder',
                     name=staged['name'], size=staged['size'])

        def project_files():
            return {p: p.read_bytes() for p in self.store.area.rglob('*') if p.is_file()}

        before = project_files()
        self.review()
        self.assertEqual(project_files(), before)
        manual = self.root / 'manual.json'
        export_group_settings(self.vault, manual)
        self.assertEqual(manual.read_bytes(), expected)
        again = drive.prepare(self.root / 'second')
        self.assertEqual(again['previous_file_id'], 'verified-file')
        self.assertEqual(Path(again['path']).read_bytes(), expected)

    def test_project_zip_preserves_originals_without_transferring_local_review(self):
        tools = Path(__file__).resolve().parents[1] / 'review'
        if not all((tools / name).is_file() for name in ('prepare_backup_rehearsal.py', 'verify_drive_backup.py')):
            self.skipTest('Local ZIP verification tools are unavailable')
        from review import prepare_backup_rehearsal
        from review.verify_drive_backup import verify

        # Isolate optional setup references, including the machine's local configuration.
        self.enterContext(patch.object(prepare_backup_rehearsal, '__file__', str(self.root / 'review/prepare.py')))

        def archive(name):
            job = prepare_backup_rehearsal.rehearse(self.vault, self.pid, self.root / name)
            self.assertTrue(job['local_restore_verified'])
            with ZipFile(job['archive']) as data:
                return job, json.loads(data.read('manifest.json'))['files']

        _, before = archive('before')
        self.review()
        job, after = archive('after')
        self.assertEqual(after, before)
        restored = verify(job['archive'], job['archive_sha256'], self.root / 'restored')
        self.assertEqual((restored['record_count'], restored['verified_message_links']), (2, 2))
        chat, = get_capture_status(Path(restored['restored_vault']), self.pid)['chats']
        self.assertTrue(chat['unverified_source'])
