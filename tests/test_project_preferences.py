"""Per-project switches at hook, daily reader, relay and desktop boundaries."""
import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from obsidian_agent.capture_note import refresh_capture_note
from obsidian_agent.capture_status import get_capture_status
from obsidian_agent.capture_verify import verify_chat_capture
from obsidian_agent.claude_title_watch import SelectedChats
from obsidian_agent.config import load_settings
from obsidian_agent.conversation_titles import observe_claude_title
from obsidian_agent.daily_chat import (
    _state, catch_up_dialogue, enqueue, flush, import_dialogue, policy_path, read_note_context, select_source,
)
from obsidian_agent.desktop_chat import DesktopChat
from obsidian_agent.desktop_relay import issue, require_session
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.message_search import search_group_messages
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.project_note import NOTE, refresh_project_note
from obsidian_agent.project_session import identify
from obsidian_agent.record_hooks import RecordHookAdapter
from obsidian_agent.record_io import atomic, digest, encoded, recording_lock
from obsidian_agent.record_store import RecordStore
from tests.record_helpers import RecordCase
from tests.test_desktop_chat import CHAT, ORG, PROJECT, URL, payload


class ProjectPreferenceTests(RecordCase):
    def setUp(self):
        super().setUp()
        config = self.root / 'test.toml'
        config.write_text('', encoding='utf-8')
        self.enterContext(patch.dict(os.environ, OBSIDIAN_AGENT_CONFIG=str(config),
                                     OBSIDIAN_VAULT_PATH=str(self.vault), CODEX_HOME=str(self.root)))
        # Inspect the queue before a background local flush or Drive sync can run.
        self.enterContext(patch('obsidian_agent.sync_events.hook_event'))
        self.settings = load_settings(self.root)
        self.pid = self.reg['project_id']
        self.chat = McpChat(self.vault, self.pid)
        self.hooks = RecordHookAdapter(self.vault)

    def preferences(self, pid=None, **changes):
        rows = self.registry.list()
        row = next(r for r in rows if r['project_id'] == (pid or self.pid))
        row.update(changes)
        row.pop('revision')
        row['revision'] = digest(encoded(row))
        self.registry._save(rows)

    def hook(self, session, event='UserPromptSubmit', client='codex', **fields):
        raw = encoded(dict(cwd=str(self.repo), session_id=session, hook_event_name=event, **fields))
        return self.hooks.handle(raw, client)

    def daily(self):
        atomic(policy_path(self.vault), encoded(dict(schema=1, sources={})))
        select_source(self.vault, self.pid, 'claude', PROJECT)

    def resolve(self, **options):
        return asyncio.run(identify(self.settings, 'claude', source_project=PROJECT, query='hello', **options))

    def test_checked_note_stops_current_capture_but_still_reads_and_flushes_earlier_queue(self):
        self.daily()
        self.hook('old', prompt='prior question')
        refresh_project_note(self.vault)
        note = self.vault / NOTE
        body = note.read_text(encoding='utf-8').replace('[x] 자동 저장', '[ ] 자동 저장')
        note.write_text(body.replace('[ ] 변경 사항 적용', '[x] 변경 사항 적용'), encoding='utf-8')
        context = self.hook('current', prompt='do not save')
        self.assertIn('prior question', context['hookSpecificOutput']['additionalContext'])
        self.hook('current', 'Stop', last_assistant_message='also private')
        report = get_capture_status(self.vault, self.pid)
        self.assertFalse(report['auto_save'])
        self.assertTrue(report['auto_context'] and report['can_flush'])
        self.assertEqual(report['pending_count'], 1)
        self.assertEqual(flush(self.vault, self.pid)['processed'], 1)
        saved, = self.store.verified_rows()
        self.assertEqual(saved['source']['messages'][0]['text'], 'prior question')

    def test_daily_save_only_skips_automatic_reads_and_does_not_mark_today(self):
        self.daily()
        self.store.append(b'old', self.source())
        self.preferences(auto_context=False)
        with patch.object(RecordStore, 'verified_rows', side_effect=AssertionError('unexpected read')):
            self.assertEqual(self.hook('new', prompt='question'), {})
            self.assertEqual(self.hook('new', 'Stop', last_assistant_message='answer'), {})
            self.assertFalse(read_note_context(self.vault, self.pid, 'new', 'codex')['text'])
        manual = read_note_context(self.vault, self.pid, 'new', 'codex', force=True, query='hello')
        self.assertIn('hello', manual['text'])
        self.assertFalse(_state(self.store, 'context').exists())
        self.preferences(auto_context=True, auto_save=False)
        self.assertIn('hello', self.hook('new', prompt='hello')['hookSpecificOutput']['additionalContext'])
        self.assertEqual(flush(self.vault, self.pid)['processed'], 2)

    def test_immediate_hooks_apply_both_choices_on_each_event(self):
        self.preferences(auto_context=False)
        with patch('obsidian_agent.record_hooks.build_context', side_effect=AssertionError('unexpected read')):
            self.assertEqual(self.hook('one', 'SessionStart', 'claude'), {})
            self.assertEqual(self.hook('one', prompt='saved question'), {})
        self.preferences(auto_save=False, auto_context=True)
        for event in ('SessionStart', 'UserPromptSubmit'):
            result = self.hook('two', event, 'claude', **({'prompt': 'new'} if event == 'UserPromptSubmit' else {}))
            self.assertIn('saved question', result['hookSpecificOutput']['additionalContext'])
        self.preferences(auto_context=False)
        self.assertEqual(self.hook('three', prompt='ignored'), {})
        self.assertEqual(len(self.store.verified_rows()), 2)

    def test_per_turn_context_can_be_delivered_without_a_write_and_relay_without_context(self):
        select_source(self.vault, self.pid, 'claude', PROJECT, require_daily=False)
        self.chat.configure()
        self.preferences(auto_context=False)
        with patch('obsidian_agent.mcp_chat.build_context', side_effect=AssertionError('unexpected read')):
            self.assertFalse(self.chat.sync('chat', 'turn', 'hello')['context']['text'])
            self.assertTrue(self.chat.reply('chat', 'turn', 'saved answer')['saved'])
        self.preferences(auto_save=False, auto_context=True)
        resolved = self.resolve(conversation_key='next')
        self.assertIn('saved answer', resolved['text'])
        self.assertFalse(resolved['relay_required'] or resolved['recording_ready'])
        self.assertFalse(self.chat.status()['enabled'])
        with self.assertRaises(ValueError):
            self.chat.sync('chat', 'new', 'private')
        self.assertEqual(len(self.store.verified_rows()), 2)

    def test_claude_daily_relay_works_without_context_and_rejects_stale_keys_after_pause(self):
        self.daily()
        self.chat.configure()
        self.preferences(auto_context=False)
        session = self.resolve(new_chat=True)
        key = session['relay_key']
        self.assertTrue(session['relay_required'])
        self.assertIn('save_project_reply', session['instructions'])
        self.assertFalse(session['text'])
        self.assertFalse(_state(self.store, 'context').exists())
        self.chat.sync(key, 'one', 'hello', service='claude')
        self.preferences(auto_save=False, auto_context=True)
        reopened = self.resolve(conversation_key=session['conversation_key'])
        self.assertIn('hello', reopened['text'])
        self.assertNotIn('relay_key', reopened)
        self.assertFalse(reopened['relay_required'])
        self.assertFalse(self.chat.guide()['per_turn_services'])
        self.assertIsNone(issue(self.chat, PROJECT, 'another'))
        with self.assertRaises(ValueError):
            require_session(self.store, key)
        with self.assertRaises(ValueError):
            self.chat.sync(key, 'two', 'private', service='claude')
        with self.assertRaises(ValueError):
            self.chat.reply(key, 'one', 'private')
        self.assertEqual(len(self.store.verified_rows()), 1)

    def test_catch_up_and_new_deliveries_blocked_after_pause(self):
        self.daily()
        self.preferences(auto_save=False)
        args = self.vault, self.pid, 'claude', PROJECT, CHAT, 'observed title'
        with self.assertRaises(ValueError):
            enqueue(self.store, self.source(), b'private')
        with self.assertRaises(ValueError):
            import_dialogue(*args, [dict(role='user', message_id='m', text='private')], True)
        with self.assertRaises(ValueError):
            catch_up_dialogue(*args, [], visible_excerpt=dict(date='2026-01-01', pairs=[
                dict(question='private', answer='private')]))
        self.assertFalse(_state(self.store, 'pending').exists())
        self.assertEqual(self.store.list(), [])

    def test_capture_report_does_not_offer_stopped_collection(self):
        self.daily()
        messages = [dict(role='user', message_id='q', text='question'),
                    dict(role='assistant', message_id='a', text='answer')]
        import_dialogue(self.vault, self.pid, 'claude', PROJECT, CHAT, 'title', messages[:1], True)
        self.preferences(auto_save=False)
        report = get_capture_status(self.vault, self.pid)
        cid = report['chats'][0]['source_conversation_id']
        checked = verify_chat_capture(self.vault, self.pid, cid, CHAT, messages)
        self.assertEqual(checked['next_action'], 'review')
        note = self.vault / refresh_capture_note(self.vault, self.pid)['note_path']
        self.assertIn('자동 저장 꺼짐', note.read_text(encoding='utf-8'))

    def test_daily_delivery_does_not_wait_for_a_long_view_rebuild(self):
        self.daily()
        with ThreadPoolExecutor(max_workers=1) as worker:
            with recording_lock(self.vault):
                event = worker.submit(self.hook, 'chat', prompt='still queued')
                event.result(timeout=5)
        self.assertEqual(get_capture_status(self.vault, self.pid)['pending_count'], 1)

    def test_changing_settings_during_a_relay_aborts_before_writing(self):
        self.chat.configure()
        append = self.chat.store.append

        def pause(*args, **kwargs):
            self.preferences(auto_save=False)
            return append(*args, **kwargs)

        with patch.object(self.chat.store, 'append', side_effect=pause), self.assertRaises(ValueError):
            self.chat.sync('chat', 'turn', 'private')
        self.assertEqual(self.store.verified_rows(), [])

    def test_both_features_off_and_master_stop_are_distinct(self):
        self.daily()
        self.chat.configure()
        self.preferences(auto_context=False, auto_save=False)
        lookup = self.resolve(new_chat=True)
        self.assertTrue(lookup['resolved'])
        self.assertFalse(lookup['text'] or lookup['relay_required'])
        self.assertFalse(self.chat.guide()['project_bootstraps'])
        self.assertFalse(_state(self.store, 'context').exists())
        self.assertFalse(_state(self.store, 'desktop-relay').exists())
        self.preferences(auto_context=True, auto_save=True)
        self.registry.set_enabled(self.pid, False, self.registry.get(self.pid)['revision'])
        self.assertFalse(self.resolve(new_chat=True)['resolved'])
        guide = self.chat.guide()
        self.assertFalse(guide['auto_context'] or guide['auto_save'])
        with self.assertRaises(ValueError):
            read_note_context(self.vault, self.pid, 'new', 'claude', force=True)

    def test_default_group_skips_disabled_source_before_reading_but_explicit_search_works(self):
        other = self.registry.register(None, 'other', ['claude'])['project_id']
        RecordStore(self.vault, other).append(b'other', self.source())
        groups = ProjectGroups(self.vault)
        group = groups.create('linked', [dict(project_id=pid, mode='all') for pid in (self.pid, other)])
        groups.set_default(self.pid, group['group_id'])
        self.preferences(other, auto_context=False)
        with patch('obsidian_agent.search_scope.source_snapshot', side_effect=AssertionError('unexpected read')):
            result = self.hook('current', prompt='find keyword')
            self.assertNotIn('hello', str(result))
        hit, = search_group_messages(self.vault, 'hello', project_id=self.pid)['results']
        self.assertEqual(hit['project_id'], other)

    def test_desktop_title_watcher_and_snapshot_collector_recheck_settings(self):
        bridge = DesktopChat(self.vault, self.pid)
        bridge.bind(ORG, PROJECT)
        saved = bridge.ingest(URL, payload())
        watcher = SelectedChats(self.vault, {self.pid: PROJECT})
        sample = dict(url='https://claude.ai/chat/' + CHAT, title='Automatic', project=PROJECT)
        cached = watcher.candidates()
        self.preferences(auto_save=False)
        self.assertFalse(bridge.accepts_url(URL))
        self.assertFalse(watcher.list_projects())
        self.assertEqual(watcher.candidates(), ({}, {}))
        with self.assertRaises(ValueError):
            watcher.apply(sample, *cached)
        self.assertEqual(len(self.store.verified_rows()), 1)
        observe_claude_title(self.vault, self.pid, saved['record_id'], sample['url'], 'Manual')
        self.assertEqual(self.store.verified_rows()[-1]['source']['conversation_title'], 'Manual')
