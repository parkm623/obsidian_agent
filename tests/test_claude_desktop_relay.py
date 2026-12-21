"""Exercise the daily Claude Desktop branch independently of any live client or account."""
import asyncio
import os
import sys
from unittest.mock import patch

from obsidian_agent.daily_chat import catch_up_dialogue, enqueue, import_dialogue, policy_path, select_source
from obsidian_agent.drive_sync import sync_once
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.record_io import atomic, encoded, read_json
from obsidian_agent.record_store import RecordStore
from tests.helpers import load_server
from tests.test_drive_sync import SyncCase


class DesktopRelayTests(SyncCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch.dict(sys.modules))
        self.connect = self.enterContext(patch('obsidian_agent.sync_drive.connect', return_value=self.cloud))
        self.config = self.root / 'desktop.toml'
        self.config.write_text('[drive_sync]\nenabled = true\nfolder_id = "private-sync"\n', encoding='utf8')
        self.chat = McpChat(self.vault, self.pid)
        self.chat.configure()
        atomic(policy_path(self.vault), encoded(dict(schema=1, sources={})))
        select_source(self.vault, self.pid, 'claude', 'selected')
        self.server = load_server(self.vault, self.config)

    def open_chat(self, **changes):
        args = dict(service='claude', source_project='selected', new_chat=True, query='질문?')
        return asyncio.run(self.server.resolve_recording_project(**{**args, **changes}))

    def question(self, key, turn='t1', text='질문?', **extra):
        return self.server.sync_project_chat(self.pid, key, turn, text, service='claude', **extra)

    def reply(self, key, turn='t1', text='답변!'):
        return self.server.save_project_reply(self.pid, key, turn, text)

    def test_capture_on_each_call_sync_and_restore_on_second_pc(self):
        first = self.open_chat()
        self.assertTrue(first['relay_required'])
        self.assertIn('save_project_reply', first['instructions'])
        self.assertEqual(first['cadence'], 'daily')
        self.assertEqual(first['capture_cadence'], 'per_turn')
        self.assertEqual(self.store.list(), [])
        key = first['relay_key']
        self.assertNotEqual(key, first['conversation_key'])
        self.assertNotEqual(self.open_chat()['relay_key'], key)
        same = self.open_chat(new_chat=False, conversation_key=first['conversation_key'], force=True)
        self.assertEqual(key, same['relay_key'])
        with patch('obsidian_agent.mcp_chat.build_context', side_effect=AssertionError('unexpected read')):
            q = self.question(key)
            self.assertEqual(q['drive_sync']['status'], 'synced')
            self.assertEqual(sync_once(self.b, self.cloud, project_roots=self.bind)['downloaded_records'], 1)
            a = self.reply(key)
            self.assertEqual(a['drive_sync']['status'], 'synced')
            self.assertIn('prepared_reply_not_observed_output', a['coverage'])
            for result in (q, a):
                self.assertTrue(result['saved'])
                self.assertTrue(result['notes_updated'])
            writes = len(self.cloud.writes)
            self.assertEqual(q['record_id'], self.question(key)['record_id'])
            self.assertEqual(a['record_id'], self.reply(key)['record_id'])
            self.assertEqual(writes, len(self.cloud.writes))
        self.assertEqual(sync_once(self.b, self.cloud, project_roots=self.bind)['downloaded_records'], 1)
        remote = RecordStore(self.b, self.pid)
        self.assertEqual([remote.read(r['record_id'])[1] for r in remote.list()],
                         [self.store.read(r['record_id'])[1] for r in self.store.list()])
        body = '\n'.join(p.read_text(encoding='utf8') for p in (remote.area / '대화').glob('*.md'))
        self.assertIn('질문?', body)
        self.assertIn('답변!', body)

    def test_correct_visible_answer_once_and_never_replace_it_with_late_draft(self):
        key = self.open_chat()['relay_key']
        self.question(key)
        draft = self.reply(key)
        args = dict(previous_turn_key='t1', previous_assistant_text='실제 답변')
        self.question(key, 't2', '다음', **args)
        self.question(key, 't2', '다음', **args)
        self.reply(key)
        with self.assertRaises(ValueError):
            self.question(key, text='wrong turn')
        self.assertEqual(len(self.store.list()), 4)
        self.assertEqual(self.chat._previous(key, 'assistant:t1')['source']['event_name'], 'PreviousReply')
        self.assertIn('답변!', self.store.read(draft['record_id'])[1].decode())
        self.assertTrue(self.reply(key, 't2', '다음 답변')['saved'])

    def test_scope_stale_keys_invalid_calls_and_ordinary_daily_clients(self):
        first = self.open_chat()
        key = first['relay_key']
        self.assertFalse(self.open_chat(source_project='unknown')['resolved'])
        self.assertNotIn('relay_key', self.open_chat(new_chat=False, capture_mode='code-hooks',
                                                     conversation_key='code'))
        select_source(self.vault, self.pid, 'chatgpt', 'selected')
        self.assertFalse(self.open_chat(service='chatgpt')['relay_required'])
        calls = self.cloud.lists
        self.assertFalse(self.question(first['conversation_key'])['saved'])
        for bad in (lambda: self.question(key, text='  '), lambda: self.reply(key),
                    lambda: self.chat.sync(key, 't1', 'text', service='codex'),
                    lambda: self.question(key, conversation_url='https://example.com/chat/123')):
            with self.assertRaises(ValueError):
                bad()
        policy = read_json(policy_path(self.vault))
        policy['sources'][self.pid]['claude'] = 'replaced'
        atomic(policy_path(self.vault), encoded(policy))
        with self.assertRaises(ValueError):
            self.question(key)
        self.assertEqual(self.cloud.lists, calls)
        self.assertEqual(self.store.list(), [])

    def test_offline_retry_and_stopped_project(self):
        key = self.open_chat()['relay_key']
        self.cloud.offline = True
        q = self.question(key)
        a = self.reply(key)
        self.assertEqual(a['drive_sync']['status'], 'pending')
        self.assertTrue(q['saved'] and a['notes_updated'])
        self.cloud.offline = False
        self.assertEqual(self.reply(key)['drive_sync']['status'], 'synced')
        self.assertEqual(sync_once(self.b, self.cloud, project_roots=self.bind)['downloaded_records'], 2)
        self.registry.set_enabled(self.pid, False, self.registry.get(self.pid)['revision'])
        with self.assertRaises(ValueError):
            self.question(key, 't2')
        self.assertEqual(len(self.store.list()), 2)

    def test_known_chat_does_not_duplicate_on_daily_collection(self):
        key = self.open_chat()['relay_key']
        cid = '11111111-1111-4111-8111-111111111111'
        self.question(key, conversation_url='https://claude.ai/chat/' + cid, conversation_title='대화')
        self.reply(key)
        messages = [dict(role='user', message_id='one', text='질문?'),
                    dict(role='assistant', message_id='two', text='답변!')]
        result = import_dialogue(self.vault, self.pid, 'claude', 'selected', cid, '대화', messages, True)
        self.assertEqual(result['saved'], 0)
        self.assertEqual(len(self.store.list()), 2)

    def test_unbound_pair_does_not_silently_merge_or_duplicate(self):
        key = self.open_chat()['relay_key']
        self.question(key)
        self.reply(key)
        args = (self.vault, self.pid, 'claude', 'selected', '11111111-1111-4111-8111-111111111111', '제목')
        messages = [dict(role='user', message_id='one', text='질문?'),
                    dict(role='assistant', message_id='two', text='답변!')]
        with self.assertRaisesRegex(ValueError, 'unbound'):
            import_dialogue(*args, messages, True)
        with self.assertRaisesRegex(ValueError, 'unbound'):
            catch_up_dialogue(*args, [], visible_excerpt=dict(
                date='2026-12-21', pairs=[dict(question='질문?', answer='답변!')]))
        self.assertEqual(len(self.store.list()), 2)
        messages[1]['text'] = '다른 답변'
        self.assertEqual(import_dialogue(*args, messages, True)['saved'], 2)
        tail = [dict(role='user', message_id='three', text='질문?'),
                dict(role='assistant', message_id='four', text='답변!')]
        with self.assertRaisesRegex(ValueError, 'unbound'):
            import_dialogue(*args, messages + tail, True)

    def test_same_visible_answer_retains_original_and_leaves_code_queue_alone(self):
        enqueue(self.store, self.source(), b'queued')
        key = self.open_chat()['relay_key']
        self.question(key)
        answer = self.reply(key)
        self.question(key, 't2', '둘째', previous_turn_key='t1', previous_assistant_text='답변!')
        delayed = self.reply(key, text='stale')
        self.assertEqual(delayed['record_id'], answer['record_id'])
        self.assertTrue(delayed['retained_previous_reply'])
        self.assertEqual(len(self.store.list()), 3)
        pending = self.vault / '.obsidian_agent/daily-chat' / self.pid / 'pending'
        self.assertEqual(len(list(pending.glob('*.json'))), 1)

    def test_another_pc_reissues_only_the_original_scoped_session(self):
        first = self.open_chat()
        key = first['relay_key']
        self.question(key)
        self.reply(key)
        sync_once(self.b, self.cloud, project_roots=self.bind)
        remote = McpChat(self.b, self.pid)
        with self.assertRaises(ValueError):
            remote.sync(key, 't2', '다음', service='claude')
        self.server = load_server(self.b)
        resumed = self.open_chat(new_chat=False, conversation_key=first['conversation_key'])
        self.assertEqual(key, resumed['relay_key'])
        self.assertEqual(self.question(key, 't2', '다음')['drive_sync']['status'], 'disabled')
        self.assertEqual(len(remote.store.list()), 3)

    def test_not_enrolled_does_not_report_successful_global_transfer(self):
        foreign = self.registry.register(None, 'no-cloud', ['claude'])['project_id']
        McpChat(self.vault, foreign).configure()
        select_source(self.vault, foreign, 'claude', 'other')
        self.server.SETTINGS.config['drive_sync']['project_ids'] = [self.pid]
        other = self.open_chat(source_project='other')
        key = other['relay_key']
        with self.assertRaises(ValueError):
            self.question(key)
        saved = self.server.sync_project_chat(foreign, key, 't1', 'local-only', service='claude')
        self.assertEqual(saved['drive_sync']['status'], 'not_enrolled')
        self.assertTrue(saved['notes_updated'])
        self.assertEqual(sync_once(self.b, self.cloud, project_ids=[self.pid],
                                   project_roots=self.bind)['downloaded_records'], 0)

    def test_read_only_marker_failure_preserves_context_and_disables_capture(self):
        self.store.append(b'old', self.source())
        with patch('obsidian_agent.desktop_relay.atomic', side_effect=OSError('read-only')):
            result = self.open_chat(query='hello')
        self.assertFalse(result['relay_required'])
        self.assertIn('hello', result['text'])
        self.assertNotIn('relay_key', result)
        self.assertEqual(result['recording_error'], 'desktop_session_unavailable')
