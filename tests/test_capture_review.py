"""Capture reviews apply only to independently compared observations."""
import hashlib

from obsidian_agent.capture_note import refresh_capture_note
from obsidian_agent.capture_status import get_capture_status
from obsidian_agent.daily_chat import policy_path
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.record_hooks import RecordHookAdapter
from obsidian_agent.record_io import encoded
from tests.record_helpers import RecordCase


URL = 'https://claude.ai/chat/cccccccc-cccc-4ccc-8ccc-cccccccccccc'


def message(role, text):
    return dict(role=role, sha256=hashlib.sha256(text.encode()).hexdigest())


class CaptureReviewTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.note = self.vault / '저장 상태/demo.md'

    def relay(self, session='original', url=None):
        self.client = McpChat(self.vault, self.pid)
        self.client.configure()
        self.client.sync(session, '1', 'private\r\nquestion', service='claude', conversation_url=url)
        self.client.reply(session, '1', 'answer')
        return dict(kind='visible_messages', conversation_url=URL,
                    messages=[message('user', 'private\nquestion'), message('assistant', 'answer')])

    def emit(self, turn, event='Stop', **kwargs):
        payload = dict(session_id='session', turn_id=turn, cwd=str(self.repo), hook_event_name=event, **kwargs)
        RecordHookAdapter(self.vault).handle(encoded(payload), 'codex')
        return self.store.list()[-1]['record_id']

    def empty(self):
        self.emit('a', 'UserPromptSubmit', prompt='test')
        return dict(kind='empty_final', record_id=self.emit('a'), session_id='session', turn_id='a',
                    final_text='')

    def chat(self):
        chat, = get_capture_status(self.vault, self.pid)['chats']
        return chat

    def review(self, evidence, cid=None):
        from obsidian_agent.capture_review import record_capture_review
        return record_capture_review(self.vault, self.pid, cid or self.chat()['source_conversation_id'], evidence)

    def test_note_and_status_apply_the_same_review_without_certifying_the_transcript(self):
        proof = self.relay()
        refresh_capture_note(self.vault, self.pid)
        with self.note.open('a', encoding='utf-8') as f:
            f.write('개인 메모 · 대조 완료')
        self.assertEqual(self.chat()['status'], 'unverified')
        self.assertEqual(self.chat().get('reviewed_message_count'), 0)
        self.assertTrue(self.review(proof)['changed'])
        self.assertFalse(self.review(proof)['changed'])
        chat = self.chat()
        self.assertEqual((chat['status'], chat['actions'], chat['unverified_source']), ('saved', [], False))
        self.assertEqual(chat['reviewed_message_count'], 2)
        self.assertFalse(chat['complete_transcript_verified'])
        self.assertFalse(chat['attachment_binaries_verified'])
        refresh_capture_note(self.vault, self.pid)
        text = self.note.read_text(encoding='utf-8')
        self.assertNotIn('원본과 대조하세요', text)
        self.assertIn('원본 대조 2건', text)
        self.assertTrue(text.endswith('개인 메모 · 대조 완료'))
        self.assertNotIn('private', text)
        self.client.sync('original', '2', 'new', service='claude')
        self.assertEqual(self.chat()['status'], 'unverified')
        self.assertEqual(self.chat()['reviewed_message_count'], 0)

    def test_empty_final_requires_the_missing_receipt_session_turn_and_empty_string(self):
        proof = self.empty()
        self.assertEqual(self.chat()['missing_bodies'], 1)
        for change in [dict(record_id='0' * 64), dict(session_id='other'), dict(turn_id='b'),
                       dict(final_text=' '), dict(final_text=None), dict(force=True)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.review({**proof, **change})
        self.assertTrue(self.review(proof)['changed'])
        chat = self.chat()
        self.assertEqual((chat['status'], chat['missing_bodies'], chat['missing_details']), ('saved', 0, []))
        self.assertEqual(chat['reviewed_empty_finals'], 1)
        refresh_capture_note(self.vault, self.pid)
        self.assertIn('빈 답변 확인 1건', self.note.read_text(encoding='utf-8'))
        second = self.emit('b')
        chat = self.chat()
        self.assertEqual((chat['status'], chat['missing_bodies']), ('attention', 1))
        self.assertEqual(chat['missing_details'][0]['record_id'], second)
        self.emit('a', last_assistant_message='real subsequent delivery')
        self.assertEqual(self.chat()['reviewed_empty_finals'], 0)

    def test_mismatch_partial_or_wrong_source_cannot_silence_a_warning(self):
        proof = self.relay(url=URL)
        a, b = proof['messages']
        for messages in ([], [b], [b, a], [a, a], [a, dict(b, role='user')],
                         [a, message('assistant', 'answer ')], [a, dict(b, extra=True)]):
            with self.subTest(messages=messages), self.assertRaises(ValueError):
                self.review(dict(proof, messages=messages))
        for url in ('', 'https://example.com/', URL[:-1] + '3'):
            with self.assertRaises(ValueError):
                self.review(dict(proof, conversation_url=url))
        with self.assertRaises(ValueError):
            self.review(proof, 'a' * 64)
        self.assertTrue(self.chat()['unverified_source'])

    def test_ambiguous_content_cannot_bind_an_unknown_url(self):
        proof = self.relay()
        self.relay('another')
        chats = get_capture_status(self.vault, self.pid)['chats']
        self.assertEqual(len(chats), 2)
        with self.assertRaises(ValueError):
            self.review(proof, chats[0]['source_conversation_id'])

    def test_corrupt_review_and_conflicting_note_do_not_pass_as_saved(self):
        self.review(self.relay())
        file, = (self.vault / '.obsidian_agent/capture-reviews').rglob('*.json')
        self.assertNotIn(b'private', file.read_bytes())
        note, = (self.store.area / '대화').glob('*.md')
        note.write_bytes(b'manual edit')
        self.assertEqual(self.chat()['status'], 'attention')
        file.write_bytes(b'{broken')
        chat = self.chat()
        self.assertTrue(chat['unverified_source'])
        self.assertEqual(chat['reviewed_message_count'], 0)
        self.assertEqual(chat['note_state'], 'conflict')
        self.assertEqual(file.read_bytes(), b'{broken')

    def test_same_receipt_and_ids_in_a_different_project_do_not_inherit_review(self):
        proof = self.relay()
        self.review(proof)
        other = self.registry.register(None, 'other', ['claude'])['project_id']
        from obsidian_agent.record_store import RecordStore
        store = RecordStore(self.vault, other)
        for row in self.store.list():
            store.append(self.store.read(row['record_id'])[1], row['source'])
        chat, = get_capture_status(self.vault, other)['chats']
        self.assertEqual(chat['source_conversation_id'], self.chat()['source_conversation_id'])
        self.assertTrue(chat['unverified_source'])

    def test_empty_review_never_covers_queued_or_missing_user_input(self):
        proof = self.empty()
        self.review(proof)
        policy_path(self.vault).write_bytes(encoded({'sources': {}}))
        self.emit('b', 'UserPromptSubmit')
        chat = self.chat()
        self.assertEqual((chat['pending_count'], chat['missing_bodies'], chat['reviewed_empty_finals']), (1, 1, 1))
        issue, = chat['missing_details']
        self.assertEqual(issue['reason'], 'missing_prompt')
        with self.assertRaises(ValueError):
            self.review(dict(proof, record_id=issue['record_id'], turn_id='b'))
        self.assertEqual(self.chat()['status'], 'attention')

    def test_review_cannot_be_registered_for_a_stopped_project(self):
        proof = self.relay()
        self.registry.set_enabled(self.pid, False, self.reg['revision'])
        with self.assertRaises(ValueError):
            self.review(proof)
        self.assertEqual(self.chat()['status'], 'unverified')
