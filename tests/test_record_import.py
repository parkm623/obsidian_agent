import json
from tests.record_helpers import RecordCase
from tests.test_conversation_archive import chat
from obsidian_agent.record_import import import_export


class ImportTests(RecordCase):
    def test_invalid_later_metadata_leaves_no_receipts(self):
        path = self.root / 'export.json'
        path.write_text(json.dumps([{'uuid': 'valid', 'chat_messages': []}, {'uuid': 'x' * 513, 'chat_messages': []}]))
        with self.assertRaises(ValueError):
            import_export(self.vault, self.reg['project_id'], str(path), 'claude')
        self.assertEqual(self.store.list(), [])

    def test_unknown_role_remains_literal_metadata(self):
        from unittest.mock import patch
        fake = [{'id': 'c', 'pointer': '/0', 'revision': 'r', 'warnings': [], 'messages': [
            {'id': 'm', 'role': 'bad\n[[Injected]]', 'text': 'text', 'pointer': '/0/m'}]}]
        path = self.root / 'export.json'
        path.write_bytes(b'[]')
        with patch('obsidian_agent.record_import.parse_export', return_value=fake):
            result = import_export(self.vault, self.reg['project_id'], str(path), 'claude')
        row, _ = self.store.read(result['record_ids'][0])
        self.assertEqual(row['source']['messages'][0]['role'], 'unknown')

    def test_import_branch_and_idempotence(self):
        path = self.root / 'export.json'
        raw = json.dumps(chat()).encode()
        path.write_bytes(raw)
        a = import_export(self.vault, self.reg['project_id'], str(path), 'chatgpt')
        b = import_export(self.vault, self.reg['project_id'], str(path), 'chatgpt')
        self.assertEqual(a['record_ids'], b['record_ids'])
        row, original = self.store.read(a['record_ids'][0])
        self.assertEqual(original, raw)
        self.assertGreaterEqual(len(row['source']['messages']), 2)
        self.assertIn('attachments_not_downloaded', row['source']['coverage'])

    def test_invalid_import_is_atomic(self):
        path = self.root / 'bad.json'
        path.write_text('[{}]', encoding='utf-8')
        with self.assertRaises(ValueError):
            import_export(self.vault, self.reg['project_id'], str(path), 'claude')
        self.assertEqual(self.store.list(), [])
