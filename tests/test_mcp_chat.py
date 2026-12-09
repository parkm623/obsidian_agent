from unittest.mock import patch

from tests.record_helpers import RecordCase


class McpChatTests(RecordCase):
    def chat(self):
        from obsidian_agent.mcp_chat import McpChat
        return McpChat(self.vault, self.reg['project_id'])

    def test_setup_is_persistent_scoped_and_does_not_install_hooks(self):
        chat = self.chat()
        first = chat.configure()
        self.assertEqual(first, self.chat().configure())
        self.assertIn(self.reg['project_id'], first['instructions'])
        self.assertIn('get_project_recording_guide', first['instructions'])
        self.assertIn('sync_project_chat', first['guide']['instructions'])
        self.assertFalse(first['project_instructions_applied'])
        self.assertFalse((self.repo / '.claude/settings.local.json').exists())

    def test_user_reply_next_chat_context_and_separate_conversation_notes(self):
        chat = self.chat()
        chat.configure()
        a = chat.sync('conversation-a', 'turn-1', '질문\nA  B 🧪')
        b = chat.reply('conversation-a', 'turn-1', '답변\n```python\nx = 1\n```')
        c = chat.sync('conversation-b', 'turn-1', '이전 맥락 불러와줘')
        self.assertIn('질문', c['context']['text'])
        self.assertIn('답변', c['context']['text'])
        self.assertNotEqual(a['record_id'], b['record_id'])
        self.assertEqual(len(list(self.store.area.glob('대화/*.md'))), 2)
        row, raw = self.store.read(b['record_id'])
        self.assertIn('model_relayed_text', row['source']['coverage'])
        self.assertIn('prepared_reply_not_observed_output', row['source']['coverage'])
        self.assertIn('답변', raw.decode())
        self.assertFalse(chat.status()['complete_transcript_verified'])

    def test_retry_is_idempotent_and_changed_text_keeps_old_record(self):
        chat = self.chat(); chat.configure()
        a = chat.sync('chat', '1', 'input')
        self.assertEqual(a['record_id'], chat.sync('chat','1','input')['record_id'])
        b = chat.reply('chat', '1', 'draft')
        self.assertEqual(b['record_id'],chat.reply('chat','1','draft')['record_id'])
        chat.sync('chat','2','next',previous_turn_key='1',previous_assistant_text='actual reply')
        rows = self.store.list()
        final = next(r for r in rows if r['source']['event_name']=='PreviousReply')
        self.assertEqual(final['source']['messages'][0]['supersedes_record_id'],b['record_id'])
        self.assertIn('draft',self.store.read(b['record_id'])[1].decode())
        self.assertEqual(len(rows),4)

    def test_requires_configuration_and_honors_stop_for_reads_and_writes(self):
        chat = self.chat()
        with self.assertRaises(ValueError): chat.sync('chat','1','input')
        chat.configure()
        self.registry.set_enabled(self.reg['project_id'],False,self.reg['revision'])
        with self.assertRaises(ValueError): chat.sync('chat','1','input')
        with self.assertRaises(ValueError): chat.reply('chat','1','reply')
        self.assertEqual(self.store.list(),[])

    def test_invalid_ids_and_partial_previous_reply_rejected_before_any_write(self):
        chat = self.chat(); chat.configure()
        for args in [('../other','1','x'),('chat','', 'x'),('chat','1',123)]:
            with self.assertRaises(ValueError): chat.sync(*args)
        with self.assertRaises(ValueError):
            chat.sync('chat','1','x',previous_turn_key='0')
        with self.assertRaises(ValueError):
            chat.sync('chat','1','x',previous_turn_key='1',previous_assistant_text='x')
        self.assertEqual(self.store.list(),[])

    def test_note_failure_reports_preserved_text_and_retry_rebuilds(self):
        chat=self.chat(); chat.configure()
        with patch('obsidian_agent.mcp_chat.project_records',side_effect=OSError('test')):
            result=chat.sync('chat','1','keep this')
        self.assertTrue(result['saved'])
        self.assertFalse(result['notes_updated'])
        self.assertIn('keep this',self.store.read(result['record_id'])[1].decode())
        retry=chat.sync('chat','1','keep this')
        self.assertEqual(result['record_id'],retry['record_id'])
        self.assertTrue(retry['notes_updated'])

    def test_reply_requires_saved_user_and_confirmation_requires_prior_turn(self):
        chat=self.chat(); chat.configure()
        with self.assertRaises(ValueError):chat.reply('chat','1','orphan')
        with self.assertRaises(ValueError):
            chat.sync('chat','2','next',previous_turn_key='1',previous_assistant_text='orphan')
        self.assertEqual(self.store.list(),[])

    def test_reverting_text_creates_new_revision_and_is_retry_safe(self):
        chat=self.chat(); chat.configure()
        a=chat.sync('chat','1','A')
        b=chat.sync('chat','1','B')
        c=chat.sync('chat','1','A')
        self.assertNotEqual(a['record_id'],c['record_id'])
        self.assertEqual(c['record_id'],chat.sync('chat','1','A')['record_id'])
        self.assertEqual(len(self.store.list()),3)
        row,_=self.store.read(c['record_id'])
        self.assertEqual(row['source']['messages'][0]['supersedes_record_id'],b['record_id'])

    def test_conversation_notes_show_prepared_and_previous_reply_provenance(self):
        chat=self.chat();chat.configure()
        chat.sync('chat','1','input')
        reply=chat.reply('chat','1','draft')
        chat.sync('chat','2','next',previous_turn_key='1',previous_assistant_text='visible')
        note=next(self.store.area.glob('대화/*.md')).read_text(encoding='utf-8')
        self.assertIn('출력 예정으로 저장된 답변',note)
        self.assertIn('후속 대화에서 전달된 답변',note)
        self.assertIn('이전 버전',note)
        observed = next(r for r in self.store.list() if r['source']['event_name']=='PreviousReply')
        self.assertEqual(observed['source']['messages'][0]['supersedes_record_id'], reply['record_id'])
