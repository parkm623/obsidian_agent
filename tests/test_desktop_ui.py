"""Read-only observation classification; fixtures are synthetic examples with fictitious IDs."""
import importlib.util
from pathlib import Path
import re
import unittest

FIXTURES = Path(__file__).parent / 'fixtures' / 'desktop_ui'
PROJECT = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
CHAT = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
OTHER = '11111111-1111-4111-8111-111111111111'


class DesktopUiTests(unittest.TestCase):
    def observer(self):
        self.assertIsNotNone(importlib.util.find_spec('obsidian_agent.desktop_ui'),
                             'Read-only desktop observation classifier is missing')
        from obsidian_agent.desktop_ui import DesktopUiObserver
        return DesktopUiObserver({PROJECT})

    def fixture(self, name):
        return (FIXTURES / (name + '.txt')).read_text(encoding='utf-8')

    def test_streaming_then_settled_is_observation_not_backup_or_proven_finality(self):
        observer = self.observer()
        first = observer.observe(self.fixture('streaming'))
        self.assertEqual(first['state'], 'streaming_observed')
        last = observer.observe(self.fixture('completed'))
        self.assertEqual(last['state'], 'settled_observed')
        self.assertEqual(last['event'], 'streaming_to_settled')
        self.assertEqual(last['conversation_id'], CHAT)
        self.assertEqual(last['message_count'], 6)
        self.assertFalse(last['original_text_available'])
        self.assertFalse(last['safe_to_auto_archive'])
        self.assertFalse(last['freshness_verified'])

    def test_unselected_or_missing_project_clears_previous_transition(self):
        observer = self.observer()
        observer.observe(self.fixture('streaming'))
        for tree in [self.fixture('completed').replace(PROJECT, OTHER),
                     '\n'.join(x for x in self.fixture('completed').splitlines() if ' 링크 ' not in x)]:
            self.assertNotEqual(observer.observe(tree)['state'], 'settled_observed')
        self.assertEqual(observer.observe(self.fixture('completed'))['event'], 'conversation_observed')

    def test_virtualized_missing_or_conflicting_message_positions_are_unknown(self):
        tree = self.fixture('completed')
        for damaged in [tree.replace('6개 메시지 중 2번째', '6개 메시지 중 1번째'),
                        tree.replace('6개 메시지 중 6번째', '7개 메시지 중 6번째'),
                        tree.replace('6개 메시지 중 6번째', 'message outside supported locale')]:
            with self.subTest(damaged=damaged[-100:]):
                self.assertEqual(self.observer().observe(damaged)['state'], 'unknown')

    def test_missing_terminal_assistant_actions_cannot_mean_complete(self):
        tree = self.fixture('completed').replace('단추 소리 내어 읽기', '단추 기타')
        self.assertEqual(self.observer().observe(tree)['state'], 'unknown')

    def test_display_text_cannot_supply_structural_streaming_signal(self):
        tree = self.fixture('completed').replace('텍스트 PASSIVE-END-D71C',
                                                '텍스트 문서 현재 스트리밍 중인 메시지')
        self.assertEqual(self.observer().observe(tree)['state'], 'settled_observed')

    def test_node_renumbering_and_toolbar_clock_do_not_create_revision(self):
        observer = self.observer()
        first = observer.observe(self.fixture('completed'))
        tree = re.sub(r'(?m)^(\s*)\d+ ', r'\g<1>999 ', self.fixture('completed'))
        tree = tree.replace('텍스트 지금', '텍스트 2분 전')
        same = observer.observe(tree)
        self.assertEqual(same['event'], 'unchanged')
        self.assertEqual(first['display_revision'], same['display_revision'])

    def test_changed_display_and_different_chat_are_distinct_events(self):
        observer = self.observer()
        observer.observe(self.fixture('completed'))
        changed = self.fixture('completed').replace('텍스트 PASSIVE-END-D71C', '텍스트 changed')
        self.assertEqual(observer.observe(changed)['event'], 'display_changed')
        self.assertEqual(observer.observe(changed.replace(CHAT, OTHER))['event'], 'conversation_observed')

    def test_ambiguous_root_identity_and_project_home_are_unknown(self):
        tree = self.fixture('completed')
        root = tree.splitlines()[0]
        for bad in [root.replace(CHAT, OTHER) + '\n' + tree,
                    tree.replace('/chat/' + CHAT, '/project/' + PROJECT),
                    tree.replace('https://claude.ai/chat/', 'https://claude.ai.attacker.invalid/chat/'),
                    tree.replace('피드 채팅 메시지', '알 수 없는 피드')]:
            self.assertEqual(self.observer().observe(bad)['state'], 'unknown')

    def test_navigation_target_rejects_previous_complete_conversation(self):
        observer = self.observer()
        stale = observer.observe(self.fixture('completed'), expected_conversation_id=OTHER)
        self.assertEqual(stale['state'], 'unknown')
        self.assertEqual(stale['reason'], 'navigation_target_mismatch')
        self.assertEqual(stale['event'], 'none')
        current = observer.observe(self.fixture('completed').replace(CHAT, OTHER),
                                   expected_conversation_id=OTHER)
        self.assertEqual(current['event'], 'conversation_observed')
        self.assertEqual(current['conversation_id'], OTHER)
        # An ID match does not prove current text or permit an archive write.
        self.assertFalse(current['freshness_verified'])
        self.assertFalse(current['safe_to_auto_archive'])

    def test_mismatched_navigation_does_not_create_false_completion_event(self):
        observer = self.observer()
        observer.observe(self.fixture('streaming'), expected_conversation_id=CHAT)
        observer.observe(self.fixture('completed'), expected_conversation_id=OTHER)
        result = observer.observe(self.fixture('completed'), expected_conversation_id=CHAT)
        self.assertEqual(result['event'], 'conversation_observed')

    def test_invalid_expected_identity_is_rejected_before_observation(self):
        with self.assertRaises(ValueError):
            self.observer().observe(self.fixture('completed'), expected_conversation_id='not-a-uuid')
