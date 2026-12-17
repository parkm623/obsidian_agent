"""Literal matches and bounded context in verified source order."""
import os
import sqlite3
from unittest.mock import patch

from obsidian_agent.conversation_access import list_source_conversations
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_io import encoded
from tests.record_helpers import RecordCase


class MessageSearchTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))
        from obsidian_agent import message_search
        self.api = message_search
        self.pid = self.reg['project_id']
        self.groups = ProjectGroups(self.vault)
        self.gid = self.groups.create('검색', [dict(project_id=self.pid, mode='all')])['group_id']

    def add(self, key, text, role='user'):
        source = dict(self.source(key), conversation_title='테스트')
        source['messages'][0].update(message_id=key, role=role, text=text,
                                     source_time='2026-11-01T01:02:03Z')
        return self.store.append(encoded(source), source)

    def search(self, query, **options):
        return self.api.search_group_messages(self.vault, query, group_id=self.gid, **options)

    def context(self, hit, **options):
        return self.api.read_group_message_context(self.vault, self.gid, self.pid,
                                                  hit['source_conversation_id'], hit['hit_id'], **options)

    def test_literal_unicode_punctuation_and_old_message_beyond_recent_context(self):
        body = '앞' * 2200 + '🧪 Straße\r\n업로드오류 fileContent DEMOAPI-129 403 "a" %_ .* AND (x+y):z' + '뒤' * 2000
        receipt = self.add('old', body)
        self.add('later', '최근 대화' * 1000, 'assistant')
        for query in ['업로드', '로드오', '오류', '오', '🧪', 'FILEcontent', 'demoapi-129', '403',
                      '"a"', '%_', '.*', 'AND (x+y):z', 'STRASSE', '\r\n업', ' 403 ']:
            with self.subTest(query=query):
                hit, = self.search(query)['results']
                self.assertEqual(hit['record_id'], receipt['record_id'])
                self.assertEqual(hit['source_time'], '2026-11-01T01:02:03Z')
                self.assertEqual(hit['service'], 'Codex')
                self.assertEqual(hit['verification_status'], 'captured')
                self.assertLessEqual(len(hit['snippet']), 400)
                start = hit['snippet_start']
                self.assertEqual(hit['snippet'], body[start:start + len(hit['snippet'])])
                self.assertEqual(body[hit['match_start']:hit['match_end']].casefold(), query.casefold())
                self.assertIn(query.casefold(), hit['snippet'].casefold())
                self.assertNotIn('text', hit)
        for query in ['%not%', 'file OR miss', '" OR *', '테스트', 'unknown']:
            self.assertEqual(self.search(query)['results'], [])

    def test_match_per_message_latest_first_and_stable_pages(self):
        for i in range(6):
            self.add(str(i), '키워드 키워드 ' + str(i))
        first = self.search('키워드', limit=2)
        second = self.search('키워드', limit=2, cursor=first['next_cursor'])
        third = self.search('키워드', limit=2, cursor=second['next_cursor'])
        self.assertIsNone(third['next_cursor'])
        ids = [h['message_id'] for p in [first, second, third] for h in p['results']]
        self.assertEqual(ids, list('543210'))
        self.add('new', '키워드')
        with self.assertRaises(ValueError):
            self.search('키워드', cursor=first['next_cursor'])
        self.assertEqual(self.search('키워드')['results'][0]['message_id'], 'new')

    def test_partial_casefold_expansion_is_not_an_original_substring(self):
        self.add('a', 'abß abS')
        self.add('b', 'ß')
        hit, = self.search('abs')['results']
        self.assertEqual((hit['match_start'], hit['match_end']), (4, 7))
        only, = self.search('s')['results']
        self.assertEqual((only['match_start'], only['match_end']), (6, 7))
        self.assertEqual(len(self.search('SS')['results']), 2)
        self.assertEqual(self.search('s ab')['results'], [])

    def test_balanced_context_retains_match_and_nearest_edges_on_long_messages(self):
        texts = ['outside', 'A' * 900 + '직전', 'x' * 1800 + '찾는단어' + 'y' * 1500,
                 '직후' + 'B' * 900, 'outside']
        for i, text in enumerate(texts):
            self.add(str(i), text, 'assistant' if i % 2 else 'user')
        hit, = self.search('찾는단어')['results']
        result = self.context(hit, before=1, after=1, max_chars=512)
        self.assertEqual(result['match_index'], 1)
        previous, match, following = result['messages']
        self.assertTrue(previous['text'].endswith('직전'))
        self.assertTrue(following['text'].startswith('직후'))
        self.assertIn('찾는단어', match['text'])
        self.assertLessEqual(sum(len(m['text']) for m in result['messages']), 512)
        for m in result['messages']:
            pos = m['text_offset']
            self.assertFalse(m['complete'])
            self.assertEqual(texts[int(m['message_id'])][pos:pos + len(m['text'])], m['text'])
        single = self.context(hit, before=0, after=0)
        self.assertEqual(single['match_index'], 0)
        self.assertEqual([m['text'] for m in single['messages']], [texts[2]])
        self.assertTrue(single['messages'][0]['complete'])

    def test_context_is_adjacent_even_at_edges_and_when_messages_share_a_receipt(self):
        source = self.source()
        source['messages'] = [dict(message_id=str(i), role='user' if i % 2 == 0 else 'assistant',
                                   pointer='/text', text=t) for i, t in enumerate(['처음', '답변', '', '마지막'])]
        self.store.append(encoded(source), source)
        hit, = self.search('답변')['results']
        response = self.context(hit, before=10, after=10)
        self.assertEqual(response['match_index'], 1)
        self.assertEqual([m['text'] for m in response['messages']], ['처음', '답변', '', '마지막'])
        self.assertEqual(response['messages'][2]['content_status'], 'missing_or_unknown')
        self.assertFalse(response['complete_transcript_verified'])
        last, = self.search('마지막')['results']
        self.assertEqual(len(self.context(last, before=0)['messages']), 1)

    def test_invalid_controls_and_damaged_original_rejected_even_after_a_hit(self):
        row = self.add('old', 'case sensitive?')
        hit, = self.search('case')['results']
        for query in ('', ' \t', None, 1, 'A' * 201, '\x00'):
            with self.assertRaises(ValueError):
                self.search(query)
        for options in (dict(limit=0), dict(limit=21), dict(limit=True), dict(cursor='bad')):
            with self.assertRaises(ValueError):
                self.search('case', **options)
        for options in (dict(before=-1), dict(after=11), dict(after=False), dict(max_chars=511),
                        dict(max_chars=12001)):
            with self.assertRaises(ValueError):
                self.context(hit, **options)
        with self.assertRaises(ValueError):
            self.context(dict(hit, hit_id=hit['hit_id'] + '0'))
        (self.vault / row['raw_path']).write_bytes(b'damaged')
        with self.assertRaises(ValueError):
            self.search('case')
        with self.assertRaises(ValueError):
            self.context(hit)

    def test_index_unavailable_matches_the_same_literal_search(self):
        self.add('match', 'AAxx 한글 검색어')
        with patch('obsidian_agent.message_index.sqlite3.connect',
                   side_effect=sqlite3.OperationalError('FTS5 unavailable')) as connect:
            actual = self.search('Aaxx')
            connect.assert_called_once()
        self.assertEqual(actual, self.search('Aaxx'))
        self.assertEqual(len(actual['results']), 1)

    def test_sqlite_candidate_index_reuses_only_an_unchanged_snapshot_and_stores_no_body(self):
        from obsidian_agent.message_index import MessageIndex
        index = MessageIndex()
        self.addCleanup(index.close)
        texts = ['fileContent 업로드', '대화 "403" 확인', '업로드 두 번째']
        with patch('obsidian_agent.message_index.sqlite3.connect', wraps=sqlite3.connect) as connect:
            self.assertEqual(list(index.candidates('a', texts, '두')), [0, 1, 2])
            connect.assert_not_called()
            matches = index.candidates('a', texts, '업로드')
            if index._db is None:
                self.skipTest('SQLite build without trigram support')
            self.assertEqual(matches, [0, 2])
            self.assertEqual(index.candidates('a', texts, '"403"'), [1])
            self.assertEqual(index.candidates('a', texts, 'filecontent'), [0])
            connect.assert_called_once_with(':memory:', check_same_thread=False)
            self.assertEqual(index._db.execute('SELECT body FROM messages').fetchall(), [(None,)] * 3)
            self.assertEqual(index.candidates('b', ['no matching text'], '업로드'), [])
            self.assertEqual(connect.call_count, 2)

    def test_new_source_and_membership_are_checked_even_when_index_is_warm(self):
        self.add('old', 'previous text')
        self.search('previous')
        cid = list_source_conversations(self.vault, self.pid)[0]['source_conversation_id']
        self.add('old', 'updated text')
        self.assertEqual(self.search('previous')['results'], [])
        hit, = self.search('updated')['results']
        self.assertEqual(hit['source_conversation_id'], cid)
        self.groups.remove_member(self.gid, self.pid, self.groups.get(self.gid)['revision'])
        self.assertEqual(self.search('updated')['results'], [])
        with self.assertRaises(ValueError):
            self.context(hit)

    def test_titleless_origin_proof_can_change_visible_positions_without_adding_dialogue(self):
        url = 'https://chatgpt.com/c/11111111-1111-4111-8111-111111111111'
        relay = dict(self.source(), kind='model_relay', client='mcp-chat', service='chatgpt',
                     conversation_url=url, messages=[
                         dict(message_id='q', role='user', text='question', pointer='/q'),
                         dict(message_id='a', role='assistant', text='answer', pointer='/a')])
        self.store.append(encoded(relay), relay)
        pair = dict(question_id='nq', answer_id='na', question='pending', answer='pending excerpt')
        excerpt = dict(relay, kind='conversation_metadata', event_name='VisibleChatExcerpt',
                       messages=[], conversation_title='chat', excerpt_date='2026-11-27', pairs=[pair])
        self.store.append(encoded(excerpt), excerpt)
        old, = self.search('answer')['results']
        self.assertEqual(len(self.search('pending')['results']), 2)
        proof = dict(relay, kind='conversation_metadata', event_name='VerifiedChatOrigin', messages=[],
                     verified_messages=[dict(role=m['role'], relay_id=m['message_id'], native_id='n' + m['message_id'])
                                        for m in relay['messages']])
        self.store.append(encoded(proof), proof)
        self.assertEqual(self.search('pending')['results'], [])
        self.assertEqual(len(self.search('answer')['results']), 1)
        with self.assertRaises(ValueError):
            self.context(old)
