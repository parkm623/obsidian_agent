"""Group reads must stay within the selected original chats, including on later pages."""
import os
from unittest.mock import patch

from obsidian_agent.conversation_access import link_continuation, list_source_conversations
from obsidian_agent.conversation_catalog import conversation_key
from obsidian_agent.message_origin import SUGGESTION_PREFIX
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_io import encoded
from obsidian_agent.record_store import RecordStore
from obsidian_agent.search_scope import list_group_conversations, read_group_conversation
from tests.record_helpers import RecordCase


class SearchScopeTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))
        self.pid = self.reg['project_id']
        self.groups = ProjectGroups(self.vault)

    def add(self, session, text, *, store=None, title='같은 제목', turn='one', role='user', **metadata):
        source = self.source(turn)
        source.update(session_id=session, conversation_title=title, **metadata)
        source['messages'][0].update(message_id=f'{role}:{turn}', text=text, role=role)
        (store or self.store).append(encoded(source), source)
        return conversation_key(source)

    def other_project(self):
        folder = self.root / 'other'
        folder.mkdir()
        reg = self.registry.register(str(folder), 'other', ['codex'])
        return RecordStore(self.vault, reg['project_id'])

    def selected(self, *ids):
        return dict(project_id=self.pid, mode='selected', source_conversation_ids=list(ids))

    def test_child_only_stays_isolated_when_another_sibling_is_linked(self):
        parent = self.add('parent', 'PARENT_BODY', title='PARENT_TITLE')
        child = self.add('child', '선택한 내용', title='original')
        sibling = self.add('sibling', 'SIBLING_BODY', title='SIBLING_TITLE')
        link_continuation(self.vault, self.pid, child, parent)
        group = self.groups.create('일부', [self.selected(child)])
        gid = group['group_id']
        link_continuation(self.vault, self.pid, sibling, parent)
        self.add('child', '새 발화', title='renamed', turn='two')

        result = list_group_conversations(self.vault, group_id=gid)
        self.assertEqual(result['revision'], group['revision'])
        entry, = result['conversations']
        self.assertEqual((entry['source_conversation_id'], entry['title'], entry['message_count']),
                         (child, 'renamed', 2))
        page = read_group_conversation(self.vault, gid, self.pid, child)
        self.assertEqual([m['text'] for m in page['messages']], ['선택한 내용', '새 발화'])
        self.assertIsNone(page['next_cursor'])
        for marker in ('PARENT_TITLE', 'SIBLING_TITLE', 'PARENT_BODY', 'SIBLING_BODY'):
            self.assertNotIn(marker, str((result, page)))
        for cid in (parent, sibling):
            with self.assertRaises(ValueError):
                read_group_conversation(self.vault, gid, self.pid, cid)

    def test_overlapping_groups_have_distinct_membership_and_explicit_default(self):
        old = self.add('old', '원래 채팅')
        selected = self.groups.create('선택', [self.selected(old)])
        whole = self.groups.create('전체', [dict(project_id=self.pid, mode='all')])
        new = self.add('new', '새 채팅')
        self.groups.set_default(self.pid, selected['group_id'])
        result = list_group_conversations(self.vault, project_id=self.pid)
        self.assertEqual(result['group_id'], selected['group_id'])
        self.assertEqual([c['source_conversation_id'] for c in result['conversations']], [old])
        all_chats = list_group_conversations(self.vault, group_id=whole['group_id'])
        self.assertCountEqual([c['source_conversation_id'] for c in all_chats['conversations']], [old, new])
        with self.assertRaises(ValueError):
            read_group_conversation(self.vault, selected['group_id'], self.pid, new)
        with self.assertRaises(ValueError):
            list_group_conversations(self.vault, group_id=whole['group_id'], project_id=self.pid)
        self.groups.set_default(self.pid, None)
        with self.assertRaises(ValueError):
            list_group_conversations(self.vault, project_id=self.pid)

    def test_cursor_binds_group_project_and_chat_even_for_identical_titles_and_ids(self):
        other = self.other_project()
        body = '원문\r\n🧪' * 150
        first = self.add('shared', body)
        second = self.add('second', 'x' * 900)
        same_id = self.add('shared', 'y' * 900, store=other)
        self.assertEqual(first, same_id)
        members = [self.selected(first, second), dict(project_id=other.project_id, mode='all')]
        gid = self.groups.create('A', members)['group_id']
        another = self.groups.create('B', [self.selected(first)])['group_id']
        chats = list_group_conversations(self.vault, group_id=gid)['conversations']
        self.assertCountEqual([(c['project_id'], c['source_conversation_id']) for c in chats],
                              [(self.pid, first), (self.pid, second), (other.project_id, first)])
        head = read_group_conversation(self.vault, gid, self.pid, first, max_chars=512)
        cursor = head['next_cursor']
        self.assertTrue(cursor)
        tail = read_group_conversation(self.vault, gid, self.pid, first, cursor=cursor)
        self.assertEqual(''.join(m['text'] for m in head['messages'] + tail['messages']), body)
        for target in ((gid, self.pid, second), (gid, other.project_id, first),
                       (another, self.pid, first), (another, other.project_id, first)):
            with self.subTest(target=target), self.assertRaises(ValueError):
                read_group_conversation(self.vault, *target, cursor=cursor)
        with self.assertRaises(ValueError):
            read_group_conversation(self.vault, gid, self.pid, first, cursor='1:0:512')
        with self.assertRaises(ValueError):
            read_group_conversation(self.vault, another, other.project_id, same_id)

    def test_cursor_does_not_splice_a_revised_message_into_an_older_page(self):
        cid = self.add('ongoing', 'A' * 800)
        gid = self.groups.create('선택', [self.selected(cid)])['group_id']
        args = self.vault, gid, self.pid, cid
        first = read_group_conversation(*args, max_chars=512)
        self.assertEqual(first['messages'][0]['text'], 'A' * 512)
        self.assertTrue(first['next_cursor'])
        self.add('ongoing', 'B' * 800)
        with self.assertRaises(ValueError):
            read_group_conversation(*args, cursor=first['next_cursor'])
        self.assertEqual(read_group_conversation(*args)['messages'][0]['text'], 'B' * 800)

    def test_removing_a_chat_then_deleting_the_group_invalidates_prior_cursors(self):
        a = self.add('a', 'A' * 800)
        b = self.add('b', 'B' * 800)
        group = self.groups.create('선택', [self.selected(a, b)])
        gid = group['group_id']
        cursor = read_group_conversation(self.vault, gid, self.pid, a, max_chars=512)['next_cursor']
        self.assertTrue(cursor)
        prior = read_group_conversation(self.vault, gid, self.pid, b, max_chars=512)['next_cursor']
        self.assertTrue(prior)
        group = self.groups.remove_member(gid, self.pid, group['revision'], source_conversation_ids=[a])
        with self.assertRaises(ValueError):
            read_group_conversation(self.vault, gid, self.pid, a, cursor=cursor)
        with self.assertRaises(ValueError):
            read_group_conversation(self.vault, gid, self.pid, b, cursor=prior)
        cursor = read_group_conversation(self.vault, gid, self.pid, b, max_chars=512)['next_cursor']
        self.assertTrue(cursor)
        self.groups.delete(gid, group['revision'])
        with self.assertRaises(ValueError):
            read_group_conversation(self.vault, gid, self.pid, b, cursor=cursor)
        self.assertEqual(len(list_source_conversations(self.vault, self.pid)), 2)

    def test_stopped_member_is_omitted_and_cannot_continue_an_old_page(self):
        other = self.other_project()
        stopped = self.add('stop', '사라질 내용' * 150, title='STOPPED_TITLE')
        self.add('active', '계속 조회', store=other)
        group = self.groups.create('연결', [self.selected(stopped), dict(project_id=other.project_id, mode='all')])
        gid = group['group_id']
        cursor = read_group_conversation(self.vault, gid, self.pid, stopped, max_chars=512)['next_cursor']
        self.assertTrue(cursor)
        self.registry.set_enabled(self.pid, False, self.reg['revision'])
        result = list_group_conversations(self.vault, group_id=gid)
        self.assertTrue(result['warnings'])
        self.assertNotIn('STOPPED_TITLE', str(result))
        self.assertEqual([c['project_id'] for c in result['conversations']], [other.project_id])
        with self.assertRaises(ValueError):
            read_group_conversation(self.vault, gid, self.pid, stopped, cursor=cursor)

    def test_only_latest_visible_messages_and_no_app_generated_turns(self):
        cid = self.add('mixed', 'OLD_BODY')
        self.add('mixed', '현재 본문')
        self.add('mixed', SUGGESTION_PREFIX + 'AUTO_ONLY', turn='auto')
        self.add('mixed', 'AUTO_REPLY', turn='auto', event_name='Stop', role='assistant')
        self.add('hidden', SUGGESTION_PREFIX + 'AUTO_ONLY', title='AUTO_TITLE')
        gid = self.groups.create('전체', [dict(project_id=self.pid, mode='all')])['group_id']
        entry, = list_group_conversations(self.vault, group_id=gid)['conversations']
        self.assertEqual((entry['source_conversation_id'], entry['message_count']), (cid, 1))
        page = read_group_conversation(self.vault, gid, self.pid, cid)
        self.assertEqual([m['text'] for m in page['messages']], ['현재 본문'])

    def test_legacy_mixed_history_is_withheld_even_if_the_chat_is_selected(self):
        url = 'https://claude.ai/chat/11111111-1111-4111-8111-111111111111'
        history = dict(kind='history_import', client='claude-history', conversation_url=url,
                       event_name='HistoricalText', role='source')
        cid = self.add(url, '공개 원문', **history)
        self.add(url, '<system-reminder>WITHHELD</system-reminder>', turn='old', title='WITHHELD', **history)
        gid = self.groups.create('선택', [self.selected(cid)])['group_id']
        listing = list_group_conversations(self.vault, group_id=gid)
        self.assertNotIn('WITHHELD', str(listing))
        self.assertEqual(listing['conversations'][0]['message_count'], 1)
        page = read_group_conversation(self.vault, gid, self.pid, cid)
        self.assertEqual([m['text'] for m in page['messages']], ['공개 원문'])
        self.assertNotIn('WITHHELD', str(page))

    def test_pending_pair_only_in_selected_chat_and_not_duplicated_after_original_arrives(self):
        sid = '11111111-1111-4111-8111-111111111111'
        source = dict(client='chatgpt', service='chatgpt', session_id=sid, conversation_title='Chat',
                      conversation_url='https://chatgpt.com/c/' + sid)
        pair = dict(question='질문', answer='답변', question_id='q', answer_id='a')
        excerpt = dict(source, kind='conversation_metadata', event_name='VisibleChatExcerpt',
                       coverage=['continuity_unverified'], messages=[], excerpt_date='2026-11-27', pairs=[pair])
        self.store.append(encoded(excerpt), excerpt)
        cid = conversation_key(excerpt)
        gid = self.groups.create('발췌', [self.selected(cid)])['group_id']
        chat, = list_group_conversations(self.vault, group_id=gid)['conversations']
        self.assertEqual(chat['pending_pair_count'], 1)
        pending = read_group_conversation(self.vault, gid, self.pid, cid)
        self.assertEqual([(m['phase'], m['text']) for m in pending['messages']],
                         [('VisibleChatExcerpt', '질문'), ('VisibleChatExcerpt', '답변')])
        actual = dict(source, kind='import', event_name='DailyVisibleDialogue', coverage=['visible_dialogue_only'],
                      messages=[dict(message_id='q', role='user', text='질문', pointer='/messages/0/text'),
                                dict(message_id='a', role='assistant', text='답변', pointer='/messages/1/text')])
        self.store.append(encoded(actual), actual)
        chat, = list_group_conversations(self.vault, group_id=gid)['conversations']
        self.assertEqual(chat['pending_pair_count'], 0)
        page = read_group_conversation(self.vault, gid, self.pid, cid)
        self.assertEqual([(m['phase'], m['text']) for m in page['messages']],
                         [('DailyVisibleDialogue', '질문'), ('DailyVisibleDialogue', '답변')])

    def test_late_url_cannot_silently_expand_a_selection_to_another_chat(self):
        url = 'https://claude.ai/chat/11111111-1111-4111-8111-111111111111'
        relay = dict(kind='model_relay', client='mcp-chat', service='claude')
        cid = self.add('chosen', '선택', **relay)
        self.add('outside', 'OUTSIDE_BODY', title='OUTSIDE_TITLE', conversation_url=url, **relay)
        gid = self.groups.create('선택', [self.selected(cid)])['group_id']
        # A late URL joins two previously distinct source chats while keeping the first ID.
        metadata = dict(relay, kind='conversation_metadata', event_name='ObservedTitle', messages=[],
                        session_id='chosen', conversation_title='renamed', conversation_url=url, coverage=[])
        self.store.append(encoded(metadata), metadata)
        merged, = list_source_conversations(self.vault, self.pid)
        self.assertEqual((merged['source_conversation_id'], merged['message_count']), (cid, 2))
        result = list_group_conversations(self.vault, group_id=gid)
        self.assertEqual(result['conversations'], [])
        self.assertTrue(result['warnings'])
        self.assertNotIn('OUTSIDE_TITLE', str(result))
        with self.assertRaises(ValueError):
            read_group_conversation(self.vault, gid, self.pid, cid)

        # Repeating the old ID while changing a different member is not consent
        # to include the newly joined sources.
        other = self.other_project()
        before = self.groups.get(gid)
        members = [self.selected(cid), dict(project_id=other.project_id, mode='all')]
        with self.assertRaises(ValueError):
            self.groups.update(gid, before['revision'], members=members)
        with self.assertRaises(ValueError):
            self.groups.add_member(gid, self.pid, 'selected', before['revision'], [cid])
        self.assertEqual(self.groups.get(gid), before)
        self.assertFalse(list_group_conversations(self.vault, group_id=gid)['conversations'])

        removed = self.groups.remove_member(gid, self.pid, before['revision'], [cid])
        self.groups.add_member(gid, self.pid, 'selected', removed['revision'], [cid])
        fresh = read_group_conversation(self.vault, gid, self.pid, cid)
        self.assertEqual([m['text'] for m in fresh['messages']], ['선택', 'OUTSIDE_BODY'])
