"""Synthetic adapter contract; these fixtures are NOT captured Claude responses."""
import importlib.util
import json
import unittest

from tests.record_helpers import RecordCase

ORG = '11111111-1111-4111-8111-111111111111'
PROJECT = '22222222-2222-4222-8222-222222222222'
CHAT = '33333333-3333-4333-8333-333333333333'
USER = '44444444-4444-4444-8444-444444444444'
AI = '55555555-5555-4555-8555-555555555555'
URL = f'https://claude.ai/api/organizations/{ORG}/chat_conversations/{CHAT}?tree=True'
TEXT = '한글 🧪\r\n\r\n```python\nvalue = "A  B"\n```\n'


def payload(text=TEXT, project=PROJECT):
    return json.dumps({'uuid': CHAT, 'project_uuid': project, 'chat_messages': [
        {'uuid': USER, 'sender': 'human', 'text': TEXT, 'created_at': '2026-10-14T01:00:00Z'},
        {'uuid': AI, 'sender': 'assistant', 'text': text, 'created_at': '2026-10-14T01:00:01Z'},
    ]}, ensure_ascii=False, indent=1).encode('utf-8')


class DesktopChatTests(RecordCase):
    def bridge(self):
        # Clear failing assertion before the module exists, rather than an import error.
        self.assertIsNotNone(importlib.util.find_spec('obsidian_agent.desktop_chat'),
                             'Desktop response capture adapter is not implemented')
        from obsidian_agent.desktop_chat import DesktopChat
        bridge = DesktopChat(self.vault, self.reg['project_id'])
        bridge.bind(ORG, PROJECT)
        return bridge

    def test_exact_raw_and_message_text_reach_daily_note_and_context(self):
        bridge = self.bridge()
        raw = payload()
        result = bridge.ingest(URL, raw)
        row, saved = self.store.read(result['record_id'])
        self.assertEqual(saved, raw)
        self.assertEqual(row['source']['messages'][0]['text'], TEXT)
        self.assertEqual(row['source']['messages'][1]['text'], TEXT)
        self.assertIn('observed_snapshots_only', row['source']['coverage'])
        self.assertFalse(bridge.status()['live_verified'])
        notes = list(self.store.area.glob('대화/*.md'))
        self.assertEqual(len(notes), 1)
        self.assertIn(TEXT.encode(), notes[0].read_bytes())
        self.assertIn(result['record_id'], bridge.context()['text'])

    def test_existing_status_api_separates_desktop_binding_from_live_verification(self):
        from obsidian_agent.record_api import RecordingService
        self.bridge()
        status = RecordingService(self.vault).status(self.reg['project_id'])
        self.assertIn('desktop_chat', status)
        self.assertEqual(status['desktop_chat']['binding']['claude_project_id'], PROJECT)
        self.assertFalse(status['desktop_chat']['live_verified'])
        self.assertFalse(status['desktop_chat']['automatic_context_restoration'])

    def test_title_only_snapshot_and_selected_export_share_one_note(self):
        from obsidian_agent.record_import import import_selected_claude_export
        from obsidian_agent.record_views import project_records
        from obsidian_agent.record_io import digest
        bridge = self.bridge()
        data = json.loads(payload())
        data['name'] = 'Before'
        bridge.ingest(URL,json.dumps(data).encode())
        data['name'] = 'After'
        bridge.ingest(URL,json.dumps(data).encode())
        path, = (self.store.area/'대화').glob('*.md')
        self.assertEqual(path.name,'After.md')
        export = self.root/'export.json'
        export.write_bytes(json.dumps([data]).encode())
        pid = self.reg['project_id']
        import_selected_claude_export(self.vault,pid,export,[CHAT],digest(export.read_bytes()))
        project_records(self.vault,pid)
        note, = (self.store.area/'대화').glob('*.md')
        self.assertEqual(note.read_bytes().count(TEXT.encode()),2)  # two distinct message IDs

    def test_duplicate_and_revision_preserve_old_raw_without_repeating_unchanged_user(self):
        bridge = self.bridge()
        a = bridge.ingest(URL, payload())
        b = bridge.ingest(URL, payload())
        self.assertFalse(b['views']['conflicts'])
        self.assertEqual(a['record_id'], b['record_id'])
        self.assertEqual(len(self.store.list()), 1)
        c = bridge.ingest(URL, payload('수정된 답변\n'))
        self.assertEqual(len(self.store.list()), 2)
        row, _ = self.store.read(c['record_id'])
        self.assertEqual([m['message_id'] for m in row['source']['messages']], [AI])
        self.assertEqual(row['source']['messages'][0]['supersedes_record_id'], a['record_id'])
        self.assertEqual(self.store.read(a['record_id'])[1], payload())

    def test_unregistered_or_foreign_project_never_written(self):
        bridge = self.bridge()
        bridge.unbind()
        with self.assertRaises(ValueError):
            bridge.ingest(URL, payload())
        bridge.bind(ORG, PROJECT)
        with self.assertRaises(ValueError):
            bridge.ingest(URL, payload(project=ORG))
        self.assertEqual(self.store.list(), [])

    def test_invalid_or_ambiguous_identity_never_written(self):
        bridge = self.bridge()
        cases = [payload().replace(CHAT.encode(), USER.encode(), 1),
                 payload().replace(b'"project_uuid":', b'"unknown_project":', 1),
                 payload().replace(b'"uuid":', b'"uuid":"duplicate", "uuid":', 1)]
        for raw in cases:
            with self.subTest(raw=raw[:70]), self.assertRaises(ValueError):
                bridge.ingest(URL, raw)
        self.assertEqual(self.store.list(), [])

    def test_stopped_project_blocks_capture_and_context(self):
        bridge = self.bridge()
        self.registry.set_enabled(self.reg['project_id'], False, self.reg['revision'])
        with self.assertRaises(ValueError):
            bridge.ingest(URL, payload())
        self.assertEqual(bridge.context()['text'], '')
        self.assertEqual(self.store.list(), [])

    def test_foreign_endpoint_and_organization_rejected(self):
        bridge = self.bridge()
        for url in [URL.replace('claude.ai', 'evil.example'), URL.replace(ORG, USER),
                    URL.replace('https:', 'http:'), URL.split('?')[0] + '/completion',
                    URL.replace('claude.ai', 'user:secret@claude.ai')]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                bridge.ingest(url, payload())
        self.assertEqual(self.store.list(), [])

    def test_nontext_content_is_retained_in_raw_not_claimed_as_attachment_backup(self):
        bridge = self.bridge()
        data = json.loads(payload())
        data['chat_messages'][1].pop('text')
        data['chat_messages'][1]['content'] = [
            {'type': 'text', 'text': 'A  '}, {'type': 'text', 'text': '\nB'},
            {'type': 'image', 'source': {'type': 'file', 'id': 'synthetic-only'}}]
        raw = json.dumps(data).encode()
        result = bridge.ingest(URL, raw)
        row, saved = self.store.read(result['record_id'])
        self.assertEqual(saved, raw)
        self.assertEqual(row['source']['messages'][1]['text'], 'A  \nB')
        self.assertIn('attachments_not_downloaded', row['source']['coverage'])

    def test_view_conflict_does_not_lose_raw_or_report_notes_as_updated(self):
        bridge = self.bridge()
        bridge.ingest(URL, payload())
        note = next(self.store.area.glob('대화/*.md'))
        note.write_text('사용자 편집', encoding='utf-8')
        result = bridge.ingest(URL, payload('new'))
        self.assertTrue(result['views']['conflicts'])
        self.assertEqual(self.store.read(result['record_id'])[1], payload('new'))
        self.assertEqual(note.read_text(encoding='utf-8'), '사용자 편집')

    def test_crlf_capture_rebuild_keeps_manual_suffix_and_unchanged_result(self):
        bridge = self.bridge()
        bridge.ingest(URL, payload())
        note = next(self.store.area.glob('대화/*.md'))
        with note.open('ab') as handle:
            handle.write('\r\n내가 쓴 메모\r\n'.encode())
        before = note.read_bytes()
        result = bridge.ingest(URL, payload())
        self.assertFalse(result['views']['conflicts'])
        self.assertEqual(note.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
