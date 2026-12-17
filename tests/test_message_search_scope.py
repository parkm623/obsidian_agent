"""Group search and hit expansion must agree on membership and visible source text."""
import os
from unittest.mock import patch

from obsidian_agent.conversation_access import link_continuation
from obsidian_agent.conversation_catalog import conversation_key
from obsidian_agent.message_origin import SUGGESTION_PREFIX
from obsidian_agent.message_search import read_group_message_context, search_group_messages
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_io import encoded
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from tests.record_helpers import RecordCase


class MessageSearchScopeTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))
        self.pid = self.reg['project_id']
        self.groups = ProjectGroups(self.vault)
        self.whole = dict(project_id=self.pid, mode='all')

    def add(self, session, text, turn='one', *, store=None, role='user', title='동일한 제목', **metadata):
        source = dict(self.source(turn), session_id=session, conversation_title=title, **metadata)
        source['messages'][0].update(message_id=f'{role}:{turn}', role=role, text=text)
        (store or self.store).append(encoded(source), source)
        return conversation_key(source)

    def selected(self, *ids):
        return dict(project_id=self.pid, mode='selected', source_conversation_ids=list(ids))

    def other_project(self):
        folder = self.root / 'second'
        folder.mkdir()
        reg = self.registry.register(str(folder), 'second', ['codex'])
        return RecordStore(self.vault, reg['project_id'])

    def context(self, gid, hit):
        return read_group_message_context(self.vault, gid, hit['project_id'],
                                          hit['source_conversation_id'], hit['hit_id'])

    def assert_expired(self, page):
        self.assertTrue(page['next_cursor'])
        with self.assertRaises(ValueError):
            search_group_messages(self.vault, 'needle', group_id=page['group_id'],
                                  limit=1, cursor=page['next_cursor'])
        with self.assertRaises(ValueError):
            self.context(page['group_id'], page['results'][0])

    def test_default_group_search_and_context_do_not_follow_note_links(self):
        parent = self.add('parent', 'needle PARENT', title='PARENT_TITLE')
        child = self.add('child', '앞 발화')
        self.add('child', 'needle needle', 'two')
        sibling = self.add('sibling', 'needle SIBLING')
        self.add('child', '뒤 발화', 'three')
        link_continuation(self.vault, self.pid, child, parent)
        link_continuation(self.vault, self.pid, sibling, parent)
        selected = self.groups.create('선택', [self.selected(child)])
        whole = self.groups.create('전체', [self.whole])
        with self.assertRaises(ValueError):
            search_group_messages(self.vault, 'needle', project_id=self.pid)
        self.groups.set_default(self.pid, selected['group_id'])
        page = search_group_messages(self.vault, 'needle', project_id=self.pid)
        self.assertEqual((page['group_id'], page['revision']), (selected['group_id'], selected['revision']))
        hit, = page['results']
        self.assertEqual(hit['source_conversation_id'], child)
        self.assertIsNone(page['next_cursor'])
        context = self.context(page['group_id'], hit)
        self.assertEqual(context['match_index'], 1)
        self.assertEqual([m['text'] for m in context['messages']], ['앞 발화', 'needle needle', '뒤 발화'])
        for marker in ('PARENT', 'SIBLING'):
            self.assertNotIn(marker, str((page, context)))
        # Even when all three chats are in scope, a hit has one source chat.
        all_hits = search_group_messages(self.vault, 'needle', group_id=whole['group_id'])['results']
        self.assertCountEqual([h['source_conversation_id'] for h in all_hits], [parent, child, sibling])
        shared = next(h for h in all_hits if h['source_conversation_id'] == child)
        expanded = self.context(whole['group_id'], shared)
        self.assertEqual([m['text'] for m in expanded['messages']], ['앞 발화', 'needle needle', '뒤 발화'])
        with self.assertRaises(ValueError):
            self.context(whole['group_id'], dict(shared, source_conversation_id=sibling))

    def test_same_receipt_in_two_projects_keeps_separate_hits_and_context(self):
        other = self.other_project()
        for store in (self.store, other):
            self.add('same', store.project_id, 'prior', store=store)
            self.add('same', 'needle', store=store)
        group = self.groups.create('둘 다', [self.whole, dict(project_id=other.project_id, mode='all')])
        gid = group['group_id']
        hits = search_group_messages(self.vault, 'needle', group_id=gid)['results']
        self.assertCountEqual([h['project_id'] for h in hits], [self.pid, other.project_id])
        for field in ('source_conversation_id', 'record_id', 'message_id'):
            self.assertEqual(hits[0][field], hits[1][field])
        for hit in hits:
            context = self.context(gid, hit)
            self.assertEqual([m['text'] for m in context['messages']], [hit['project_id'], 'needle'])
        with self.assertRaises(ValueError):
            self.context(gid, dict(hits[0], project_id=hits[1]['project_id']))

    def test_query_and_group_bound_cursor_and_hit_expire_on_revision_change(self):
        self.add('chat', 'needle first')
        self.add('chat', 'needle second', 'two')
        group = self.groups.create('A', [self.whole])
        gid = group['group_id']
        other = self.groups.create('B', [self.whole])['group_id']
        page = search_group_messages(self.vault, 'needle', group_id=gid, limit=1)
        hit, = page['results']
        self.assertIn('second', hit['snippet'])
        self.assertTrue(page['next_cursor'])
        for query, target in (('need', gid), ('needle', other)):
            with self.subTest(query=query, target=target), self.assertRaises(ValueError):
                search_group_messages(self.vault, query, group_id=target, limit=1, cursor=page['next_cursor'])
        with self.assertRaises(ValueError):
            self.context(other, hit)
        self.groups.update(gid, group['revision'], name='변경')
        self.assert_expired(page)

    def test_removed_selection_cannot_expand_a_cached_hit(self):
        keep = self.add('keep', 'needle kept')
        removed = self.add('removed', 'needle REMOVED')
        group = self.groups.create('일부', [self.selected(keep, removed)])
        gid = group['group_id']
        page = search_group_messages(self.vault, 'needle', group_id=gid, limit=1)
        self.assertEqual(page['results'][0]['source_conversation_id'], removed)
        self.groups.remove_member(gid, self.pid, group['revision'], [removed])
        self.assert_expired(page)
        fresh = search_group_messages(self.vault, 'needle', group_id=gid)
        self.assertEqual([h['source_conversation_id'] for h in fresh['results']], [keep])
        self.assertNotIn('REMOVED', str(fresh))

    def test_revocation_during_source_verification_discards_inflight_results(self):
        self.add('chat', 'needle')
        original = RecordStore.verified_rows
        for operation in ('search', 'context'):
            group = self.groups.create(operation, [self.whole])
            gid = group['group_id']
            hit, = search_group_messages(self.vault, 'needle', group_id=gid)['results']

            def revoke_after_read(store):
                rows = original(store)
                self.groups.remove_member(gid, self.pid, group['revision'])
                return rows

            with self.subTest(operation=operation), patch.object(RecordStore, 'verified_rows', revoke_after_read):
                with self.assertRaises(ValueError):
                    if operation == 'search':
                        search_group_messages(self.vault, 'needle', group_id=gid)
                    else:
                        self.context(gid, hit)
                self.assertEqual(self.groups.get(gid)['members'], [])

    def test_late_url_merge_suspends_old_hits_until_sources_are_reselected(self):
        url = 'https://claude.ai/chat/11111111-1111-4111-8111-111111111111'
        relay = dict(kind='model_relay', client='mcp-chat', service='claude')
        chosen = self.add('chosen', 'needle selected', **relay)
        self.add('outside', 'needle OUTSIDE_BODY', title='OUTSIDE_TITLE', conversation_url=url, **relay)
        gid = self.groups.create('선택', [self.selected(chosen)])['group_id']
        hit, = search_group_messages(self.vault, 'needle', group_id=gid)['results']
        metadata = dict(relay, kind='conversation_metadata', event_name='ObservedTitle', messages=[],
                        session_id='chosen', conversation_title='renamed', conversation_url=url, coverage=[])
        self.store.append(encoded(metadata), metadata)
        fresh = search_group_messages(self.vault, 'needle', group_id=gid)
        self.assertEqual(fresh['results'], [])
        self.assertTrue(fresh['warnings'])
        self.assertNotIn('OUTSIDE_', str(fresh))
        with self.assertRaises(ValueError):
            self.context(gid, hit)

    def test_project_stop_invalidates_pagination_and_leaves_other_projects_searchable(self):
        other = self.other_project()
        self.add('other', 'needle active', store=other)
        self.add('mine', 'needle STOPPED_BODY', title='STOPPED_TITLE')
        gid = self.groups.create('업무', [self.whole, dict(project_id=other.project_id, mode='all')])['group_id']
        page = search_group_messages(self.vault, 'needle', group_id=gid, limit=1)
        self.assertEqual(page['results'][0]['project_id'], self.pid)
        self.registry.set_enabled(self.pid, False, self.reg['revision'])
        self.assert_expired(page)
        fresh = search_group_messages(self.vault, 'needle', group_id=gid)
        self.assertTrue(fresh['warnings'])
        self.assertEqual([h['project_id'] for h in fresh['results']], [other.project_id])
        self.assertNotIn('STOPPED_BODY', str(fresh))
        self.assertNotIn('STOPPED_TITLE', str(fresh))

    def test_corrected_generated_and_mixed_history_text_absent_from_hits_and_neighbors(self):
        self.add('code', 'needle PRIVATE_OLD')
        gid = self.groups.create('업무', [self.whole])['group_id']
        stale, = search_group_messages(self.vault, 'needle', group_id=gid)['results']
        self.add('code', 'needle latest')
        self.add('code', SUGGESTION_PREFIX + 'needle PRIVATE_AUTO', 'auto')
        self.add('code', 'needle PRIVATE_REPLY', 'auto', role='assistant', event_name='Stop')
        url = 'https://claude.ai/chat/11111111-1111-4111-8111-111111111111'
        history = dict(kind='history_import', client='claude-history', conversation_url=url,
                       event_name='HistoricalText', role='source')
        self.add(url, 'needle visible', **history)
        self.add(url, '<system-reminder>needle PRIVATE_BLOCK</system-reminder>', 'old',
                 title='PRIVATE_TITLE', **history)
        with self.assertRaises(ValueError):
            self.context(gid, stale)
        page = search_group_messages(self.vault, 'needle', group_id=gid)
        self.assertNotIn('PRIVATE_', str(page))
        self.assertEqual(len(page['results']), 2)
        for hit in page['results']:
            context = self.context(gid, hit)
            self.assertNotIn('PRIVATE_', str(context))
            message, = context['messages']
            self.assertIn(message['text'], ('needle latest', 'needle visible'))
            self.assertEqual((message['record_id'], message['message_id']), (hit['record_id'], hit['message_id']))

    def test_hidden_titles_cannot_return_through_latest_metadata_or_saved_note_titles(self):
        self.add('code', 'needle code', title='visible')
        self.add('code', SUGGESTION_PREFIX + 'auto', 'auto', title='PRIVATE_AUTO')
        url = 'https://claude.ai/chat/11111111-1111-4111-8111-111111111111'
        history = dict(kind='history_import', client='claude-history', conversation_url=url,
                       event_name='HistoricalText', role='source')
        self.add(url, 'needle history', title=None, **history)
        self.add(url, '<system-reminder>hidden</system-reminder>', 'old', title='PRIVATE_HISTORY', **history)
        # The second projection can cache the generated note's service title in views.json.
        for _ in range(2):
            project_records(self.vault, self.pid)
        gid = self.groups.create('전체', [self.whole])['group_id']
        hits = search_group_messages(self.vault, 'needle', group_id=gid)['results']
        self.assertEqual(len(hits), 2)
        for hit in hits:
            with self.subTest(snippet=hit['snippet']):
                context = self.context(gid, hit)
                self.assertNotIn('PRIVATE_', str((hit.get('title'), context.get('title'))))

    def test_pending_pair_is_replaced_by_its_captured_original_exactly_once(self):
        sid = '11111111-1111-4111-8111-111111111111'
        source = dict(client='chatgpt', service='chatgpt', session_id=sid, conversation_title='Chat',
                      conversation_url='https://chatgpt.com/c/' + sid)
        pair = dict(question='질문', answer='needle 답변', question_id='q', answer_id='a')
        excerpt = dict(source, kind='conversation_metadata', event_name='VisibleChatExcerpt',
                       coverage=['continuity_unverified'], messages=[], excerpt_date='2026-11-27', pairs=[pair])
        self.store.append(encoded(excerpt), excerpt)
        gid = self.groups.create('발췌', [self.selected(conversation_key(excerpt))])['group_id']
        pending, = search_group_messages(self.vault, 'needle', group_id=gid)['results']
        self.assertEqual(pending['verification_status'], 'pending')
        context = self.context(gid, pending)
        self.assertEqual(context['messages'][context['match_index']]['text'], pair['answer'])
        actual = dict(source, kind='import', event_name='DailyVisibleDialogue', coverage=['visible_dialogue_only'],
                      messages=[dict(message_id='q', role='user', text='질문', pointer='/messages/0/text'),
                                dict(message_id='a', role='assistant', text='needle 답변', pointer='/messages/1/text')])
        row = self.store.append(encoded(actual), actual)
        hit, = search_group_messages(self.vault, 'needle', group_id=gid)['results']
        self.assertEqual((hit['verification_status'], hit['record_id'], hit['message_id']),
                         ('captured', row['record_id'], 'a'))
        self.assertEqual([m['text'] for m in self.context(gid, hit)['messages']], ['질문', 'needle 답변'])
        with self.assertRaises(ValueError):
            self.context(gid, pending)
