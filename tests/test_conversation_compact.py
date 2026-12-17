"""Read-only conversation views, including source chats before explicit joins."""
import os
from unittest.mock import patch

from obsidian_agent import conversation_access as access
from obsidian_agent.message_origin import SUGGESTION_PREFIX
from obsidian_agent.record_context import build_context
from obsidian_agent.record_io import encoded
from obsidian_agent.record_views import project_records
from tests.record_helpers import RecordCase


SUMMARY = {'title', 'service', 'message_count', 'last_received_at', 'pending_pair_count', 'missing_bodies'}


class CompactConversationTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))

    def add(self, session, text, *, title='같은 제목', turn='turn'):
        source = self.source(turn)
        source.update(session_id=session, conversation_title=title)
        source['messages'][0]['text'] = text
        return self.store.append(encoded(source), source)

    def test_compact_preserves_full_order_latest_counts_and_cursor_pages(self):
        first = self.add('a', 'old')
        project_records(self.vault, self.pid)
        self.add('b', '')
        self.add('a', '변경\r\n' * 220)
        self.add('a', '', turn='missing')
        self.add('auto', SUGGESTION_PREFIX + 'generated')
        # The saved views file predates the new receipts.
        full = access.list_conversations(self.vault, self.pid)
        self.assertEqual(full, access.list_conversations(self.vault, self.pid, view='full'))
        self.assertEqual(len(full), 2)
        self.assertIn(first['record_id'], full[0]['records'])
        self.assertEqual([(c['message_count'], c['missing_bodies']) for c in full], [(2, 1), (1, 1)])
        small = access.list_conversations(self.vault, self.pid, view='compact')
        self.assertEqual(small, [{k: c[k] for k in SUMMARY | {'conversation_id'}} for c in full])
        cid = full[0]['conversation_id']
        cursor = None
        texts = []
        while True:
            page = access.read_conversation(self.vault, self.pid, cid, cursor, 512)
            compact = access.read_conversation(self.vault, self.pid, cid, cursor, 512, view='compact')
            self.assertEqual(page['conversation'], full[0])
            self.assertEqual(compact, dict(page, conversation=small[0]))
            texts.extend(m['text'] for m in compact['messages'])
            cursor = compact['next_cursor']
            if not cursor:
                break
        self.assertEqual(''.join(texts), '변경\r\n' * 220)

    def test_lightweight_lists_do_not_build_note_paths_or_record_lookup_keys(self):
        self.add('one', '원문')
        # New chats have no note path yet. Neither lookup needs to probe for
        # Markdown file collisions or create the internal session hash array.
        with patch('obsidian_agent.conversation_catalog.checked',
                   side_effect=AssertionError('unnecessary note lookup')), \
             patch('obsidian_agent.conversation_catalog.source_keys',
                   side_effect=AssertionError('unnecessary source key generation')):
            compact, = access.list_conversations(self.vault, self.pid, view='compact')
            source, = access.list_source_conversations(self.vault, self.pid)
        self.assertEqual(compact['conversation_id'], source['source_conversation_id'])

    def test_invalid_view_cannot_silently_return_full_data(self):
        self.add('a', 'q')
        cid = access.list_conversations(self.vault, self.pid)[0]['conversation_id']
        with self.assertRaises(ValueError):
            access.list_conversations(self.vault, self.pid, view='short')
        with self.assertRaises(ValueError):
            access.read_conversation(self.vault, self.pid, cid, view='short')

    def test_source_ids_survive_link_rename_and_more_turns(self):
        self.add('one', 'q1')
        self.add('two', 'q2')
        self.add('hidden', SUGGESTION_PREFIX + 'automatic')
        sources = access.list_source_conversations(self.vault, self.pid)
        self.assertEqual(len(sources), 2)
        self.assertEqual(set(sources[0]), SUMMARY | {'source_conversation_id'})
        child, parent = [c['source_conversation_id'] for c in sources]
        self.assertNotEqual(child, parent)
        access.link_continuation(self.vault, self.pid, child, parent)
        self.add('two', 'q3', title='renamed', turn='next')
        merged, = access.list_conversations(self.vault, self.pid)
        self.assertEqual(merged['continuation_ids'], [child])
        self.assertEqual(merged['message_count'], 3)
        items = access.list_source_conversations(self.vault, self.pid)
        self.assertEqual([(c['source_conversation_id'], c['title'], c['message_count']) for c in items],
                         [(child, 'renamed', 2), (parent, '같은 제목', 1)])

    def test_read_paths_do_not_render_markdown(self):
        self.add('one', '원문')
        with patch('obsidian_agent.conversation_view.display_text',
                   side_effect=AssertionError('rendered Markdown during lookup')):
            chat, = access.list_conversations(self.vault, self.pid)
            page = access.read_conversation(self.vault, self.pid, chat['conversation_id'])
            self.assertEqual(page['messages'][0]['text'], '원문')
            self.assertIn('원문', build_context(self.vault, self.pid)['text'])
            source, = access.list_source_conversations(self.vault, self.pid)
            self.assertEqual(source['message_count'], 1)

    def test_all_lookup_modes_reject_damaged_raw_even_when_views_exist(self):
        row = self.add('one', '원문')
        project_records(self.vault, self.pid)
        chat, = access.list_conversations(self.vault, self.pid)
        (self.vault / row['raw_path']).write_bytes(b'damaged')
        for lookup, args in ((access.list_conversations, ()), (access.list_source_conversations, ()),
                             (access.read_conversation, (chat['conversation_id'],))):
            with self.subTest(lookup=lookup.__name__), self.assertRaisesRegex(ValueError, 'Raw integrity'):
                lookup(self.vault, self.pid, *args)
        with self.assertRaisesRegex(ValueError, 'Raw integrity'):
            access.list_conversations(self.vault, self.pid, view='compact')

    def test_damaged_receipt_is_not_hidden_by_a_saved_catalog(self):
        row = self.add('one', 'original')
        project_records(self.vault, self.pid)
        row['source']['messages'][0]['text'] = 'changed'
        (self.store.root / 'receipts' / (row['record_id'] + '.json')).write_bytes(encoded(row))
        with self.assertRaisesRegex(ValueError, 'Receipt integrity'):
            access.list_conversations(self.vault, self.pid, view='compact')
