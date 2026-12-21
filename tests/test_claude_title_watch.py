from contextlib import nullcontext
from hashlib import sha256
from unittest.mock import Mock, patch

from obsidian_agent.claude_title_watch import SelectedChats, _follow_selected
from obsidian_agent.conversation_access import link_continuation, list_conversations, read_conversation
from obsidian_agent.daily_chat import policy_path, select_source
from obsidian_agent.desktop_relay import issue
from obsidian_agent.history_import import import_history
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.record_io import atomic, encoded
from tests.record_helpers import RecordCase


class ClaudeTitleTests(RecordCase):
    url = 'https://claude.ai/chat/11111111-1111-4111-8111-111111111111'
    project = '22222222-2222-4222-8222-222222222222'

    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.relay = McpChat(self.vault, self.pid)
        self.relay.configure()
        self.selected = SelectedChats(self.vault, {self.pid: self.project})

    def observe(self, title, prompt=None, project=None):
        token = sha256(prompt.encode()).hexdigest() if prompt else None
        sample = dict(url=self.url, title=title, prompt_hash=token, project=project or self.project)
        self.selected.apply(sample, *self.selected.candidates())

    def desktop(self, name='one', prompt='질문\r\n전문', **metadata):
        if not policy_path(self.vault).exists():
            atomic(policy_path(self.vault), encoded(dict(schema=1, sources={})))
            select_source(self.vault, self.pid, 'claude', self.project)
        key = issue(self.relay, self.project, name)
        self.relay.sync(key, 'turn', prompt, service='claude', **metadata)
        return key

    def sample(self, **fields):
        sample = dict(url=self.url, project=self.project, title='자동 제목',
                      prompt_hash=sha256('질문\n전문'.encode()).hexdigest())
        return {**sample, **fields}

    def test_reopen_links_only_stable_observations_and_syncs_metadata_once(self):
        self.selected.save_list(self.project, [dict(url=self.url, title='자동 제목')])
        with patch('obsidian_agent.record_store.now', return_value='2025-02-13T04:40:00+00:00'):
            key = self.desktop()
        with patch('obsidian_agent.record_store.now', return_value='2025-02-13T04:55:36+00:00'):
            self.relay.reply(key, 'turn', '최종 답변')
        self.assertTrue(list_conversations(self.vault, self.pid)[0]['link_pending'])
        sample = self.sample(prompt_time=None, reply_time='2025-02-13T04:55:45.0000000Z')
        # First poll still has the old header. Reopening and idle polls must be idempotent.
        read = Mock(side_effect=[dict(sample, title='다른 제목'), sample, sample, sample])
        stop = Mock()
        stop.is_set.side_effect = [False] * 5 + [True, True]
        settings = object()
        with patch('obsidian_agent.claude_title_watch.reader', return_value=nullcontext(read)), \
                patch('obsidian_agent.drive_sync.sync_desktop_delivery', return_value={'status': 'synced'}) as sync:
            _follow_selected(self.vault, self.selected.projects, stop, settings)
        self.assertEqual([c.args[0]['checkPrompt'] for c in read.call_args_list], [True, True, True, False])
        question, reply, title = self.store.list()
        self.assertEqual(title['source']['event_name'], 'ObservedTitle')
        self.assertEqual(title['source']['messages'], [])
        sync.assert_called_once_with(settings, self.pid, {'record_id': title['record_id']})
        self.assertEqual(self.relay.sync(key, 'turn', '질문\r\n전문', service='claude')['record_id'], question['record_id'])
        self.assertEqual(self.relay.reply(key, 'turn', '최종 답변')['record_id'], reply['record_id'])
        self.relay.sync(key, 'two', '이어서', service='claude')
        chat, = list_conversations(self.vault, self.pid)
        self.assertEqual((chat['conversation_url'], chat['title'], chat['message_count']), (self.url, '자동 제목', 3))
        self.assertFalse(chat['link_pending'])

    def test_desktop_requires_matching_clock_and_same_turn(self):
        key = self.desktop()
        self.relay.reply(key, 'turn', '답변')
        self.relay.sync(key, 'next', '질문\n전문', service='claude')
        for sample in [self.sample(), self.sample(reply_time='recent'),
                       self.sample(prompt_time='yesterday'), self.sample(prompt_time='2024-01-01T12:30:00Z'),
                       self.sample(prompt_time='recent', project='other')]:
            self.selected.apply(sample, *self.selected.candidates())
        self.assertEqual(len(self.store.list()), 3)
        self.selected.apply(self.sample(prompt_time='recent'), *self.selected.candidates())
        self.assertEqual(self.store.list()[-1]['source']['conversation_url'], self.url)

    def test_desktop_duplicate_prompt_and_existing_url_stay_separate(self):
        self.desktop('owner', prompt='다른 대화', conversation_url=self.url, conversation_title='자동 제목')
        self.desktop('new')
        self.selected.apply(self.sample(prompt_time='recent'), *self.selected.candidates())
        self.desktop('duplicate')
        other = self.url.replace('11111111-', '33333333-')
        self.selected.apply(self.sample(prompt_time='recent', url=other), *self.selected.candidates())
        self.assertEqual(len(self.store.list()), 3)
        self.assertEqual(len(list_conversations(self.vault, self.pid)), 3)

    def test_desktop_rechecks_source_and_last_question_after_sampling(self):
        key = self.desktop()
        cached = self.selected.candidates()
        self.desktop('racing')
        with self.assertRaisesRegex(ValueError, 'candidates changed'):
            self.selected.apply(self.sample(prompt_time='recent'), *cached)
        self.relay.sync(key, 'two', '새 질문', service='claude')
        with self.assertRaisesRegex(ValueError, 'question changed'):
            self.selected.apply(self.sample(prompt_time='recent'), *cached)
        cached = self.selected.candidates()
        atomic(policy_path(self.vault), encoded(dict(schema=1, sources={})))
        sample = self.sample(prompt_time='recent', prompt_hash=sha256('새 질문'.encode()).hexdigest())
        with self.assertRaises(ValueError):
            self.selected.apply(sample, *cached)
        fresh = SelectedChats(self.vault, self.selected.projects)
        known, pending = fresh.candidates()
        self.assertTrue(all(not turn.local for turns in pending.values() for _, turn, _ in turns))
        self.assertIsNone(fresh.apply(sample, known, pending))
        self.assertEqual(len(self.store.list()), 3)

    def test_renaming_primary_does_not_bind_unrelated_continuation(self):
        owner = self.desktop('owner', prompt='이전 대화', conversation_url=self.url, conversation_title='제목')
        self.desktop('child')
        chats = list_conversations(self.vault, self.pid)
        parent, = [c for c in chats if c['conversation_url']]
        child, = [c for c in chats if not c['conversation_url']]
        link_continuation(self.vault, self.pid, child['conversation_id'], parent['conversation_id'])
        self.selected.apply(self.sample(), *self.selected.candidates())
        meta, = [r['source'] for r in self.store.list() if r['source']['event_name'] == 'ObservedTitle']
        self.assertEqual(meta['session_id'], owner)

    def test_title_alone_then_followup_and_duplicate_observation(self):
        self.relay.sync('stable', 'one', 'first', conversation_title='Initial', conversation_url=self.url)
        self.relay.reply('stable', 'one', 'answer')
        self.observe('Renamed')
        count = len(self.store.list())
        self.observe('Renamed')
        self.assertEqual(len(self.store.list()), count)
        self.relay.sync('stable', 'two', 'next', previous_turn_key='one', previous_assistant_text='answer')
        self.relay.reply('stable', 'two', 'second answer')
        chat, = list_conversations(self.vault, self.pid)
        note, = (self.store.area / '대화').glob('*.md')
        self.assertEqual(note.name, 'Renamed.md')
        page = read_conversation(self.vault, self.pid, chat['conversation_id'])
        self.assertEqual([m['text'] for m in page['messages']], ['first', 'answer', 'next', 'second answer'])

    def test_unbound_relay_requires_unique_full_prompt_in_selected_project(self):
        self.relay.sync('a', 'one', 'First sentence. Second sentence.')
        before = len(self.store.list())
        self.observe('Should skip', 'First sentence.')
        self.observe('Should skip', 'First sentence. Second sentence.', project='another project')
        self.assertEqual(len(self.store.list()), before)
        self.relay.sync('b', 'one', 'First sentence. Second sentence.')
        before = len(self.store.list())
        self.observe('Ambiguous', 'First sentence. Second sentence.')
        self.assertEqual(len(self.store.list()), before)
        self.relay.sync('b', 'two', 'Unique subsequent prompt')
        self.observe('Confirmed', 'Unique subsequent prompt')
        matches = [c for c in list_conversations(self.vault, self.pid) if c['conversation_url'] == self.url]
        self.assertEqual([c['title'] for c in matches], ['Confirmed'])

    def test_known_import_and_first_live_relay_converge(self):
        import_history(self.vault, self.pid, self.url, 'Imported', 'old', 'old excerpt', 'conversation_text', 'partial')
        self.relay.sync('a', 'one', 'New turn')
        self.observe('Latest', 'New turn')
        chat, = list_conversations(self.vault, self.pid)
        self.assertEqual(chat['title'], 'Latest')
        self.assertEqual(chat['message_count'], 2)
        self.assertEqual([p.name for p in (self.store.area / '대화').glob('*.md')], ['Latest.md'])
        before = len(self.store.list())
        self.observe('Moved elsewhere', project='another project')
        self.registry.set_enabled(self.pid, False, self.reg['revision'])
        self.observe('Stopped')
        self.assertEqual(len(self.store.list()), before)

    def test_project_list_matches_source_order_and_distinguishes_uncaptured_chats(self):
        from obsidian_agent.record_views import project_records
        import_history(self.vault, self.pid, self.url, 'Saved', 'old', 'old excerpt', 'conversation_text', 'partial')
        other = 'https://claude.ai/chat/33333333-3333-4333-8333-333333333333'
        rows = [dict(url=other, title='New chat'), dict(url=self.url, title='Saved')]
        self.selected.save_list(self.project, rows)
        chat, = list_conversations(self.vault, self.pid)
        self.assertEqual(chat['title'], 'Saved')
        hub = next(p for p in self.store.area.glob('*.md') if '## 대화 목록' in p.read_text(encoding='utf-8'))
        first = hub.read_text(encoding='utf-8')
        self.assertLess(first.index('New chat'), first.index('|Saved]]'))
        self.assertIn('본문 미수집', first)
        self.assertFalse((self.store.area / '대화/New chat.md').exists())
        stamp = self.store._path('views.json').stat().st_mtime_ns
        self.selected.save_list(self.project, rows)
        self.selected.save_list('another project', rows[::-1])
        self.assertEqual(self.store._path('views.json').stat().st_mtime_ns, stamp)
        self.selected.save_list(self.project, rows[:1])
        project_records(self.vault, self.pid)
        self.assertTrue((self.store.area / '대화/Saved.md').exists())
        self.assertIn('Saved', hub.read_text(encoding='utf-8').split('그 밖의 저장된 대화')[1])

    def test_unidentified_chat_waits_outside_folder_until_confirmed(self):
        self.relay.sync('pending', 'one', 'First question')
        note, = (self.store.area / '대화').glob('*.md')
        with note.open('a', encoding='utf-8') as f:
            f.write('my own note')
        self.selected.save_list(self.project, [dict(url=self.url, title='Real chat')])
        self.assertFalse(note.exists())
        self.relay.sync('another', 'one', 'Another question')
        self.assertFalse(list((self.store.area / '대화').glob('*.md')))
        self.observe('Real chat', 'First question')
        target, = (self.store.area / '대화').glob('*.md')
        self.assertEqual(target.name, 'Real chat.md')
        self.assertIn('my own note', target.read_text(encoding='utf-8'))
        self.assertEqual(len(list((self.store.area / '연결 대기').glob('*.md'))), 1)
