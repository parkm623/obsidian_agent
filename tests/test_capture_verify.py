"""A caller-supplied service window must never be treated as a full transcript."""
from obsidian_agent import daily_chat
from obsidian_agent.conversation_access import list_source_conversations
from obsidian_agent.record_hooks import RecordHookAdapter
from obsidian_agent.record_io import atomic, encoded
from tests.record_helpers import RecordCase


class VerifyCaptureTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.native = '11111111-1111-4111-8111-111111111111'
        self.args = self.vault, self.pid, 'claude', 'selected', self.native, 'chat'
        atomic(daily_chat.policy_path(self.vault), encoded({'sources': {self.pid: {'claude': 'selected'}}}))
        self.messages = [dict(message_id=str(i), role='assistant' if i % 2 else 'user',
                              text='민감한 반복문구' if i % 2 == 0 else f'답변 {i}') for i in range(6)]

    def compare(self, messages, chat_id=None, cid=None):
        from obsidian_agent.capture_verify import verify_chat_capture
        if cid is None:
            cid = list_source_conversations(self.vault, self.pid)[0]['source_conversation_id']
        return verify_chat_capture(self.vault, self.pid, cid, chat_id or self.native, messages)

    def test_native_interior_gap_and_unsaved_tail_are_distinct_from_content_conflict(self):
        m = self.messages
        daily_chat.import_dialogue(*self.args, [m[0], m[2], m[3]], True)
        before = {p: p.read_bytes() for p in self.vault.rglob('*') if p.is_file()}
        result = self.compare([*m[:3], dict(m[3], text='different'), *m[4:]])
        self.assertEqual(result['matched_count'], 2)
        self.assertEqual([(i['index'], i['reason']) for i in result['issues']],
                         [(1, 'gap'), (3, 'conflict'), (4, 'not_saved'), (5, 'not_saved')])
        self.assertFalse(result['window_verified'])
        self.assertNotIn('민감한', str(result))
        self.assertNotIn('different', str(result))
        self.assertEqual(before, {p: p.read_bytes() for p in self.vault.rglob('*') if p.is_file()})

    def test_clean_overlap_allows_existing_catch_up_and_idempotent_retry(self):
        daily_chat.import_dialogue(*self.args, self.messages[:3], True)
        tail = self.messages[1:]
        before = self.compare(tail)
        self.assertEqual(before['next_action'], 'catch_up_daily_chat')
        self.assertEqual(before['not_saved_count'], 3)
        page = dict(chat_id=self.native, messages=tail)
        for count in (3, 0):
            result = daily_chat.catch_up_dialogue(*self.args, [page])
            self.assertEqual(result['saved'], count)
            daily_chat.flush(self.vault, self.pid)
        after = self.compare(tail)
        self.assertTrue(after['window_verified'])
        self.assertFalse(after['complete_transcript_verified'])
        self.assertEqual(after['issues'], [])
        self.assertEqual(len(self.store.list()), 2)

    def test_wrong_chat_or_project_and_untrusted_message_input_are_rejected(self):
        daily_chat.import_dialogue(*self.args, self.messages[:3], True)
        with self.assertRaises(ValueError):
            self.compare(self.messages, chat_id='other')
        with self.assertRaises(ValueError):
            self.compare(self.messages, cid='a' * 64)
        for invalid in ([], self.messages[:1] * 2, [dict(self.messages[0], role='system')],
                        [dict(self.messages[0], text='')], [dict(self.messages[0], turn_id='mixed')]):
            with self.assertRaises(ValueError):
                self.compare(invalid)

    def test_wider_source_required_without_overlap_no_loss_inferred(self):
        daily_chat.import_dialogue(*self.args, self.messages[:2], True)
        result = self.compare(self.messages[3:])
        self.assertEqual(result['next_action'], 'need_older')
        self.assertEqual({i['reason'] for i in result['issues']}, {'unverified'})

    def test_source_window_must_be_contiguous_in_the_same_order(self):
        daily_chat.import_dialogue(*self.args, self.messages, True)
        for m in (self.messages[::-1], self.messages[::2]):
            result = self.compare(m)
            self.assertFalse(result['window_verified'])
            self.assertEqual(result['next_action'], 'review')
            self.assertIn('sequence_mismatch', {i['reason'] for i in result['issues']})

    def test_hook_fields_use_turn_and_role_and_include_pending_without_false_loss(self):
        def send(event, turn, **fields):
            obj = dict(cwd=str(self.repo), session_id='chat', turn_id=turn, hook_event_name=event, **fields)
            RecordHookAdapter(self.vault).handle(encoded(obj), 'codex')
        send('UserPromptSubmit', 't1', prompt='repeat')
        send('Stop', 't1', last_assistant_message='answer')
        daily_chat.flush(self.vault, self.pid)
        send('UserPromptSubmit', 't2', prompt='repeat')
        m = [dict(turn_id='t1', role='user', text='repeat'), dict(turn_id='t1', role='assistant', text='answer'),
             dict(turn_id='t2', role='user', text='repeat')]
        result = self.compare(m, 'chat')
        self.assertEqual((result['matched_count'], result['pending_count'], result['not_saved_count']), (2, 1, 0))
        self.assertEqual(result['next_action'], 'flush_daily_chat_notes')
        self.assertFalse(result['window_verified'])
        daily_chat.flush(self.vault, self.pid)
        self.assertTrue(self.compare(m, 'chat')['window_verified'])
        self.assertFalse(self.compare([dict(m[0], text='changed')], 'chat')['window_verified'])

    def test_no_native_identity_from_prepared_relay_or_excerpt(self):
        src = dict(self.source(), client='mcp-chat', kind='model_relay', session_id='old',
                   service='claude', event_name='PreparedReply')
        src['messages'] = [dict(self.messages[1], pointer='/text')]
        self.store.append(encoded(src), src)
        self.assertEqual(self.compare([self.messages[1]], 'old')['issues'][0]['reason'], 'unverified')

    def test_bad_delivery_cannot_result_in_a_verified_window(self):
        daily_chat.import_dialogue(*self.args, self.messages, True)
        atomic(daily_chat._state(self.store, 'pending/broken.json'), b'{}')
        with self.assertRaises(ValueError):
            self.compare(self.messages)

    def test_mixed_identity_types_cannot_be_mistaken_for_missing_messages(self):
        daily_chat.import_dialogue(*self.args, self.messages[:2], True)
        by_turn = dict(turn_id='t1', role='assistant', text=self.messages[1]['text'])
        with self.assertRaises(ValueError):
            self.compare([self.messages[0], by_turn])

    def test_no_catch_up_advice_for_unselected_source(self):
        daily_chat.import_dialogue(*self.args, self.messages[:2], True)
        daily_chat.policy_path(self.vault).unlink()
        self.assertEqual(self.compare(self.messages)['next_action'], 'review')

    def test_unidentified_stored_turn_is_not_an_interior_gap(self):
        for i in range(3):
            src = dict(self.source(str(i)), turn_id=None if i == 1 else str(i))
            self.store.append(encoded(src), src)
        observed = [dict(turn_id=str(i), role='user', text='hello') for i in range(3)]
        report = self.compare(observed, 's1')
        self.assertEqual(report['gap_count'], 0)
        self.assertEqual(report['issues'][0]['reason'], 'unverified')

    def test_excerpt_is_already_retained_but_not_a_verified_original(self):
        pair = dict(question=self.messages[0]['text'], answer=self.messages[1]['text'],
                    question_id='0', answer_id='1')
        daily_chat.catch_up_dialogue(*self.args, [], visible_excerpt=dict(date='2026-12-18', pairs=[pair]))
        report = self.compare(self.messages[:2])
        self.assertEqual(report['not_saved_count'], 0)
        self.assertFalse(report['window_verified'])
        self.assertEqual([i['reason'] for i in report['issues']], ['unverified', 'unverified'])

    def test_orphaned_raw_prevents_recommending_a_duplicate_import(self):
        daily_chat.import_dialogue(*self.args, self.messages[:2], True)
        daily_chat.import_dialogue(*self.args, self.messages)
        last = self.store.list()[-1]
        self.store._path('receipts/' + last['record_id'] + '.json').unlink()
        with self.assertRaises(ValueError):
            self.compare(self.messages)
