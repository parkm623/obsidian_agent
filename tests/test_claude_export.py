import hashlib
import json
import zipfile
import os
import warnings
from unittest.mock import patch

from tests.record_helpers import RecordCase
from obsidian_agent import record_import
from obsidian_agent.record_views import project_records


class SelectedClaudeExportTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.selected = ('{\r\n "uuid":"chosen", "name":"시험", "chat_messages":['
            '{"uuid":"u","sender":"human","text":"A  B\\n한글 🧪",'
            '"created_at":"2026-10-14T00:00:00Z", "parent_message_uuid":null,'
            '"content":[{"type":"injected_prompt_block","prompt":"SERVICE_ONLY"}]},'
            '{"uuid":"a","sender":"assistant","text":"```py\\nx = 1\\n```",'
            '"parent_message_uuid":"u","created_at":"2026-10-14T00:01:00Z"}]}').encode()
        self.other = b'{"uuid":"other","chat_messages":[{"uuid":"x","sender":"human","text":"UNSELECTED_SECRET"}]}'
        self.path = self.root / 'export.zip'
        self.write_export()

    def write_export(self, selected=None, other=None):
        self.payload = b'\xef\xbb\xbf[\n' + (other or self.other) + b',\n' + (selected or self.selected) + b'\n]'
        with zipfile.ZipFile(self.path, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('conversations.json', self.payload)
            z.writestr('../must-not-extract.txt', 'UNSELECTED_SECRET')
        return hashlib.sha256(self.path.read_bytes()).hexdigest()

    def preview(self):
        return record_import.inspect_claude_export(self.path)

    def take(self, ids=None, sha=None):
        return record_import.import_selected_claude_export(
            self.vault, self.reg['project_id'], self.path,
            ['chosen'] if ids is None else ids,
            sha or hashlib.sha256(self.path.read_bytes()).hexdigest())

    def test_preview_does_not_save_or_claim_project_membership(self):
        self.assertTrue(callable(getattr(record_import, 'inspect_claude_export', None)),
                        'Selected export preview is missing')
        result = self.preview()
        self.assertEqual(result['conversation_count'], 2)
        self.assertEqual(result['source_sha256'], hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual(result['conversations'][1]['conversation_id'], 'chosen')
        self.assertIsNone(result['conversations'][1]['project_id'])
        self.assertNotIn('SERVICE_ONLY', json.dumps(result))
        self.assertEqual(self.store.list(), [])
        self.assertFalse((self.root / 'must-not-extract.txt').exists())

    def test_selected_bytes_provenance_and_daily_note_exclude_other_conversations(self):
        self.assertTrue(callable(getattr(record_import, 'import_selected_claude_export', None)),
                        'Selected import is missing')
        result = self.take()
        self.assertEqual(result['conversation_count'], 1)
        row, raw = self.store.read(result['record_ids'][0])
        self.assertEqual(raw, self.selected)
        origin = row['source']['legacy_ref']
        self.assertEqual(self.payload[origin['byte_start']:origin['byte_end']], raw)
        self.assertEqual(origin['pointer'], '/1')
        self.assertEqual(origin['member_sha256'], hashlib.sha256(self.payload).hexdigest())
        messages = row['source']['messages']
        self.assertEqual(messages[0]['text'], 'A  B\n한글 🧪')
        self.assertEqual(messages[1]['parent_id'], 'u')
        self.assertEqual(messages[0]['pointer'], '/chat_messages/0')
        project_records(self.vault, self.reg['project_id'])
        note = next((self.store.area / '대화').glob('*.md')).read_text(encoding='utf-8')
        self.assertIn('A  B\n한글 🧪', note)
        self.assertNotIn('SERVICE_ONLY', note)
        for path in self.store.root.rglob('*'):
            if path.is_file():
                self.assertNotIn(b'UNSELECTED_SECRET', path.read_bytes())

    def test_repeat_and_unrelated_changes_deduplicate_but_selected_edit_is_preserved(self):
        self.assertTrue(callable(getattr(record_import, 'import_selected_claude_export', None)))
        a = self.take()
        self.assertEqual(a['record_ids'], self.take()['record_ids'])
        self.write_export(other=self.other.replace(b'UNSELECTED_SECRET', b'changed'))
        self.assertEqual(a['record_ids'], self.take()['record_ids'])
        self.write_export(selected=self.selected.replace(b'A  B', b'A   B'))
        b = self.take()
        self.assertNotEqual(a['record_ids'], b['record_ids'])
        self.assertEqual(self.store.read(a['record_ids'][0])[1], self.selected)
        self.assertEqual(len(self.store.list()), 2)

    def test_invalid_selection_or_changed_file_writes_nothing(self):
        self.assertTrue(callable(getattr(record_import, 'import_selected_claude_export', None)))
        for ids in ([], ['missing'], ['chosen', 'missing'], ['chosen', 'chosen']):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                self.take(ids)
        with self.assertRaises(ValueError):
            self.take(sha='0' * 64)
        self.assertEqual(self.store.list(), [])

    def test_invalid_later_selected_conversation_is_validated_before_any_save(self):
        self.assertTrue(callable(getattr(record_import, 'import_selected_claude_export', None)))
        bad = b'{"uuid":"bad","chat_messages":[{"uuid":"x","sender":42,"text":"text"}]}'
        self.write_export(other=bad)
        with self.assertRaises(ValueError):
            self.take(['chosen', 'bad'])
        self.assertEqual(self.store.list(), [])

    def test_json_input_duplicate_ids_and_wrong_zip_member(self):
        self.assertTrue(callable(getattr(record_import, 'inspect_claude_export', None)))
        plain = self.root / 'conversations.json'
        plain.write_bytes(self.payload)
        self.assertEqual(record_import.inspect_claude_export(plain)['conversation_count'], 2)
        with zipfile.ZipFile(self.path, 'w') as z:
            z.writestr('conversations.json', b'[' + self.selected + b',' + self.selected + b']')
        with self.assertRaises(ValueError):
            self.preview()

        with zipfile.ZipFile(self.path, 'w') as z:
            z.writestr('nested/conversations.json', b'[]')
        with self.assertRaises(ValueError):
            self.preview()

    def test_duplicate_zip_member_and_oversized_payload_rejected(self):
        self.assertTrue(callable(getattr(record_import, 'inspect_claude_export', None)))
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            with zipfile.ZipFile(self.path, 'w') as z:
                z.writestr('conversations.json', self.payload)
                z.writestr('conversations.json', self.payload)
        with self.assertRaises(ValueError):
            self.preview()
        with zipfile.ZipFile(self.path, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('conversations.json', b' ' * (32 * 1024 * 1024 + 1))
        with self.assertRaises(ValueError):
            self.preview()
        self.assertEqual(self.store.list(), [])

    def test_mcp_import_requires_selection_and_rebuilds_notes(self):
        from tests.helpers import load_server
        with patch.dict(os.environ):
            server = load_server(self.vault)
            plain = self.root / 'conversations.json'
            plain.write_bytes(self.payload)
            with self.assertRaises(ValueError):
                server.import_project_records(self.reg['project_id'], str(plain), 'claude')
            self.assertTrue(callable(getattr(server, 'preview_claude_export', None)))
            preview = server.preview_claude_export(str(self.path))
            result = server.import_selected_claude_records(self.reg['project_id'], str(self.path),
                ['chosen'], preview['source_sha256'])
            self.assertEqual(result['conversation_count'], 1)
            self.assertTrue(result['views']['written'])
            self.assertEqual(len(self.store.list()), 1)

    def test_stopped_project_cannot_receive_import(self):
        self.assertTrue(callable(getattr(record_import, 'import_selected_claude_export', None)))
        current = self.registry.get(self.reg['project_id'])
        self.registry.set_enabled(self.reg['project_id'], False, current['revision'])
        with self.assertRaises(ValueError):
            self.take()
        self.assertEqual(self.store.list(), [])
