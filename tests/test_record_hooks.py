import json
from unittest.mock import patch

from tests.record_helpers import RecordCase
from obsidian_agent.record_hooks import RecordHookAdapter
from obsidian_agent.record_context import build_context


class HookTests(RecordCase):
    def test_legacy_command_obeys_registered_project_stop(self):
        from obsidian_agent.hook_pilot import PilotAdapter
        legacy = PilotAdapter(dict(schema=1, enabled=True, project_root=str(self.repo), vault_root=str(self.vault),
                                   project_name='demo', clients={'codex': True}))
        raw = json.dumps(dict(cwd=str(self.repo), session_id='legacy', hook_event_name='UserPromptSubmit', prompt='one')).encode()
        legacy.handle(raw, 'codex')
        self.assertEqual(len(self.store.list()), 1)
        self.registry.set_enabled(self.reg['project_id'], False, self.reg['revision'])
        self.assertEqual(legacy.handle(raw, 'codex'), {})
        self.assertEqual(len(self.store.list()), 1)
        self.assertFalse((self.store.area / '.obsidian_agent/hook-pilot/events.sqlite3').exists())

    def event(self, name, session='one', client='codex', **extra):
        raw = json.dumps(dict(cwd=str(self.repo), session_id=session, hook_event_name=name,
                             transcript_path='DO-NOT-READ', **extra)).encode()
        return RecordHookAdapter(self.vault).handle(raw, client)

    def test_unbound_or_stopped_hooks_do_not_process_notes_open_records_or_sync(self):
        nested = self.repo / 'separate'
        (nested / '.git').mkdir(parents=True)
        stopped = self.root / 'stopped'
        stopped.mkdir()
        reg = self.registry.register(str(stopped), 'stopped', ['codex', 'claude'])
        self.registry.set_enabled(reg['project_id'], False, reg['revision'])
        adapter = RecordHookAdapter(self.vault)
        with patch('obsidian_agent.project_note.process_project_note') as apply_note, \
                patch('obsidian_agent.record_hooks.RecordStore') as records, \
                patch('obsidian_agent.sync_events.hook_event') as sync:
            for client in ('codex', 'claude'):
                for cwd in (None, str(self.root), str(nested), str(stopped)):
                    for event in ('SessionStart', 'UserPromptSubmit', 'Stop'):
                        with self.subTest(client=client, cwd=cwd, event=event):
                            raw = json.dumps(dict(cwd=cwd, session_id='private', hook_event_name=event,
                                                  prompt='first question', last_assistant_message='reply')).encode()
                            self.assertEqual(adapter.handle(raw, client), {})
            apply_note.assert_not_called()
            records.assert_not_called()
            sync.assert_not_called()

    def test_changed_binding_during_note_processing_cannot_redirect_the_prompt(self):
        other = self.root / 'other'
        other.mkdir()
        registered = self.registry.register(str(other), 'other', ['codex'])

        def swap_roots(vault):
            rows = self.registry.list()
            rows[0]['project_root'], rows[1]['project_root'] = rows[1]['project_root'], rows[0]['project_root']
            self.registry._save(rows)

        with patch('obsidian_agent.project_note.process_project_note', side_effect=swap_roots) as apply_note, \
                patch('obsidian_agent.record_hooks.RecordStore') as records, \
                patch('obsidian_agent.sync_events.hook_event') as sync:
            self.assertEqual(self.event('UserPromptSubmit', prompt='private'), {})
            apply_note.assert_called_once_with(self.vault)
            self.assertEqual(self.registry.resolve(self.repo, 'codex')['project_id'], registered['project_id'])
            records.assert_not_called()
            sync.assert_not_called()

    def test_register_once_new_resume_restart_and_user_revision(self):
        a = self.event('UserPromptSubmit', prompt='Keep the graph', turn_id='t1')
        self.event('Stop', last_assistant_message='Graph stays', turn_id='t1')
        b = self.event('SessionStart', session='two', client='claude', source='startup')
        text = b['hookSpecificOutput']['additionalContext']
        self.assertIn('Keep the graph', text)
        self.assertIn('Graph stays', text)
        self.assertIn('user', text)
        self.assertIn('assistant', text)
        self.assertIn('자동 해석·요약 없이 대화 원문', text)
        old = build_context(self.vault, self.reg['project_id'])['revision']
        self.event('UserPromptSubmit', prompt='Also keep links', turn_id='t2')
        self.assertNotEqual(old, build_context(self.vault, self.reg['project_id'])['revision'])
        self.assertIn('Also keep links', self.event('SessionStart', source='resume')['hookSpecificOutput']['additionalContext'])

    def test_stopped_no_capture_and_context_limit(self):
        self.event('UserPromptSubmit', prompt='x' * 20000, turn_id='t1')
        context = build_context(self.vault, self.reg['project_id'], max_chars=1500)
        self.assertLessEqual(len(context['text']), 1500)
        self.assertTrue(context['truncated'])
        count = len(self.store.list())
        self.registry.set_enabled(self.reg['project_id'], False, self.reg['revision'])
        self.assertEqual(self.event('UserPromptSubmit', prompt='private'), {})
        self.assertEqual(len(self.store.list()), count)

    def test_raw_commit_survives_view_failure(self):
        with patch('obsidian_agent.record_hooks.project_records', side_effect=OSError('disk full')):
            result = self.event('Stop', last_assistant_message='saved', turn_id='t1')
        self.assertIn('원문 저장됨', result['systemMessage'])
        self.assertEqual(len(self.store.list()), 1)
