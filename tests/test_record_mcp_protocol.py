"""Real stdio protocol round trip against a synthetic vault."""
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path
from tests.record_helpers import RecordCase


class McpProtocolTests(RecordCase):
    def test_real_stdio_tools_and_status(self):
        from obsidian_agent.drive_backup import configure_default
        configure_default(self.vault, 'protocol-folder', 'protocol-job')
        config = self.root / 'protocol.toml'
        config.write_text('',encoding='utf8')
        env = dict(os.environ, OBSIDIAN_VAULT_PATH=str(self.vault), OBSIDIAN_AGENT_CONFIG=str(config),
                   PYTHONDONTWRITEBYTECODE='1')
        server_path = str(Path(__file__).resolve().parents[1] / 'server.py')
        process = subprocess.Popen([sys.executable, '-B', server_path],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        output = queue.Queue()
        def reader():
            for line in process.stdout:
                output.put(line)
        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        def send(message):
            process.stdin.write(json.dumps(message).encode() + b'\n')
            process.stdin.flush()
        def response(identity):
            while True:
                value = json.loads(output.get(timeout=20))
                if value.get('id') == identity:
                    self.assertNotIn('error', value)
                    return value['result']
        try:
            send(dict(jsonrpc='2.0', id=1, method='initialize', params=dict(protocolVersion='2024-11-05', capabilities={}, clientInfo=dict(name='synthetic-test', version='1'))))
            self.assertIn('serverInfo', response(1))
            send(dict(jsonrpc='2.0', method='notifications/initialized'))
            send(dict(jsonrpc='2.0', id=2, method='tools/list', params={}))
            names = {t['name'] for t in response(2)['tools']}
            self.assertIn('register_recording_project', names)
            self.assertNotIn('create_entities', names)
            send(dict(jsonrpc='2.0', id=3, method='tools/call', params=dict(name='get_recording_status', arguments=dict(project_id=self.reg['project_id']))))
            result = response(3)
            self.assertFalse(result.get('isError', False))
            self.assertEqual(json.loads(result['content'][0]['text'])['record_count'], 0)
            def call(identity, name, **arguments):
                send(dict(jsonrpc='2.0',id=identity,method='tools/call',
                          params=dict(name=name,arguments=arguments)))
                result=response(identity)
                self.assertFalse(result.get('isError',False),result)
                structured = result.get('structuredContent')
                if structured is not None:
                    return structured['result'] if set(structured) == {'result'} else structured
                return json.loads(result['content'][0]['text'])
            setup=call(4,'configure_project_chat',project_id=self.reg['project_id'])
            self.assertIn(self.reg['project_id'],setup['instructions'])
            self.assertFalse(setup['project_instructions_applied'])
            first=call(5,'sync_project_chat',project_id=self.reg['project_id'],
                       conversation_key='protocol-a',turn_key='1',user_text='프로토콜 질문 🧪')
            self.assertTrue(first['saved'])
            saved=call(6,'save_project_reply',project_id=self.reg['project_id'],
                       conversation_key='protocol-a',turn_key='1',assistant_text='프로토콜 답변 A  B')
            self.assertTrue(saved['saved'])
            second=call(7,'sync_project_chat',project_id=self.reg['project_id'],
                        conversation_key='protocol-b',turn_key='1',user_text='이전 맥락')
            self.assertIn('프로토콜 답변 A  B',second['context']['text'])
            self.assertEqual(len(self.store.list()),3)
            new_root = self.root / 'new-project'
            new_root.mkdir()
            registered = call(8, 'register_recording_project', project_root=str(new_root),
                              project_name='new-project', clients=['codex'])
            self.assertTrue(registered['drive_backup']['eligible_for_scheduled_backup'])
            targets = call(9, 'list_drive_backup_targets', automation_id='protocol-job')
            self.assertEqual([r['project_id'] for r in targets], [registered['registration']['project_id']])
            status = call(10, 'get_recording_status', project_id=targets[0]['project_id'])
            self.assertFalse(status['separate_backup_verified'])
            chat = call(11, 'register_chat_project', project_name='Chat without folder')
            pid = chat['registration']['project_id']
            self.assertIsNone(chat['registration']['project_root'])
            self.assertTrue(chat['drive_backup']['eligible_for_scheduled_backup'])
            self.assertFalse(chat['chat_setup']['project_instructions_applied'])
            self.assertTrue(call(12, 'sync_project_chat', project_id=pid,
                                 conversation_key='chat-1', turn_key='1', user_text='folderless input')['saved'])
            self.assertTrue(call(13, 'save_project_reply', project_id=pid,
                                 conversation_key='chat-1', turn_key='1', assistant_text='folderless answer')['saved'])
            restored = call(14, 'sync_project_chat', project_id=pid,
                            conversation_key='chat-2', turn_key='1', user_text='continue')
            self.assertIn('folderless answer', restored['context']['text'])
            self.assertNotIn('프로토콜 답변 A  B', restored['context']['text'])
            history=call(15, 'import_chat_history', project_id=pid,
                         conversation_url='https://claude.ai/chat/11111111-1111-4111-8111-111111111111',
                         title='과거 시험',chunk_key='part1',text='검색에서 읽은 과거 내용',
                         content_kind='search_excerpt',completeness='partial',excluded_categories=['tool_activity'])
            self.assertTrue(history['saved'])
            self.assertFalse(history['complete_transcript_verified'])
            imported=call(16,'list_imported_chat_history',project_id=pid)
            self.assertEqual(len(imported),1)
            self.assertEqual(imported[0]['completeness'],'partial')
            self.assertEqual(imported[0]['excluded_categories'],['tool_activity'])
            rebuilt = call(17, 'rebuild_record_views', project_id=pid, history_by_chat=True)
            self.assertFalse(rebuilt['conflicts'])
            self.assertFalse(rebuilt['written'])  # Conversation layout is already the default.
            self.assertFalse(call(18, 'rebuild_record_views', project_id=pid)['written'])
            catalog = call(19, 'list_project_conversations', project_id=pid)
            captured = next(c for c in catalog if c['title'] == '과거 시험')
            page = call(20, 'read_project_conversation', project_id=pid,
                        conversation_id=captured['conversation_id'], max_chars=512)
            self.assertEqual(page['messages'][0]['text'], '검색에서 읽은 과거 내용')
            self.assertIsNone(page['next_cursor'])
            exported = call(21, 'export_project_conversations', project_id=pid,
                            destination=str(self.root / 'portable'))
            self.assertTrue((self.root / 'portable' / 'index.md').exists())
            from obsidian_agent.daily_chat import policy_path
            from obsidian_agent.record_io import atomic, encoded
            atomic(policy_path(self.vault),encoded(dict(schema=1,sources={})))
            for i,provider in enumerate(('claude','other-ai')):
                call(22+i,'select_daily_chat_source',project_id=pid,service=provider,source_project='workspace')
            primary=dict(project_id=pid,service='claude',source_project='workspace',
                         chat_id='22222222-2222-4222-8222-222222222222',title='shared')
            other=dict(primary,service='other-ai',chat_id='opaque-id')
            originals=[dict(role='user',message_id='a',text='original'),dict(role='assistant',message_id='b',text='answer')]
            call(24,'catch_up_daily_chat',**primary,pages=[dict(chat_id=primary['chat_id'],messages=originals)],
                 starts_at_first=True)
            payload=dict(pages=[],visible_excerpt=dict(date='2026-11-27',pairs=[dict(question='new input',answer='new reply')]))
            self.assertEqual(call(25,'catch_up_daily_chat',**other,**payload)['new_pairs'],1)
            candidates=call(26,'list_project_conversations',project_id=pid)
            ids={c['service']:c['conversation_id'] for c in candidates if c['title']=='shared'}
            call(27,'link_project_conversation',project_id=pid,continuation_id=ids['other-ai'],original_id=ids['Claude'])
            self.assertEqual(call(28,'catch_up_daily_chat',**other,**payload)['new_pairs'],0)
            self.assertFalse(call(29,'flush_daily_chat_notes',project_id=pid)['conflicts'])
            linked=[c for c in call(30,'list_project_conversations',project_id=pid) if c['title']=='shared']
            self.assertEqual(len(linked),1)
            body=(self.vault/linked[0]['note_path']).read_text(encoding='utf8')
            self.assertEqual((body.count('new input'),body.count('new reply')),(1,1))

            compact_keys = {'conversation_id', 'title', 'service', 'message_count',
                            'last_received_at', 'pending_pair_count', 'missing_bodies'}
            with self.subTest('compact catalog preserves ordering and counts'):
                full = call(31, 'list_project_conversations', project_id=pid, view='full')
                compact = call(32, 'list_project_conversations', project_id=pid, view='compact')
                self.assertIn('records', full[0])
                self.assertEqual(compact, [{k: c[k] for k in compact_keys} for c in full])
            with self.subTest('compact page preserves exact messages and cursor'):
                compact_page = call(33, 'read_project_conversation', project_id=pid,
                                    conversation_id=captured['conversation_id'], max_chars=512, view='compact')
                self.assertEqual(compact_page, dict(page, conversation={k: captured[k] for k in compact_keys}))
            with self.subTest('MCP and CLI list linked source chats separately'):
                sources = call(34, 'list_source_conversations', project_id=pid)
                shared = [c for c in sources if c['title'] == 'shared']
                self.assertEqual(len({c['source_conversation_id'] for c in shared}), 2)
                self.assertCountEqual([(c['service'], c['message_count'], c['pending_pair_count']) for c in shared],
                                      [('Claude', 2, 0), ('other-ai', 0, 1)])
                projects = call(35, 'list_recording_projects')
                self.assertEqual([(p['project_id'], p['project_number']) for p in projects],
                                 [(self.reg['project_id'], 1), (registered['registration']['project_id'], 2), (pid, 3)])
                for n, source in enumerate(sources, start=1):
                    self.assertEqual(set(source), compact_keys - {'conversation_id'}
                                     | {'source_conversation_id', 'chat_number', 'project_number'})
                    self.assertEqual((source['project_number'], source['chat_number']), (3, n))
                result = subprocess.run(
                    [sys.executable, '-B', '-X', 'utf8', server_path, 'conversation-sources', '--input', '-'],
                    input=json.dumps({'project_id': pid}).encode(), capture_output=True, env=env, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr.decode())
                self.assertEqual(json.loads(result.stdout), sources)
        finally:
            process.kill()
            process.wait(timeout=5)
            process.stdin.close()
            thread.join(timeout=5)
            process.stdout.close()
