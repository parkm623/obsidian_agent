from hashlib import sha256

from obsidian_agent.claude_title_watch import SelectedChats
from obsidian_agent.conversation_access import list_conversations, read_conversation
from obsidian_agent.history_import import import_history
from obsidian_agent.mcp_chat import McpChat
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
