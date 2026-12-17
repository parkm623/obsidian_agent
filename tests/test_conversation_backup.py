"""Exercise read-only lookups and recovery with a synthetic vault."""
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from obsidian_agent import conversation_access as access
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from tests.record_helpers import RecordCase


def file_bytes(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob('*') if p.is_file()}


class ConversationBackupTests(RecordCase):
    def setUp(self):
        super().setUp()
        pid = self.reg['project_id']
        chat = McpChat(self.vault, pid)
        chat.configure()
        self.question = '원문  그대로\r\n[[example]] 🧪'
        chat.sync('first', 'one', self.question, conversation_title='원래 대화', service='claude')
        chat.sync('next', 'one', '이어서', conversation_title='다음 대화', service='chatgpt')
        chat.reply('next', 'one', '답변')
        ids = {c['service']: c['conversation_id'] for c in access.list_conversations(self.vault, pid)}
        access.link_continuation(self.vault, pid, ids['ChatGPT'], ids['Claude'])
        self.ids = ids
        self.original, = access.list_conversations(self.vault, pid)
        with (self.vault / self.original['note_path']).open('a', encoding='utf-8') as note:
            note.write('보존할 개인 메모\n')
        self.before = file_bytes(self.vault)

    def check_views(self, vault):
        pid = self.reg['project_id']
        self.assertEqual(access.list_conversations(vault, pid), [self.original])
        compact, = access.list_conversations(vault, pid, view='compact')
        self.assertEqual(compact['conversation_id'], self.ids['Claude'])
        sources = access.list_source_conversations(vault, pid)
        self.assertCountEqual(
            [(c['service'], c['source_conversation_id'], c['title']) for c in sources],
            [('Claude', self.ids['Claude'], '원래 대화'), ('ChatGPT', self.ids['ChatGPT'], '다음 대화')])
        full = access.read_conversation(vault, pid, self.ids['ChatGPT'])
        page = access.read_conversation(vault, pid, self.ids['ChatGPT'], view='compact')
        self.assertEqual(page, dict(full, conversation=compact))
        self.assertEqual([m['text'] for m in page['messages']], [self.question, '이어서', '답변'])
        return page

    def test_read_views_leave_originals_and_manual_notes_byte_identical(self):
        self.check_views(self.vault)
        self.assertEqual(file_bytes(self.vault), self.before)

    def test_restore_can_rebuild_lookup_data_from_the_originals(self):
        # No local backup utilities, derived views, notes or SQLite files required.
        restored = self.root / 'clean-restore'
        (restored / '.obsidian_agent').mkdir(parents=True)
        shutil.copyfile(self.registry.path, restored / '.obsidian_agent/projects.json')
        store = RecordStore(restored, self.reg['project_id'])
        for name in ('raw', 'receipts'):
            shutil.copytree(self.store.root / name, store.root / name)
        self.assertEqual(store.verify(), {'record_count': 4, 'orphan_blobs': []})
        self.assertEqual(self.check_views(restored), self.check_views(self.vault))
        self.assertEqual(store.rebuild_index()['indexed'], 4)
        self.assertFalse(project_records(restored, store.project_id)['conflicts'])
        self.assertEqual(self.check_views(restored), self.check_views(self.vault))
        for name in ('raw', 'receipts'):
            self.assertEqual(file_bytes(store.root / name), file_bytes(self.store.root / name))

    def test_zip_restore_preserves_source_links_and_rebuilds_index(self):
        tools = Path(__file__).resolve().parents[1] / 'review'
        if not all((tools / name).is_file() for name in ('prepare_backup_rehearsal.py', 'verify_drive_backup.py')):
            self.skipTest('Local ZIP verification tools are unavailable')
        from review.prepare_backup_rehearsal import rehearse
        from review.verify_drive_backup import verify

        pid = self.reg['project_id']
        expected = self.check_views(self.vault)
        backup = rehearse(self.vault, pid, self.root / 'zip')
        self.assertTrue(backup['local_restore_verified'])
        result = verify(backup['archive'], backup['archive_sha256'], self.root / 'restore')
        self.assertEqual(result['verified_message_links'], 3)
        self.assertEqual(result['record_count'], 4)  # Three messages and the continuation link.
        restored = Path(result['restored_vault'])
        store = RecordStore(restored, pid)
        with closing(sqlite3.connect((store.root / 'index.sqlite3').as_uri() + '?mode=ro', uri=True)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM records').fetchone()[0], 4)
        self.assertEqual(self.check_views(restored), expected)
        for path, data in self.before.items():
            if path.is_relative_to('projects'):
                self.assertEqual((restored / path).read_bytes(), data, path)
        self.assertEqual(file_bytes(self.vault), self.before)
