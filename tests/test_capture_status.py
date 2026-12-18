"""Read-only capture checks on real receipts, the daily queue and generated notes."""
from obsidian_agent import daily_chat
from obsidian_agent.conversation_access import link_continuation, list_source_conversations
from obsidian_agent.display_numbers import numbered_sources
from obsidian_agent.record_hooks import RecordHookAdapter
from obsidian_agent.record_io import atomic, digest, encoded, read_json
from obsidian_agent.record_views import project_records
from tests.record_helpers import RecordCase


class CaptureTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']

    def daily(self):
        atomic(daily_chat.policy_path(self.vault), encoded({'sources': {self.pid: {'claude': 'selected'}}}))

    def emit(self, event, turn='one', session='chat', **fields):
        payload = dict(cwd=str(self.repo), session_id=session, turn_id=turn, hook_event_name=event, **fields)
        RecordHookAdapter(self.vault).handle(encoded(payload), 'codex')

    def snapshot(self):
        return {p.relative_to(self.vault): digest(p.read_bytes()) for p in self.vault.rglob('*') if p.is_file()}

    def status(self):
        from obsidian_agent.capture_status import get_capture_status
        return get_capture_status(self.vault, self.pid)

    def chat(self):
        chat, = self.status()['chats']
        return chat

    def test_empty_project_does_not_claim_full_capture_or_create_numbers(self):
        before = self.snapshot()
        status = self.status()
        self.assertEqual(status['chats'], [])
        self.assertFalse(status['complete_transcript_verified'])
        self.assertEqual(status['status'], 'empty')
        self.assertEqual(self.snapshot(), before)

    def test_distinguishes_duplicate_queued_new_and_saved_without_flushing(self):
        self.daily()
        for _ in range(2):
            self.emit('UserPromptSubmit', prompt='secret user body')
        self.emit('Stop', last_assistant_message='secret reply')
        before = self.snapshot()
        chat = self.chat()
        self.assertEqual((chat['pending_count'], chat['message_count'], chat['status']), (2, 0, 'pending'))
        self.assertIsNone(chat['last_saved_at'])
        self.assertNotIn('secret', str(chat))
        self.assertEqual(self.status()['duplicate_queue_count'], 1)
        self.assertEqual(self.snapshot(), before)
        daily_chat.flush(self.vault, self.pid)
        numbered_sources(self.vault, self.pid)
        saved = self.chat()
        self.assertEqual(saved['source_conversation_id'], chat['source_conversation_id'])
        self.assertEqual((saved['chat_number'], saved['pending_count'], saved['message_count']), (1, 0, 2))
        self.assertEqual((saved['status'], saved['note_state']), ('saved', 'current'))
        self.assertFalse(saved['complete_transcript_verified'])
        self.assertEqual(saved['last_saved_at'], self.store.list()[-1]['received_at'])
        self.assertNotIn('secret', str(saved))

    def test_note_edit_conflict_leaves_retry_files_not_unsaved_messages(self):
        self.daily()
        self.emit('UserPromptSubmit', prompt='question')
        daily_chat.flush(self.vault, self.pid)
        note, = (self.store.area / '대화').glob('*.md')
        original = note.read_bytes()
        note.write_bytes(original + '개인 메모'.encode())
        self.assertEqual(self.chat()['note_state'], 'current')
        note.write_bytes(b'conflicting edit')
        self.emit('Stop', last_assistant_message='answer')
        self.assertTrue(daily_chat.flush(self.vault, self.pid)['conflicts'])
        before = self.snapshot()
        chat = self.chat()
        self.assertEqual((chat['pending_count'], chat['retry_count'], chat['message_count']), (0, 1, 2))
        self.assertEqual((chat['note_state'], chat['status']), ('conflict', 'attention'))
        self.assertTrue(chat['actions'])
        self.assertEqual(self.snapshot(), before)
        note.write_bytes(original)
        daily_chat.flush(self.vault, self.pid)
        self.assertEqual(self.chat()['status'], 'saved')
        self.assertEqual(len(self.store.list()), 2)
        note.unlink()
        self.assertEqual(self.chat()['note_state'], 'missing')

    def test_pending_chat_id_survives_partial_url_metadata(self):
        self.daily()
        self.emit('UserPromptSubmit', prompt='q', conversation_url='https://example.com/chat')
        self.emit('Stop', last_assistant_message='a')
        chat = self.chat()
        self.assertEqual(chat['pending_count'], 2)
        daily_chat.flush(self.vault, self.pid)
        self.assertEqual(self.chat()['source_conversation_id'], chat['source_conversation_id'])

    def test_metadata_does_not_advance_last_saved_and_new_receipt_needs_render(self):
        first = self.store.append(b'first', self.source())
        project_records(self.vault, self.pid)
        src = dict(self.source('rename'), kind='conversation_metadata', event_name='ObservedTitle',
                   conversation_title='updated', messages=[])
        self.store.append(b'metadata', src)
        chat = self.chat()
        self.assertEqual(chat['title'], 'updated')
        self.assertEqual(chat['last_saved_at'], first['received_at'])
        self.assertEqual(chat['note_state'], 'pending')
        self.assertEqual(chat['message_count'], 1)

    def test_hook_missing_field_is_visible_even_without_any_recorded_body(self):
        self.daily()
        self.emit('Stop')
        self.assertEqual(self.chat()['missing_bodies'], 1)
        daily_chat.flush(self.vault, self.pid)
        self.assertEqual((self.chat()['status'], self.chat()['missing_bodies']), ('attention', 1))
        self.emit('Stop', last_assistant_message='recovered')
        daily_chat.flush(self.vault, self.pid)
        self.assertEqual(self.chat()['missing_bodies'], 0)

    def test_missing_body_reports_receipt_reference_and_role_without_content(self):
        self.emit('UserPromptSubmit', prompt='private')
        self.emit('Stop')
        row = self.store.list()[-1]
        chat = self.chat()
        issue, = chat['missing_details']
        self.assertEqual((issue['record_id'], issue['role'], issue['reason']),
                         (row['record_id'], 'assistant', 'missing_last_assistant_message'))
        self.assertEqual(issue['received_at'], row['received_at'])
        self.assertNotIn('private', str(chat))

    def test_queued_non_conversation_is_counted_without_showing_private_title(self):
        from obsidian_agent.message_origin import SUGGESTION_PREFIX
        self.daily()
        self.emit('UserPromptSubmit', prompt=SUGGESTION_PREFIX + 'private', conversation_title='private')
        status = self.status()
        self.assertEqual(status['chats'], [])
        self.assertEqual(status['pending_count'], 1)
        self.assertEqual(status['status'], 'pending')
        self.assertNotIn('private', str(status))

    def test_unreadable_projection_reports_an_error_but_preserves_saved_count(self):
        self.store.append(b'raw', self.source())
        atomic(self.store._path('views.json'), b'{broken')
        result = self.status()
        self.assertEqual(result['record_count'], 1)
        self.assertIn('projection_error', result['errors'])
        self.assertEqual(result['status'], 'attention')
        self.assertFalse(result['can_flush'])

    def test_attachment_only_is_not_missing_text_and_empty_body_is(self):
        for i, flag in enumerate(('attachment_only', 'no_visible_text', 'missing_or_unknown')):
            src = self.source(str(i))
            src['messages'][0].update(text='', content_status=flag)
            self.store.append(encoded(src), src)
        chat = self.chat()
        self.assertEqual((chat['missing_bodies'], chat['attachment_only_count']), (1, 1))
        self.assertEqual(chat['status'], 'attention')
        self.assertFalse(chat['attachment_binaries_verified'])

    def test_unverified_excerpt_is_not_a_queue_entry_or_confirmed_loss(self):
        pair = dict(question='hidden question', answer='hidden answer', missing_image=True)
        src = dict(self.source(), client='user-excerpt', service='claude', kind='conversation_metadata',
                   event_name='UserProvidedExcerpt', conversation_title='example', excerpt_date='2026-11-27',
                   pairs=[pair], messages=[])
        self.store.append(encoded(src), src)
        project_records(self.vault, self.pid)
        chat = self.chat()
        self.assertEqual((chat['pending_pair_count'], chat['pending_count'], chat['missing_bodies']), (1, 0, 0))
        self.assertEqual(chat['status'], 'unverified')
        self.assertEqual(chat['missing_image_count'], 1)
        self.assertNotIn('hidden', str(chat))

    def test_linked_sources_keep_independent_queues_and_note_status(self):
        for sid in ('chat', 'other'):
            src = dict(self.source(), session_id=sid, conversation_title=sid)
            self.store.append(encoded(src), src)
        ids = {c['title']: c['source_conversation_id'] for c in list_source_conversations(self.vault, self.pid)}
        link_continuation(self.vault, self.pid, ids['other'], ids['chat'])
        self.daily()
        self.emit('Stop', session='other', last_assistant_message='new')
        chats = {c['title']: c for c in self.status()['chats']}
        self.assertEqual(set(chats), {'chat', 'other'})
        self.assertEqual([chats[k]['pending_count'] for k in ('chat', 'other')], [0, 1])
        self.assertEqual({c['note_state'] for c in chats.values()}, {'current'})

    def test_bad_queue_data_reported_without_skipping_good_items_or_deleting(self):
        self.daily()
        self.emit('Stop', last_assistant_message='actual message')
        bad = daily_chat._state(self.store, 'pending/bad.json')
        bad.write_bytes(b'{"raw": "invalid!"}')
        before = self.snapshot()
        status = self.status()
        self.assertEqual(status['invalid_queue_count'], 1)
        self.assertEqual(status['status'], 'attention')
        self.assertEqual(status['chats'][0]['pending_count'], 1)
        self.assertEqual(before, self.snapshot())

    def test_integrity_failure_does_not_publish_untrusted_receipts(self):
        row = self.store.append(b'raw', self.source())
        (self.vault / row['raw_path']).write_bytes(b'altered')
        before = self.snapshot()
        result = self.status()
        self.assertEqual(result['integrity'], 'error')
        self.assertIn('record_integrity_error', result['errors'])
        self.assertEqual(result['chats'], [])
        self.assertEqual(self.snapshot(), before)

    def test_inconsistent_queued_source_does_not_enable_retry(self):
        self.daily()
        self.emit('UserPromptSubmit', prompt='actual')
        path, = daily_chat._state(self.store, 'pending').glob('*.json')
        data = read_json(path)
        data['source']['messages'][0]['text'] = 'edited'
        atomic(path, encoded(data))
        result = self.status()
        self.assertEqual(result['invalid_queue_count'], 1)
        self.assertFalse(result['can_flush'])
        self.assertEqual(result['chats'], [])

    def test_wrong_project_queue_entry_is_not_counted_as_local_capture(self):
        self.daily()
        self.emit('UserPromptSubmit', prompt='private')
        path, = daily_chat._state(self.store, 'pending').glob('*.json')
        other_root = self.root / 'other'
        other_root.mkdir()
        other = self.registry.register(str(other_root), 'other', ['codex'])
        from obsidian_agent.capture_status import get_capture_status
        wrong_queue = self.vault / '.obsidian_agent/daily-chat' / other['project_id'] / 'pending'
        atomic(wrong_queue / path.name, path.read_bytes())
        report = get_capture_status(self.vault, other['project_id'])
        self.assertFalse(report['can_flush'])
        self.assertEqual(report['invalid_queue_count'], 1)
        self.assertEqual(report['chats'], [])

    def test_deleted_receipt_and_orphan_are_not_a_clean_project(self):
        row = self.store.append(b'raw1', self.source())
        self.store.append(b'raw2', self.source('second'))
        self.store._path('receipts/' + row['record_id'] + '.json').unlink()
        status = self.status()
        self.assertIn('receipt_sequence_gap', status['errors'])
        self.assertIn('orphan_blobs', status['errors'])
        self.assertEqual(status['status'], 'attention')

    def test_stopped_project_remains_read_only_and_cannot_retry(self):
        self.daily()
        self.emit('Stop', last_assistant_message='pending')
        self.registry.set_enabled(self.pid, False, self.reg['revision'])
        before = self.snapshot()
        status = self.status()
        self.assertFalse(status['enabled'])
        self.assertFalse(status['can_flush'])
        self.assertEqual(self.snapshot(), before)
