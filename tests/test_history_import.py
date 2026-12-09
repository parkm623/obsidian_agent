from tests.record_helpers import RecordCase
from tests.helpers import load_server
from obsidian_agent.record_context import build_context


class HistoryImportTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.server = load_server(self.vault)

    def save(self, **overrides):
        self.assertTrue(callable(getattr(self.server, 'import_chat_history', None)))
        args = dict(project_id=self.reg['project_id'],
                    conversation_url='https://claude.ai/chat/11111111-1111-4111-8111-111111111111',
                    title='기존 대화', chunk_key='part-1', text='질문과 답변\n공백  보존 🧪',
                    content_kind='conversation_text', completeness='unknown',
                    retrieval_method='claude_chat_search')
        args.update(overrides)
        return self.server.import_chat_history(**args)

    def test_preserves_retrieved_text_and_provenance_in_note_and_context(self):
        result=self.save()
        self.assertTrue(result['saved'])
        self.assertFalse(result['complete_transcript_verified'])
        row, raw=self.store.read(result['record_id'])
        self.assertIn('공백  보존 🧪', raw.decode())
        self.assertEqual(row['source']['messages'][0]['role'], 'source')
        note=next(self.store.area.glob('대화/*.md')).read_text(encoding='utf-8')
        self.assertIn('https://claude.ai/chat/', note)
        self.assertIn('기존 대화', note)
        context=build_context(self.vault,self.reg['project_id'])['text']
        self.assertIn('공백  보존 🧪',context)
        self.assertIn('conversation_url',context)

    def test_retry_deduplicates_and_revision_keeps_old_text(self):
        a=self.save()
        self.assertEqual(a['record_id'],self.save()['record_id'])
        b=self.save(text='추가로 읽힌 텍스트')
        self.assertNotEqual(a['record_id'],b['record_id'])
        self.assertEqual(len(self.store.list()),2)
        self.assertEqual(self.store.read(b['record_id'])[0]['source']['supersedes_record_id'],a['record_id'])
        self.assertIn('공백  보존',self.store.read(a['record_id'])[1].decode())
        c=self.save()
        self.assertNotEqual(a['record_id'],c['record_id'])
        self.assertEqual(c['record_id'],self.save()['record_id'])
        current=self.server.list_imported_chat_history(self.reg['project_id'])
        self.assertEqual(current[0]['record_ids'],[c['record_id']])

    def test_rejects_summary_full_claim_and_nonclaude_url_before_write(self):
        for override in [dict(content_kind='summary'),dict(completeness='complete'),
                         dict(conversation_url='https://example.org/chat/1'),dict(text=''),
                         dict(chunk_key='../bad'),dict(retrieval_method='made-up')]:
            with self.assertRaises(ValueError): self.save(**override)
        self.assertEqual(self.store.list(),[])

    def test_stopped_project_refuses_import(self):
        self.registry.set_enabled(self.reg['project_id'],False,self.reg['revision'])
        with self.assertRaises(ValueError): self.save()
        self.assertEqual(self.store.list(), [])

    def test_internal_blocks_are_rejected_without_persisting_payload(self):
        for text in ['<system-reminder>synthetic fixture</system-reminder>',
                     '&lt;system-reminder&gt;synthetic fixture&lt;/system-reminder&gt;',
                     '<thinking>synthetic fixture</thinking>',
                     '<tool_result>synthetic fixture</tool_result>']:
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError, 'user-visible'):
                    self.save(text=text)
        self.assertEqual(self.store.list(), [])
        self.assertFalse(list(self.store.root.glob('raw/*.json')))

    def test_visible_selection_preserves_body_and_records_only_exclusion_categories(self):
        text = '사용자: <payload>  원문\r\nAI 최종 답변: &lt;value&gt;'
        saved = self.save(text=text, excluded_categories=['system_messages', 'tool_activity'])
        row, raw = self.store.read(saved['record_id'])
        import json
        self.assertEqual(json.loads(raw)['text'], text)
        self.assertEqual(row['source']['selection_scope'], 'user_messages_and_final_replies')
        self.assertEqual(row['source']['excluded_categories'], ['system_messages', 'tool_activity'])
        self.assertIn('internal_reasoning', row['source']['excluded_by_policy'])
        note = next(self.store.area.glob('대화/*.md')).read_text(encoding='utf-8')
        self.assertIn('시스템 메시지', note)
        self.assertIn('사용자 메시지와 최종 답변', note)
        status = self.server.list_imported_chat_history(self.reg['project_id'])[0]
        self.assertEqual(status['excluded_categories'], ['system_messages', 'tool_activity'])

    def test_exclusion_metadata_cannot_smuggle_text(self):
        with self.assertRaises(ValueError):
            self.save(excluded_categories=['arbitrary content'])
        self.assertEqual(self.store.list(), [])

    def test_legacy_internal_capture_is_withheld_from_notes_context_and_api(self):
        import json
        from obsidian_agent.record_views import project_records
        saved = self.save()
        row, raw = self.store.read(saved['record_id'])
        source = dict(row['source'], event_id='legacy-internal')
        source['messages'] = [dict(source['messages'][0], message_id='legacy-internal',
                                  text='<system-reminder>LEGACY_PRIVATE_FIXTURE</system-reminder>')]
        legacy = self.store.append(json.dumps({'text': source['messages'][0]['text']}).encode(), source)
        project_records(self.vault, self.reg['project_id'])
        note = next(self.store.area.glob('대화/*.md')).read_text(encoding='utf-8')
        self.assertNotIn('LEGACY_PRIVATE_FIXTURE', note)
        self.assertNotIn('LEGACY_PRIVATE_FIXTURE', build_context(self.vault, self.reg['project_id'])['text'])
        read = self.server.read_record(self.reg['project_id'], legacy['record_id'])
        self.assertTrue(read['scope_review_required'])
        self.assertNotIn('LEGACY_PRIVATE_FIXTURE', json.dumps(read))
        self.assertNotIn('LEGACY_PRIVATE_FIXTURE', json.dumps(self.server.list_records(self.reg['project_id'])))
        self.assertIn(b'LEGACY_PRIVATE_FIXTURE', self.store.read(legacy['record_id'])[1])
        history = self.server.list_imported_chat_history(self.reg['project_id'])[0]
        self.assertTrue(history['scope_review_required'])
        self.assertEqual(history['eligible_chunks'], 1)

    def test_replaced_chunk_is_preserved_but_not_restored_as_current_context(self):
        old=self.save(text='OLD_CAPTURE_NO_LONGER_CURRENT')
        new=self.save(text='CORRECTED_CAPTURE')
        context=build_context(self.vault,self.reg['project_id'])['text']
        self.assertNotIn('OLD_CAPTURE_NO_LONGER_CURRENT',context)
        self.assertIn('CORRECTED_CAPTURE',context)
        self.assertIn(old['record_id'],context)
        note=next(self.store.area.glob('대화/*.md')).read_text(encoding='utf-8')
        self.assertIn('이전 버전',note)
        self.assertIn('OLD_CAPTURE_NO_LONGER_CURRENT',note)
        self.assertEqual(self.store.read(new['record_id'])[0]['source']['supersedes_record_id'],old['record_id'])

    def test_collection_status_keeps_partial_and_does_not_claim_six_from_chunks(self):
        self.save(completeness='partial',content_kind='search_excerpt')
        self.save(chunk_key='part-2',completeness='partial',content_kind='search_excerpt')
        status=self.server.list_imported_chat_history(self.reg['project_id'])
        self.assertEqual(len(status),1)
        self.assertEqual(status[0]['chunks'],2)
        self.assertEqual(status[0]['completeness'],'partial')
        self.assertFalse(status[0]['complete_transcript_verified'])
