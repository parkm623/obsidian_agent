from unittest.mock import patch
from datetime import datetime, timezone
from pathlib import Path

from tests.record_helpers import RecordCase
from obsidian_agent.daily_chat import policy_path, read_note_context, flush, import_dialogue
from obsidian_agent.record_hooks import RecordHookAdapter
from obsidian_agent.record_io import atomic, encoded
from obsidian_agent.mcp_chat import McpChat


class DailyChatTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        atomic(policy_path(self.vault), encoded({'sources':{self.pid:{'chatgpt':'selected'}}}))
        (self.store.area/'프로젝트.md').parent.mkdir(parents=True,exist_ok=True)
        (self.store.area/'프로젝트.md').write_text('# 프로젝트\n## 대화 목록\nactual note',encoding='utf8')

    def event(self, kind, **fields):
        raw = encoded(dict(cwd=str(self.repo),session_id='s',turn_id='t',hook_event_name=kind) | fields)
        return RecordHookAdapter(self.vault).handle(raw,'codex')

    def test_nightly_catch_up_past_five_turns_without_gaps_or_duplicates(self):
        from obsidian_agent import daily_chat
        chat_id = '11111111-1111-4111-8111-111111111111'
        args = self.vault, self.pid, 'chatgpt', 'selected', chat_id, 'DMS'
        messages = [dict(message_id=str(i), role='assistant' if i % 2 else 'user',
                         text='반복 질문' if not i % 2 else f'답변 {i:02d}') for i in range(36)]
        def page(start, end, cursor=None, next_cursor=None):
            return dict(chat_id=chat_id, messages=messages[start:end], cursor=cursor, next_cursor=next_cursor)
        import_dialogue(*args, messages[:9], True)
        newest = page(26, 36, next_cursor='older-1')
        middle = page(16, 26, cursor='older-1', next_cursor='older-2')
        older = page(6, 16, cursor='older-2')
        first = daily_chat.catch_up_dialogue(*args, [newest])
        self.assertEqual((first['status'], first['next_cursor'], first['saved']), ('need_older', 'older-1', 0))
        self.assertEqual(first['last_saved_message_id'], '8')
        with self.assertRaises(ValueError):
            daily_chat.catch_up_dialogue(*args, [newest, older])
        with self.assertRaises(ValueError):
            daily_chat.catch_up_dialogue(*args, [newest, dict(middle, chat_id='another')])
        self.assertEqual(daily_chat.catch_up_dialogue(*args,[newest, middle, older])['saved'], 27)
        self.assertFalse(flush(self.vault,self.pid)['conflicts'])
        self.assertEqual(daily_chat.catch_up_dialogue(*args,[newest])['saved'], 0)
        self.assertEqual(flush(self.vault,self.pid)['written'], [])
        note = (self.store.area/'대화/DMS.md').read_text(encoding='utf8')
        for m in messages[1::2]:
            self.assertEqual(note.count(m['text']), 1)

    def test_nightly_source_windows_must_overlap_and_reach_saved_boundary(self):
        from obsidian_agent import daily_chat
        chat_id = '22222222-2222-4222-8222-222222222222'
        args = self.vault,self.pid,'chatgpt','selected',chat_id,'화면 없는 저장'
        messages = [dict(message_id=str(i), role='assistant' if i%2 else 'user', text=str(i)) for i in range(24)]
        def window(start,end):
            return dict(chat_id=chat_id,messages=messages[start:end])
        latest = window(14,24)
        self.assertEqual(daily_chat.catch_up_dialogue(*args,[latest])['status'],'need_older')
        import_dialogue(*args,messages[:2], True)
        for older in (window(0,13), latest, dict(window(4,18),messages=messages[4:16]+messages[17:18])):
            with self.assertRaises(ValueError):
                daily_chat.catch_up_dialogue(*args,[latest,older])
        self.assertEqual(len(self.store.list()),1)
        self.assertEqual(daily_chat.catch_up_dialogue(*args,[latest,window(6,17),window(0,9)])['saved'],22)
        self.assertEqual(daily_chat.catch_up_dialogue(*args,[latest])['saved'],0)

    def test_hidden_chatgpt_tab_only_bridges_an_exhausted_source(self):
        from obsidian_agent.daily_chat import catch_up_dialogue
        chat_id = '22222222-2222-4222-8222-222222222222'
        args = self.vault, self.pid, 'chatgpt', 'selected', chat_id, 'DMS'
        messages = [dict(message_id=str(i), role='assistant' if i%2 else 'user', text=f'body {i}')
                    for i in range(36)]
        def page(start, end):
            return dict(chat_id=chat_id, messages=messages[start:end])
        import_dialogue(*args, messages[:9], True)
        native = [page(26,36)]
        tab = dict(url='https://chatgpt.com/c/'+chat_id, latest_message_id='35',
                   pages=[page(15,27), page(7,17)])
        self.assertEqual(catch_up_dialogue(*args, native)['status'], 'need_older')
        for bad in (dict(tab, url='https://chatgpt.com/'), dict(tab, latest_message_id='34'),
                    dict(tab, pages=[page(7,26)]), dict(tab, pages=[dict(page(7,27),cursor='made-up')])):
            with self.assertRaises(ValueError):
                catch_up_dialogue(*args, native, hidden_tab=bad)
        pending = catch_up_dialogue(*args,[dict(native[0],next_cursor='older')], hidden_tab=tab)
        self.assertEqual((pending['status'], pending['next_cursor']), ('need_older','older'))
        self.assertEqual(len(self.store.list()), 1)
        self.assertEqual(catch_up_dialogue(*args,native,hidden_tab=tab)['saved'],27)
        self.assertEqual(catch_up_dialogue(*args,native)['saved'],0)
        self.assertEqual(len(self.store.list()),2)

    def test_linked_chat_checkpoint_uses_each_original_and_never_skips_gap(self):
        from obsidian_agent.conversation_access import link_continuation
        from obsidian_agent.daily_chat import catch_up_dialogue
        from obsidian_agent.record_io import read_json
        policy = {self.pid:{'claude':'c-project','chatgpt':'selected'}}
        atomic(policy_path(self.vault),encoded({'sources':policy}))
        cid = '11111111-1111-4111-8111-111111111111'
        gid = '22222222-2222-4222-8222-222222222222'
        claude = self.vault,self.pid,'claude','c-project',cid,'DMS'
        chatgpt = self.vault,self.pid,'chatgpt','selected',gid,'DMS'
        def msg(mid,role):
            return dict(message_id=mid,role=role,text='body '+mid,source_time='2026-11-02T08:31:10Z')
        c1,c2,c3 = msg('cq','user'),msg('ca','assistant'),msg('cq2','user')
        import_dialogue(*claude,[c1,c2],True)
        import_dialogue(*chatgpt,[msg('gq','user'),msg('ga','assistant')],True)
        flush(self.vault,self.pid)
        catalog = read_json(self.store._path('views.json'))['conversations']
        src = {c['service']:c['conversation_id'] for c in catalog}
        link_continuation(self.vault,self.pid,src['ChatGPT'],src['Claude'])
        before = len(self.store.list())
        boundary = catch_up_dialogue(*claude,[])
        self.assertEqual((boundary['last_saved_message_id'],boundary['last_saved_source_time'],boundary['saved_message_count']),
                         ('ca',c2['source_time'],2))
        self.assertEqual(catch_up_dialogue(*chatgpt,[])['last_saved_message_id'],'ga')
        with self.assertRaises(ValueError):
            catch_up_dialogue(*claude[:3],'unselected',*claude[4:],[])
        self.assertEqual(catch_up_dialogue(*claude,[dict(chat_id=cid,messages=[c3])])['status'],'need_older')
        self.assertEqual(len(self.store.list()),before)
        page = [dict(chat_id=cid,messages=[c2,c3])]
        self.assertEqual(catch_up_dialogue(*claude,page)['saved'],1)
        self.assertEqual(catch_up_dialogue(*claude,page)['saved'],0)
        self.assertFalse(flush(self.vault,self.pid)['conflicts'])
        note, = read_json(self.store._path('views.json'))['conversations']
        self.assertEqual(note['message_count'],5)
        body=(self.vault/note['note_path']).read_text(encoding='utf8')
        self.assertEqual(body.count('body cq2'),1)
        self.assertGreater(body.index('body cq2'),body.index('body ga'))

    def test_user_provided_excerpt_is_visible_without_advancing_source_checkpoint(self):
        from obsidian_agent.daily_chat import catch_up_dialogue
        chat_id='11111111-1111-4111-8111-111111111111'
        args=self.vault,self.pid,'chatgpt','selected',chat_id,'DMS'
        anchor=dict(message_id='q1',role='user',text='original question')
        import_dialogue(*args,[anchor],True)
        pair=dict(question='later question',answer='later answer')
        data=dict(kind='conversation_metadata',event_name='UserProvidedExcerpt',client='user-excerpt',
                  service='chatgpt',session_id=chat_id,conversation_url='https://chatgpt.com/c/'+chat_id,
                  conversation_title='DMS',excerpt_date='2026-11-27',pairs=[pair],messages=[],
                  coverage=['user_provided_copy'])
        self.store.append(encoded([pair]),data)
        flush(self.vault,self.pid)
        path=self.store.area/'대화/DMS.md'
        self.assertIn('사용자가 전달한 대화',path.read_text(encoding='utf8'))
        self.assertEqual(path.read_text(encoding='utf8').count('later answer'),1)
        self.assertEqual(catch_up_dialogue(*args,[])['last_saved_message_id'],'q1')
        more=[dict(message_id='q2',role='user',text=pair['question']),
              dict(message_id='a2',role='assistant',text=pair['answer'])]
        import_dialogue(*args,[anchor,*more])
        self.assertFalse(flush(self.vault,self.pid)['conflicts'])
        body=path.read_text(encoding='utf8')
        self.assertNotIn('사용자가 전달한 대화',body)
        self.assertEqual(body.count('later answer'),1)

    def test_any_selected_ai_can_save_across_a_gap_into_one_linked_note(self):
        from obsidian_agent.conversation_access import link_continuation, read_conversation
        from obsidian_agent.daily_chat import catch_up_dialogue
        from obsidian_agent.record_io import read_json
        services = ['claude', 'chatgpt', 'codex', 'gemini', 'another-ai']
        atomic(policy_path(self.vault), encoded({'sources': {self.pid: {s:'selected' for s in services}}}))
        chat_id = '11111111-1111-4111-8111-111111111111'
        args = {s:(self.vault, self.pid, s, 'selected', chat_id, 'DMS') for s in services}
        def pair(service, n):
            return [dict(message_id=f'{role}-{n}', role=role, text=f'{service} {role} [{n}]',
                         source_time='2026-11-27T08:31:10Z') for role in ('user','assistant')]
        def catalog():
            return read_json(self.store._path('views.json'))['conversations']
        def capture(service, *numbers):
            pairs = [dict(question=q['text'], answer=a['text']) for q,a in (pair(service,n) for n in numbers)]
            return catch_up_dialogue(*args[service], [], visible_excerpt=dict(date='2026-11-27',pairs=pairs))
        for service in services:
            import_dialogue(*args[service], pair(service,0), True)
        flush(self.vault, self.pid)
        chats = catalog()
        original = next(c for c in chats if c['service']=='Claude')
        for chat in chats:
            if chat != original:
                link_continuation(self.vault, self.pid, chat['conversation_id'], original['conversation_id'])
        for service in services:
            with self.subTest(service=service):
                self.assertEqual(capture(service,2,3)['new_pairs'],2)
                self.assertEqual(capture(service,3,4)['new_pairs'],1)
                self.assertEqual(capture(service,2,3)['new_pairs'],0)
                self.assertEqual(catch_up_dialogue(*args[service],[])['last_saved_message_id'],'assistant-0')
        flush(self.vault, self.pid)
        note, = catalog()
        self.assertEqual(note['note_path'],original['note_path'])
        def assert_once(indices):
            body=(self.vault/note['note_path']).read_text(encoding='utf8')
            for svc in services:
                for n in indices:
                    for msg in pair(svc,n):
                        self.assertEqual(body.count(msg['text']),1,msg['text'])
        assert_once((0,2,3,4))
        items = read_conversation(self.vault,self.pid,note['conversation_id'])['messages']
        self.assertEqual(sum(m['phase']=='VisibleChatExcerpt' for m in items),30)
        for service in reversed(services):
            pages=[dict(chat_id=chat_id,messages=[m for n in range(5) for m in pair(service,n)])]
            self.assertEqual(catch_up_dialogue(*args[service],pages)['saved'],8)
            self.assertEqual(capture(service,2,3,4)['new_pairs'],0)
        self.assertFalse(flush(self.vault,self.pid)['conflicts'])
        assert_once(range(5))
        self.assertNotIn('원문 대조 전', (self.vault/note['note_path']).read_text(encoding='utf8'))

    def test_nightly_gap_new_provider_identities_and_partial_restore(self):
        from obsidian_agent import daily_chat
        from obsidian_agent.conversation_access import link_continuation, list_conversations
        cid = '33333333-3333-4333-8333-333333333333'
        home=self.vault,self.pid,'chatgpt','selected',cid,'DMS'
        old=dict(role='user',message_id='old',text='old source question')
        import_dialogue(*home,[old],True)
        remote=self.vault,self.pid,'another-ai','team/one','chat-A','DMS'
        with self.assertRaises(ValueError):
            daily_chat.catch_up_dialogue(*remote,[])
        self.assertTrue(daily_chat.select_source(*remote[:4])['added'])
        self.assertFalse(daily_chat.select_source(*remote[:4])['added'])
        with self.assertRaises(ValueError):
            daily_chat.select_source(*remote[:3],'team/two')
        def question(mid,role,body):
            return dict(role=role,message_id=mid,text=body,source_time='2026-11-26T16:02:11Z')
        full=[question('1','user','earlier?'), question('2','assistant','earlier.'),
              question('3','user','same question'),question('4','assistant','same answer'),
              question('5','user','same question'),question('6','assistant','same answer')]
        latest=[dict(chat_id='chat-A',messages=full[2:])]
        first = daily_chat.catch_up_dialogue(*remote,latest)
        self.assertEqual((first['status'],first['new_pairs']),('need_older',2))
        self.assertEqual(daily_chat.catch_up_dialogue(*remote,latest)['new_pairs'],0)
        self.assertIsNone(daily_chat.catch_up_dialogue(*remote,[])['last_saved_message_id'])
        flush(self.vault,self.pid)
        chats={c['service']:c for c in list_conversations(self.vault,self.pid)}
        self.assertEqual(len(chats),2)
        link_continuation(self.vault,self.pid,chats['another-ai']['conversation_id'],chats['ChatGPT']['conversation_id'])
        path=self.vault/chats['ChatGPT']['note_path']
        def check(n):
            text=path.read_text(encoding='utf8')
            self.assertEqual(text.count('same answer'),n)
            self.assertEqual(text.count('same question'),n)
        check(2)
        import_dialogue(*remote,full[:3],True)
        flush(self.vault,self.pid)
        check(2)
        import_dialogue(*remote,full[2:])
        flush(self.vault,self.pid)
        check(2)
        self.assertNotIn('원문 대조 전',path.read_text(encoding='utf8'))
        self.assertEqual(list_conversations(self.vault,self.pid)[0]['message_count'],7)

    def test_queue_daily_context_retry_manual_and_next_day(self):
        result = self.event('UserPromptSubmit',prompt='question')
        self.assertIn('actual note',result['hookSpecificOutput']['additionalContext'])
        self.assertEqual(self.event('UserPromptSubmit',prompt='question'),{})
        self.assertEqual(self.event('Stop',last_assistant_message='response'),{})
        self.assertFalse(self.store.list())
        self.assertFalse(flush(self.vault,self.pid)['conflicts'])
        self.assertEqual(len(self.store.list()),2)
        self.assertEqual(flush(self.vault,self.pid)['written'],[])
        manual = read_note_context(self.vault,self.pid,'s','codex',force=True)
        self.assertIn('response',manual['text'])
        self.assertTrue(read_note_context(self.vault,self.pid,'s','codex')['already_read'])
        with patch('obsidian_agent.daily_chat.datetime') as clock:
            clock.now.return_value=datetime(2030,1,1,tzinfo=timezone.utc)
            self.assertIn('response',read_note_context(self.vault,self.pid,'s','codex')['text'])

    def test_codex_hook_and_chat_reader_take_turns_in_the_existing_note(self):
        from obsidian_agent.conversation_access import link_continuation, list_conversations
        cid='11111111-1111-4111-8111-111111111111'
        args=self.vault,self.pid,'chatgpt','selected',cid,'DMS'
        anchor=dict(role='assistant',message_id='original',text='first app response')
        import_dialogue(*args,[dict(role='user',message_id='start',text='start here'),anchor],True)
        self.event('UserPromptSubmit',prompt='local question')
        self.event('Stop',last_assistant_message='local reply')
        flush(self.vault,self.pid)
        chats={c['service']:c for c in list_conversations(self.vault,self.pid)}
        link_continuation(self.vault,self.pid,chats['Codex']['conversation_id'],chats['ChatGPT']['conversation_id'])
        pair=[dict(role='user',message_id='q',text='back in original'),dict(role='assistant',message_id='a',text='remote reply')]
        import_dialogue(*args,[anchor,*pair])
        self.event('UserPromptSubmit',turn_id='second',prompt='back in local')
        self.event('Stop',turn_id='second',last_assistant_message='latest local reply')
        self.event('Stop',turn_id='second',last_assistant_message='latest local reply')
        self.assertFalse(flush(self.vault,self.pid)['conflicts'])
        self.assertFalse(flush(self.vault,self.pid)['written'])
        chat,=list_conversations(self.vault,self.pid)
        self.assertEqual(chat['note_path'],chats['ChatGPT']['note_path'])
        text=(self.vault/chat['note_path']).read_text(encoding='utf8')
        turns=['first app response','local reply','remote reply','latest local reply']
        positions=[text.index(t) for t in turns]
        self.assertEqual(positions,sorted(positions))
        self.assertEqual(text.count('latest local reply'),1)
        self.assertIn('latest local reply',read_note_context(self.vault,self.pid,cid,'chatgpt',force=True)['text'])

    def test_later_undated_original_reconciles_one_identifiable_earlier_excerpt(self):
        from obsidian_agent.daily_chat import catch_up_dialogue
        cid='11111111-1111-4111-8111-111111111111'
        args=self.vault,self.pid,'chatgpt','selected',cid,'DMS'
        excerpt=dict(date='2025-01-01',pairs=[dict(question='verbatim question',answer='verbatim answer')])
        self.assertEqual(catch_up_dialogue(*args,[],visible_excerpt=excerpt)['new_pairs'],1)
        messages=[dict(role='user',message_id='1',text='verbatim question'),
                  dict(role='assistant',message_id='2',text='verbatim answer')]
        import_dialogue(*args,messages,True)
        self.assertEqual(catch_up_dialogue(*args,[],visible_excerpt=excerpt)['new_pairs'],0)
        flush(self.vault,self.pid)
        body=(self.store.area/'대화/DMS.md').read_text(encoding='utf8')
        self.assertEqual(body.count('verbatim answer'),1)
        self.assertNotIn('원문 대조 전',body)

    def test_chat_daily_import_scope_overlap_and_no_foreground_relay(self):
        chat=McpChat(self.vault,self.pid)
        chat.configure()
        self.assertFalse(chat.guide()['relay_required'])
        self.assertFalse(chat.sync('a','b','q')['saved'])
        self.assertFalse(chat.reply('a','b','a')['saved'])
        args=(self.vault,self.pid,'chatgpt','selected','11111111-1111-4111-8111-111111111111','DMS')
        msgs=[dict(role=r,message_id=str(i),text=t) for i,(r,t) in enumerate([('user','question'),('assistant','response'),('user','more')])]
        self.assertEqual(import_dialogue(*args,msgs[:2],True)['saved'],2)
        self.assertEqual(import_dialogue(*args,msgs)['saved'],1)
        self.assertEqual(import_dialogue(*args,msgs)['saved'],0)
        with self.assertRaises(ValueError): import_dialogue(*args,msgs[:2])
        with self.assertRaises(ValueError): import_dialogue(*args[:3],'other',*args[4:],msgs)
        flush(self.vault,self.pid)
        text=(self.store.area/'대화/DMS.md').read_text(encoding='utf8')
        self.assertEqual(text.count('response'),1)

    def test_desktop_workspace_tracks_reads_with_read_only_vault(self):
        workspace = self.root / 'chat project'
        workspace.mkdir()
        def ensure_local_lock(root,name):
            from obsidian_agent.shared_work import project_lock
            self.assertTrue(root.is_relative_to(workspace))
            return project_lock(root,name)
        with patch('obsidian_agent.daily_chat.project_lock', side_effect=ensure_local_lock):
            for manual,skip in [(False,False),(False,True),(True,False)]:
                result = read_note_context(self.vault,self.pid,'chat-id','chatgpt',
                                           force=manual,state_workspace=workspace)
                self.assertEqual(result['already_read'],skip)
        self.assertEqual(len(list(workspace.rglob('*.json'))),1)
        self.assertFalse((self.vault/'.obsidian_agent/daily-chat').exists())

    def test_linked_url_daily_read_and_manual_refresh(self):
        from obsidian_agent.conversation_access import link_continuation
        from obsidian_agent.record_io import read_json
        chat_id = '11111111-1111-4111-8111-111111111111'
        url = 'https://chatgpt.com/c/' + chat_id
        self.store.append(b'first', self.source())
        source = dict(self.source(), kind='model_relay', client='mcp-chat', service='chatgpt',
                      session_id='old-relay-key', conversation_title='continued')
        self.store.append(b'continued', source)
        self.store.append(b'url', dict(source, kind='conversation_metadata', messages=[], conversation_url=url))
        flush(self.vault, self.pid)
        manifest_path = self.store._path('views.json')
        chats = read_json(manifest_path)['conversations']
        primary = next(c for c in chats if c['service']=='Codex')
        child = next(c for c in chats if c['service']=='ChatGPT')
        link_continuation(self.vault,self.pid,child['conversation_id'],primary['conversation_id'])
        note = self.vault / primary['note_path']

        # Exercise upgrades from a catalog produced before source keys were indexed.
        manifest = read_json(manifest_path)
        for entry in manifest['conversations']:
            entry.pop('source_keys',None)
        atomic(manifest_path,encoded(manifest))
        actual_read = Path.read_text
        opened = []
        def observe(path,*args,**kwargs):
            if path.suffix == '.md':
                opened.append(path)
            return actual_read(path,*args,**kwargs)
        with patch.object(Path, 'read_text', observe):
            first = read_note_context(self.vault,self.pid,'old-relay-key','chatgpt',url=url)
            self.assertEqual(first['note_path'],primary['note_path'])
            self.assertTrue(read_note_context(self.vault,self.pid,chat_id,'chatgpt')['already_read'])
            with note.open('a',encoding='utf8') as f:
                f.write('\nmanual refresh marker\n')
            manual = read_note_context(self.vault,self.pid,chat_id,'chatgpt',force=True)
            self.assertIn('manual refresh marker',manual['text'])
            self.assertTrue(read_note_context(self.vault,self.pid,chat_id,'chatgpt',url=url)['already_read'])
            with patch('obsidian_agent.daily_chat.datetime') as clock:
                clock.now.return_value = datetime(2030,1,1,tzinfo=timezone.utc)
                self.assertEqual(read_note_context(self.vault,self.pid,chat_id,'chatgpt')['note_path'],primary['note_path'])
        self.assertEqual(opened,[note]*3)

    def test_image_only_legacy_boundary_needs_corroboration(self):
        chat_id = '11111111-1111-4111-8111-111111111111'
        args = self.vault,self.pid,'chatgpt','selected',chat_id,'DMS'
        turns = [('user','earlier question'),('assistant','prepared answer'),('user',''),('assistant','image answer')]
        for i,(role,body) in enumerate(turns):
            src = dict(self.source(str(i)), kind='model_relay',client='mcp-chat',service='chatgpt',
                       conversation_url='https://chatgpt.com/c/'+chat_id)
            src['messages']=[dict(message_id=role+':'+str(i),role=role,text=body,pointer='/text')]
            self.store.append(encoded({'text':body}),src)
        original = [dict(message_id=str(i),role=role,text=body) for i,(role,body) in enumerate(turns)]
        original[1]['text']='observed answer'
        original[2]['text']='[User attached 1 image; image contents were not included]'
        more = [dict(message_id='next',role='user',text='next question')]
        with self.assertRaises(ValueError):
            import_dialogue(*args,original[2:]+more)
        self.assertEqual(import_dialogue(*args,original+more)['saved'],1)
        self.assertEqual(import_dialogue(*args,original+more)['saved'],0)

    def test_source_comparison_binds_existing_legacy_rows_without_new_dialogue(self):
        from obsidian_agent.conversation_view import current_messages
        from obsidian_agent.record_io import read_json
        chat_id = '11111111-1111-4111-8111-111111111111'
        chat_url = 'https://chatgpt.com/c/' + chat_id
        relay = dict(self.source(),kind='model_relay',client='mcp-chat',session_id='old',
                     conversation_title='old title',messages=[
                         dict(role='user',message_id='old-q',text='',pointer='/q'),
                         dict(role='assistant',message_id='old-a',text='answer',pointer='/a')])
        saved = self.store.append(encoded(dict(q='',a='answer')),relay)
        other = self.store.append(b'other',dict(relay,session_id='another'))
        proof = [dict(role='user',relay_id='old-q',native_id='q',attachment_only=True),
                 dict(role='assistant',relay_id='old-a',native_id='a')]
        self.store.append(encoded(proof),dict(relay,kind='conversation_metadata',event_name='VerifiedChatOrigin',
                          service='chatgpt',conversation_url=chat_url,conversation_title='verified',
                          messages=[],verified_messages=proof))
        flush(self.vault,self.pid)
        catalog = read_json(self.store._path('views.json'))['conversations']
        chat = next(c for c in catalog if c['conversation_url']==chat_url)
        self.assertEqual((chat['service'],chat['message_count'],chat['missing_bodies']),('ChatGPT',2,0))
        self.assertEqual(import_dialogue(self.vault,self.pid,'chatgpt','selected',chat_id,'verified',[
            dict(message_id='a',role='assistant',text='answer')])['saved'],0)
        rows = current_messages(self.store.list())
        self.assertTrue(all('observed_message_id' not in m for _,r,m in rows if r['record_id']==other['record_id']))
        self.assertEqual(self.store.read(saved['record_id'])[0]['source'],relay)

    def test_verified_message_identity_wins_over_repeated_legacy_text(self):
        from obsidian_agent.daily_chat import catch_up_dialogue
        chat_id = '11111111-1111-4111-8111-111111111111'
        args = self.vault, self.pid, 'chatgpt', 'selected', chat_id, 'DMS'
        url = 'https://chatgpt.com/c/' + chat_id
        relay = dict(self.source(),kind='model_relay',client='mcp-chat',service='chatgpt',
                     conversation_url=url,conversation_title='DMS',messages=[
                         dict(role='user',message_id='old-q',text='question',pointer='/q'),
                         dict(role='assistant',message_id='old-a',text='answer',pointer='/a')])
        self.store.append(encoded(dict(q='question',a='answer')),relay)
        proof = [dict(role=r,relay_id='old-'+i,native_id=i) for r,i in [('user','q'),('assistant','a')]]
        self.store.append(encoded(proof),dict(relay,kind='conversation_metadata',event_name='VerifiedChatOrigin',
                          messages=[],verified_messages=proof))
        latest = [dict(role='user',message_id='new-q',text='question'),
                  dict(role='assistant',message_id='new-a',text='answer')]
        result = catch_up_dialogue(*args,[dict(chat_id=chat_id,messages=latest)])
        self.assertEqual((result['status'],result['last_saved_message_id']),('need_older','a'))
        full = [dict(message_id='a',role='assistant',text='answer'),*latest]
        self.assertEqual(catch_up_dialogue(*args,[dict(chat_id=chat_id,messages=full)])['saved'],2)
