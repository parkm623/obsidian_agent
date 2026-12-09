import json
from unittest.mock import patch
from tests.record_helpers import RecordCase
from obsidian_agent.record_views import project_records, locate_message, message_key
from obsidian_agent.record_io import digest, encoded
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.history_import import import_history
from obsidian_agent.notes import extract_links


class ConversationVaultTests(RecordCase):
    def test_explicit_chatgpt_continuation_uses_original_note_and_keeps_authors(self):
        from obsidian_agent.conversation_access import list_conversations, read_conversation, link_continuation
        pid = self.reg['project_id']
        chat = McpChat(self.vault,pid)
        chat.configure()
        base = chat.sync('first','one','Original question',conversation_title='DMS',service='claude')
        child = chat.sync('second','one','Connection request',service='chatgpt')
        chat.reply('second','one','Reply on ChatGPT')
        path = self.note(base,base['message_id'])
        def catalog():
            return {c['title']:c for c in list_conversations(self.vault,pid)}
        a,b = catalog()['DMS'],catalog()['Connection request']
        for _ in range(2):
            link_continuation(self.vault,pid,b['conversation_id'],a['conversation_id'])
        chat.sync('second','two','Next question',conversation_title='Child renamed',service='chatgpt')
        self.assertEqual(list(catalog()), ['DMS'])
        self.assertEqual(path,self.note(child,child['message_id']))
        self.assertEqual(list((self.store.area/'대화').glob('*.md')),[path])
        body = path.read_text(encoding='utf-8')
        self.assertEqual(body.count('Reply on ChatGPT'),1)
        self.assertIn('. ChatGPT',body)
        self.assertEqual(project_records(self.vault,pid)['written'],[])
        page = read_conversation(self.vault,pid,b['conversation_id'])
        self.assertEqual([(m['service'],m['text']) for m in page['messages']],
                         [('Claude','Original question'),('ChatGPT','Connection request'),
                          ('ChatGPT','Reply on ChatGPT'),('ChatGPT','Next question')])

    def test_reconciled_branch_preserves_old_sources_once_and_accepts_new_turns(self):
        from obsidian_agent.conversation_access import list_conversations, read_conversation
        url = 'https://claude.ai/chat/11111111-1111-4111-8111-111111111111'
        pid = self.reg['project_id']
        old = import_history(self.vault, pid, url, 'Original', 'turns-0-0', 'previous copy', 'conversation_text', 'partial')
        path = self.note(old, 'turns-0-0')
        with path.open('a', encoding='utf-8') as stream:
            stream.write('personal memo')
        messages = [dict(message_id=str(i), branch_position=i, role=role, text=text,
                         pointer=f'/messages/{i-1}/text', content_status=status) for i, (role, text, status) in
                    enumerate([('user','repeated','present'), ('assistant','response','present'),
                               ('user','repeated','present'), ('user','','attachment_only')], 1)]
        source = dict(kind='import', client='claude', session_id=url.rsplit('/',1)[1], event_name='ReconciledDesktopTranscript',
                      event_id='leaf', conversation_url=url, conversation_title='Original', coverage=['selected_displayed_branch'],
                      reconciled_records=[old['record_id']], messages=messages)
        for _ in range(2):
            self.store.append(encoded(messages), source)
            self.assertFalse(project_records(self.vault, pid)['conflicts'])
        self.assertEqual(self.note(old, 'turns-0-0'), path)
        body = path.read_text(encoding='utf-8')
        self.assertNotIn('previous copy', body)
        self.assertEqual(body.count('repeated'), 2)
        self.assertIn('personal memo', body)
        self.assertIn('첨부만 보낸', body)
        relay = McpChat(self.vault, pid)
        relay.configure()
        relay.sync('same', 'follow', 'after backfill', conversation_url=url)
        chat, = list_conversations(self.vault, pid)
        self.assertEqual(chat['missing_bodies'], 0)
        page = read_conversation(self.vault, pid, chat['conversation_id'])
        self.assertEqual([m['text'] for m in page['messages']], ['repeated','response','repeated','','after backfill'])

    def save(self, event='t1', session='s1', text='첫 질문', title=None, role='user'):
        source = self.source(event)
        source['session_id'] = session
        source['messages'][0].update(text=text, role=role)
        if title:
            source['conversation_title'] = title
        row = self.store.append(encoded([event, session, text, role]), source)
        project_records(self.vault, self.reg['project_id'])
        return row

    def note(self, row, mid='m1'):
        location = locate_message(self.vault, self.reg['project_id'], row['record_id'], mid)
        return self.vault / location['note_path']

    def test_cross_day_same_conversation_and_readable_title(self):
        first = self.save(title='연결 오류 확인')
        with patch('obsidian_agent.record_views._day', return_value='2030-01-01'):
            second = self.save('t2', text='후속 질문')
        self.assertEqual(self.note(first), self.note(second))
        self.assertEqual(self.note(first).name, '연결 오류 확인.md')
        body = self.note(first).read_text(encoding='utf-8')
        self.assertIn('첫 질문', body)
        self.assertIn('후속 질문', body)
        self.assertNotIn('## message-', body)
        self.assertNotIn('raw_sha256', body)
        self.assertNotIn('```\n첫 질문', body)

    def test_different_sessions_same_title_and_ai_only_fallback(self):
        a = self.save(title='제목')
        b = self.save(session='s2', title='제목')
        c = self.save(session='s3', text='AI must not name this chat', role='assistant')
        self.assertNotEqual(self.note(a), self.note(b))
        self.assertIn('제목 없는', self.note(c).name)
        self.assertNotIn('AI must', self.note(c).name)

    def test_quoted_markdown_keeps_code_without_creating_graph_or_html(self):
        r = self.save(text='A **bold** statement\n[[Unrelated]]\n<img src="https://invalid/x">\n```python\nx = 1\n```')
        body = self.note(r).read_text(encoding='utf-8')
        self.assertIn('**bold**', body)
        self.assertIn('```python\nx = 1\n```', body)
        self.assertNotIn('Unrelated', extract_links(body))
        self.assertNotIn('<img src=', body)

    def test_empty_user_body_is_visible_and_quality_is_separate(self):
        chat = McpChat(self.vault, self.reg['project_id'])
        chat.configure()
        result = chat.sync('chat', 'turn', '')
        self.assertTrue(result['saved'])
        self.assertEqual(result['content_status'], 'missing_or_unknown')
        row = self.store.read(result['record_id'])[0]
        self.assertIn('사용자 입력 본문을 확보하지 못했습니다', self.note(row, result['message_id']).read_text(encoding='utf-8'))

    def test_optional_relay_metadata_and_reply_versions(self):
        chat = McpChat(self.vault, self.reg['project_id'])
        chat.configure()
        saved = chat.sync('chat', 'one', '질문', conversation_title='실제 제목', service='claude')
        old = chat.reply('chat', 'one', '초안 답변')
        chat.sync('chat', 'two', '후속', previous_turn_key='one', previous_assistant_text='실제 전달 답변')
        row = self.store.read(saved['record_id'])[0]
        path = self.note(row, saved['message_id'])
        self.assertEqual(path.name, '실제 제목.md')
        body = path.read_text(encoding='utf-8')
        self.assertIn('실제 전달 답변', body)
        self.assertIn('이전 버전', body)
        self.assertIn('초안 답변', body)
        locate_message(self.vault, self.reg['project_id'], old['record_id'], old['message_id'])

    def test_late_url_and_title_do_not_split_existing_conversation(self):
        chat = McpChat(self.vault, self.reg['project_id'])
        chat.configure()
        first = chat.sync('chat', 'one', '첫 질문')
        row = self.store.read(first['record_id'])[0]
        path = self.note(row, first['message_id'])
        second = chat.sync('chat', 'two', '후속 질문', conversation_title='나중에 확인한 제목',
                           conversation_url='https://claude.ai/chat/11111111-1111-4111-8111-111111111111')
        next_row = self.store.read(second['record_id'])[0]
        updated = self.note(next_row, second['message_id'])
        self.assertEqual(updated.name, '나중에 확인한 제목.md')
        self.assertEqual(updated, self.note(row, first['message_id']))
        self.assertFalse(path.exists())
        from obsidian_agent.conversation_access import list_conversations
        self.assertEqual(len(list_conversations(self.vault, self.reg['project_id'])), 1)

    def test_generated_messages_are_not_normal_conversations(self):
        self.save(text='This is an app-generated request for a suggested next user message. The user did not write this message.')
        home = (self.store.area / '프로젝트.md').read_text(encoding='utf-8')
        self.assertNotIn('app-generated', home)
        self.assertNotIn('## 주제', home)
        self.assertNotIn('## 결정', home)

    def test_case_only_title_and_unreadable_manual_note(self):
        first = self.save(title='old')
        (self.store.area/'local.md').write_bytes(b'\xff\xfe\x41\x00')
        second = self.save('t2', title='OLD', text='follow-up')
        path = self.note(second)
        self.assertEqual(path.name, 'OLD.md')
        self.assertIn('follow-up', self.note(first).read_text(encoding='utf-8'))

    def test_linked_history_and_relay_leave_one_note_in_conversations(self):
        from obsidian_agent.conversation_titles import observe_claude_title
        pid = self.reg['project_id']
        url = 'https://claude.ai/chat/11111111-1111-4111-8111-111111111111'
        chat = McpChat(self.vault,pid)
        chat.configure()
        saved = chat.sync('one','t1','현재 질문',conversation_title='Early')
        history = import_history(self.vault,pid,url,'Imported','turns-0-1','earlier response','conversation_text','partial')
        historical = self.note(self.store.read(history['record_id'])[0],'turns-0-1')
        with historical.open('a',encoding='utf-8') as handle:
            handle.write('personal observation')
        observe_claude_title(self.vault,pid,saved['record_id'],url,'Imported')
        note, = (self.store.area/'대화').glob('*.md')
        self.assertEqual(note.name, 'Imported.md')
        self.assertIn('earlier response', note.read_text(encoding='utf-8'))
        self.assertTrue(any('personal observation' in p.read_text(encoding='utf-8') for p in (self.store.area/'이전 자료').rglob('*.md')))
        self.assertFalse(project_records(self.vault,pid)['conflicts'])
        home = (self.store.area/'프로젝트.md').read_text(encoding='utf-8')
        self.assertIn('[[projects/demo/대화/Imported|Imported]]', home)

    def test_retargeted_link_backups_stay_with_original_project(self):
        from obsidian_agent.record_store import RecordStore
        self.save(title='Original')
        other_repo = self.root / 'other-repo'
        other_repo.mkdir()
        other = self.registry.register(str(other_repo), 'other', ['claude'])
        other_store = RecordStore(self.vault, other['project_id'])
        for owner in [self.vault, other_store.area]:
            owner.mkdir(parents=True, exist_ok=True)
            (owner/'link.md').write_text(f'private {owner.name} [[Original]]', encoding='utf-8')
        self.save('t2', title='Renamed')
        for owner, backups in [(self.vault, self.vault/'.obsidian_agent/title-link-backups'),
                               (other_store.area, other_store._path('title-link-backups'))]:
            self.assertIn('Renamed', (owner/'link.md').read_text(encoding='utf-8'))
            backup, = list(backups.glob('*.md'))
            self.assertIn(f'private {owner.name}', backup.read_text(encoding='utf-8'))
        for backup in self.store._path('title-link-backups').glob('*.md'):
            self.assertNotIn('private ', backup.read_text(encoding='utf-8'))

    def test_observed_claude_title_without_resending_messages(self):
        from obsidian_agent.conversation_titles import observe_claude_title
        pid = self.reg['project_id']
        chat = McpChat(self.vault, pid)
        chat.configure()
        receipt = chat.sync('one','t1','본문')
        url = 'https://claude.ai/chat/11111111-1111-4111-8111-111111111111'
        for title in ('원래 이름','새 이름','원래 이름'):
            observe_claude_title(self.vault,pid,receipt['record_id'],url,title)
            self.assertEqual(self.note(self.store.read(receipt['record_id'])[0],receipt['message_id']).stem,title)
        count = len(self.store.list())
        observe_claude_title(self.vault,pid,receipt['record_id'],url,'원래 이름')
        self.assertEqual(len(self.store.list()),count)
        with self.assertRaises(ValueError):
            observe_claude_title(self.vault,pid,receipt['record_id'],url.replace('11111111-', '22222222-', 1),'wrong')

    def test_legacy_source_bridge_preserves_manual_notes_and_hash(self):
        source = self.source()
        source['messages'][0]['text'] = 'legacy body'
        row = self.store.append(b'legacy raw', source)
        relative = 'projects/demo/대화/2026-01-01.md'
        key = message_key(row['record_id'], 'm1')
        generated = '<!-- record-view:' + digest(relative.encode()) + ' -->\n## message-' + key + '\nlegacy body\n<!-- end-record-view -->\n'
        path = self.vault / relative
        path.parent.mkdir(parents=True)
        path.write_text(generated + '\nMY NOTE\n', encoding='utf-8')
        manifest = {'schema':1,'files':{relative:{'actual_path':relative,'generated':generated}},'messages':{key:{'note_path':relative,'heading':'message-'+key,'raw_path':row['raw_path'],'raw_sha256':row['raw_sha256']}}}
        (self.store.root/'views.json').write_bytes(encoded(manifest))
        result = project_records(self.vault, self.reg['project_id'])
        self.assertFalse(result['conflicts'])
        self.assertNotEqual(self.note(row),path)
        old = path.read_text(encoding='utf-8')
        self.assertIn('MY NOTE',old)
        self.assertIn('## message-'+key,old)
        self.assertNotIn('\nlegacy body\n',old)
        self.assertEqual(self.store.read(row['record_id'])[1],b'legacy raw')
        self.assertEqual(project_records(self.vault,self.reg['project_id'])['written'],[])

    def test_history_is_title_based_without_opt_in_and_preserves_turns(self):
        saved = import_history(self.vault,self.reg['project_id'],'https://claude.ai/chat/11111111-1111-4111-8111-111111111111',
            '과거 대화','turns-0-1','[turn 0]\nuser: 질문\n\n[turn 1]\nassistant: 답변','conversation_text','partial')
        row=self.store.read(saved['record_id'])[0]
        path=self.note(row,'turns-0-1')
        self.assertEqual(path.name,'과거 대화.md')
        self.assertIn('질문',path.read_text(encoding='utf-8'))

    def test_history_service_turn_labels_on_same_line(self):
        from obsidian_agent.conversation_view import _history_body
        body = _history_body('[turn 0] User:\n질문\n\n[turn 1] Assistant:\n답변\n```text\n[turn 9] User:\n인용 예시\n```')
        self.assertIn('### 사용자 · 원본 turn 0', body)
        self.assertIn('### AI · 원본 turn 1', body)
        self.assertNotIn('### 사용자 · 원본 turn 9', body)

    def test_generated_only_session_becomes_visible_when_user_arrives(self):
        a = self.save(text='This is an app-generated request for a suggested next user message. The user did not write this message.')
        self.assertIn('.obsidian_agent', self.note(a).parts)
        b = self.save('t2', text='실제 사용자 질문')
        self.assertNotIn('.obsidian_agent', self.note(b).relative_to(self.store.area).parts)
        self.assertIn('실제 사용자 질문', self.note(b).name)

    def test_portable_export_avoids_renamed_basename_collisions(self):
        from obsidian_agent.conversation_access import export_conversations
        a = self.save(session='a', text='첫 대화')
        b = self.save(session='b', text='둘째 대화')
        for row,folder in [(a,'one'),(b,'two')]:
            target = self.store.area / '대화' / folder / '같은 이름.md'
            target.parent.mkdir()
            self.note(row).rename(target)
        project_records(self.vault, self.reg['project_id'])
        result = export_conversations(self.vault, self.reg['project_id'], self.root/'export')
        self.assertEqual(len(set(result['files'])), 3)
        texts = [(self.root/'export'/p).read_text(encoding='utf-8') for p in result['files'][1:]]
        self.assertTrue(any('첫 대화' in text for text in texts))
        self.assertTrue(any('둘째 대화' in text for text in texts))

    def test_renamed_snapshot_preserves_notes_links_and_distinct_messages(self):
        from obsidian_agent.conversation_access import list_conversations, read_conversation
        from obsidian_agent.record_context import build_context
        pid = self.reg['project_id']
        source = self.source()
        source.update(kind='import', client='claude', conversation_title='Original')
        source['messages'][0]['text'] = 'USER-REPEATED'
        first = self.store.append(b'first export', source)
        project_records(self.vault, pid)
        old = self.note(first)
        with old.open('a', encoding='utf-8') as handle:
            handle.write('my annotation\n')
        ref = self.store.area / 'reference.md'
        ref.write_text('[[Original#1. 사용자]]', encoding='utf-8')
        source['conversation_title'] = 'Renamed'
        source['messages'].append(dict(source['messages'][0], message_id='m2'))
        second = self.store.append(b'continued export', source)
        self.assertFalse(project_records(self.vault, pid)['conflicts'])
        only, = old.parent.glob('*.md')
        self.assertEqual(only.name, 'Renamed.md')
        self.assertEqual(self.note(first), self.note(second))
        self.assertIn('my annotation', only.read_text(encoding='utf-8'))
        self.assertEqual(only.read_text(encoding='utf-8').count('USER-REPEATED'), 2)
        self.assertIn('Renamed#1. 사용자', ref.read_text(encoding='utf-8'))
        chat, = list_conversations(self.vault, pid)
        self.assertEqual(chat['message_count'], 2)
        self.assertEqual([m['message_id'] for m in read_conversation(self.vault,pid,chat['conversation_id'])['messages']], ['m1','m2'])
        self.assertEqual(build_context(self.vault,pid)['text'].count('USER-REPEATED'), 2)
        self.assertEqual(project_records(self.vault,pid)['written'], [])

    def test_import_preserves_interleaved_message_order_and_reimport_revisions(self):
        source = self.source()
        source['kind'] = 'import'
        source['messages'] = [dict(source['messages'][0], message_id=str(i),
            role='user' if i%2==0 else 'assistant', text=text)
            for i,text in enumerate(['U1','A1','U2','A2'])]
        first = self.store.append(b'import-one', source)
        project_records(self.vault,self.reg['project_id'])
        body = self.note(first,'0').read_text(encoding='utf-8')
        self.assertEqual(sorted(['U1','A1','U2','A2'], key=body.index), ['U1','A1','U2','A2'])
        source['messages'][1]['text'] = 'A1 revised'
        self.store.append(b'import-two',source)
        project_records(self.vault,self.reg['project_id'])
        body = self.note(first,'0').read_text(encoding='utf-8')
        self.assertLess(body.index('\nU1\n'),body.index('\nA1 revised\n'))
        self.assertLess(body.index('\nA1 revised\n'),body.index('\nU2\n'))
        self.assertLess(body.index('\nU2\n'),body.index('\nA2\n'))

    def test_invalid_fence_does_not_activate_quoted_links_or_embeds(self):
        from obsidian_agent.conversation_view import display_text
        for opener in ['    ~~~','\t```','```lang`invalid']:
            body = display_text(opener+'\n\n[[UNINTENDED]]\n<img src="https://invalid/x">\n![remote](https://invalid/x)')
            self.assertNotIn('UNINTENDED',extract_links(body))
            self.assertNotIn('<img ',body)
            self.assertNotIn('\n![remote]',body)

    def test_conflicting_relay_service_is_rejected_before_appending(self):
        chat=McpChat(self.vault,self.reg['project_id']); chat.configure()
        chat.sync('shared-key','one','Claude question',service='claude')
        with self.assertRaisesRegex(ValueError, 'service'):
            chat.sync('shared-key','one','Gemini question',service='gemini')
        self.assertEqual(len(self.store.list()),1)
        reply=chat.reply('shared-key','one','Claude answer')
        self.assertEqual(self.store.read(reply['record_id'])[0]['source']['service'],'claude')

    def test_portable_export_preserves_code_examples(self):
        from obsidian_agent.conversation_access import export_conversations
        self.save(text='```text\n[[KeepThisExactly]]\n```\n\ninline `[[InlineExample]]`',title='코드 예시')
        result=export_conversations(self.vault,self.reg['project_id'],self.root/'code-export')
        body=(self.root/'code-export'/result['files'][1]).read_text(encoding='utf-8')
        self.assertIn('```text\n[[KeepThisExactly]]\n```',body)
        self.assertIn('`[[InlineExample]]`',body)

    def test_multiple_legacy_headings_migrate_idempotently(self):
        rows = [self.store.append(str(i).encode(), self.source(str(i))) for i in range(2)]
        relative = 'projects/demo/대화/old-title.md'
        entries = {}
        for key, heading in zip(sorted(message_key(r['record_id'],'m1') for r in rows), ['z-old', 'a-old']):
            row = next(r for r in rows if message_key(r['record_id'],'m1')==key)
            entries[key] = dict(note_path=relative,heading=heading,raw_path=row['raw_path'],raw_sha256=row['raw_sha256'])
        generated = '<!-- record-view:'+digest(relative.encode())+' -->\n## z-old\nhello\n## a-old\nhello\n<!-- end-record-view -->\n'
        path=self.vault/relative
        path.parent.mkdir(parents=True)
        path.write_text(generated,encoding='utf-8')
        (self.store.root/'views.json').write_bytes(encoded({'schema':1,'files':{relative:{'actual_path':relative,'generated':generated}},'messages':entries}))
        self.assertFalse(project_records(self.vault,self.reg['project_id'])['conflicts'])
        self.assertEqual(project_records(self.vault,self.reg['project_id'])['written'],[])

    def test_context_ignores_workstore_interpretation(self):
        from obsidian_agent.record_context import build_context
        self.save(text='원래 질문')
        with patch('obsidian_agent.record_context._state', return_value={'goal':'STALE INFERRED GOAL','content_hash':'x'}):
            result=build_context(self.vault,self.reg['project_id'])
        self.assertNotIn('STALE INFERRED GOAL',result['text'])
        self.assertIn('원래 질문',result['text'])
        self.assertIn('대화',result['text'])

    def test_paginated_read_is_exact_and_portable_markdown_has_local_navigation(self):
        from obsidian_agent.conversation_access import list_conversations, read_conversation, export_conversations
        self.save(text='한글 원문 ' * 600, title='찾을 대화')
        catalog=list_conversations(self.vault,self.reg['project_id'])
        self.assertEqual(len(catalog),1)
        cid=catalog[0]['conversation_id']
        cursor=None
        recovered=''
        for _ in range(30):
            page=read_conversation(self.vault,self.reg['project_id'],cid,cursor=cursor,max_chars=512)
            recovered+=''.join(m['text'] for m in page['messages'])
            cursor=page['next_cursor']
            if cursor is None: break
        self.assertEqual(recovered,'한글 원문 ' * 600)
        target=self.root/'portable'
        result=export_conversations(self.vault,self.reg['project_id'],target)
        self.assertTrue(result['files'])
        index=(target/'index.md').read_text(encoding='utf-8')
        self.assertIn('찾을 대화',index)
        self.assertNotIn('[[',index)
        self.assertNotIn(str(self.vault),index)
