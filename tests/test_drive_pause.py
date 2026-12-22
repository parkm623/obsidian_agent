"""Project-local Drive pause on two PCs sharing one in-memory append-only folder."""
from types import SimpleNamespace
from unittest.mock import patch

from obsidian_agent.daily_chat import policy_path, select_source
from obsidian_agent.drive_backup import list_targets, registration_status
from obsidian_agent.drive_sync import main, run_sync, sync_desktop_delivery
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.project_note import NOTE, refresh_project_note
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_hooks import RecordHookAdapter
from obsidian_agent.record_io import atomic, digest, encoded, read_json, recording_lock
from obsidian_agent.record_store import RecordStore
from obsidian_agent.sync_events import hook_event
from tests.test_drive_sync import SyncCase


class DrivePauseTests(SyncCase):
    def update(self, vault, **changes):
        registry = ProjectRegistry(vault)
        with recording_lock(vault):
            rows = registry.list()
            row = next(r for r in rows if r['project_id'] == self.pid)
            row.update(changes)
            row.pop('revision')
            row['revision'] = digest(encoded(row))
            registry._save(rows)
            return row

    def sessions(self, vault, pid):
        return {r['source']['session_id'] for r in RecordStore(vault, pid).verified_rows()}

    def settings(self):
        options = dict(enabled=True, folder_id=self.cloud.folder_id)
        return SimpleNamespace(vault_path=self.a, vault_source='config', config_path=self.root / 'test.toml',
                               config=dict(vault_path=str(self.a), drive_sync=options))

    def test_single_paused_target_stays_enrolled_without_contacting_drive(self):
        original = self.registry.get(self.pid)
        before = list_targets(self.a)
        row = self.update(self.a, drive_paused=True)
        status = registration_status(self.a, row)
        self.assertTrue(status['enrolled'])
        self.assertEqual(status['state'], 'paused_locally')
        self.assertEqual(list_targets(self.a, 'nightly-job'), [])
        self.assertEqual(self.sync(self.a)['status'], 'disabled')
        self.assertEqual(self.sync(self.a, project_ids=[self.pid])['status'], 'disabled')
        self.assertEqual(self.cloud.lists, 0)
        settings = self.settings()
        with patch('obsidian_agent.sync_drive.connect') as connect, \
                patch('obsidian_agent.sync_events.load_settings', return_value=settings), \
                patch('obsidian_agent.sync_events.subprocess.Popen') as launch:
            hook_event(self.store, row, 'Stop', 'codex', 'session')
            self.assertEqual(sync_desktop_delivery(settings, self.pid, {})['status'], 'not_enrolled')
            self.assertEqual(run_sync(settings)['status'], 'disabled')
            connect.assert_not_called()
            launch.assert_not_called()
        resumed = self.update(self.a, drive_paused=False)
        self.assertEqual(resumed['drive_backup'], original['drive_backup'])
        self.assertEqual(list_targets(self.a), before)

    def test_submitted_note_precedes_connection_and_pulls_refresh_only_clean_notes(self):
        settings = self.settings()
        path = self.a / NOTE

        def submit(before, after):
            text = path.read_text(encoding='utf8').replace(before, after)
            path.write_text(text.replace('- [ ] 변경 사항 적용', '- [x] 변경 사항 적용'), encoding='utf8')

        with patch('obsidian_agent.project_note.load_settings', return_value=settings), \
                patch('obsidian_agent.sync_drive.connect', return_value=self.cloud) as connect:
            self.record(self.a, 'waiting')
            refresh_project_note(self.a)
            submit('- [x] Google Drive', '- [ ] Google Drive')
            self.assertEqual(run_sync(settings)['status'], 'disabled')
            connect.assert_not_called()
            submit('- [ ] Google Drive', '- [x] Google Drive')
            self.assertEqual(run_sync(settings)['uploaded_records'], 1)
            self.sync(self.b)
            self.update(self.b, auto_save=False)
            self.sync(self.b)
            self.assertTrue(run_sync(settings)['settings_applied'])
            self.assertIn('- [ ] 자동 저장', path.read_text(encoding='utf8'))
            draft = path.read_bytes().replace('- [ ] 자동 저장'.encode(), '- [x] 자동 저장'.encode())
            path.write_bytes(draft)
            self.update(self.b, auto_context=False)
            self.sync(self.b)
            self.assertTrue(run_sync(settings)['settings_applied'])
            self.assertEqual(path.read_bytes(), draft)

    def test_stop_publishes_pending_daily_pair_locally_when_paused_or_outside_scope(self):
        other = self.registry.register(None, 'other', ['claude'])['project_id']
        atomic(policy_path(self.a), encoded(dict(schema=1, sources={})))
        settings = self.settings()
        adapter = RecordHookAdapter(self.a)
        for turn, paused in (('first', True), ('second', False)):
            self.update(self.a, drive_paused=paused)
            if not paused:
                settings.config['drive_sync']['project_ids'] = [other]
            fields = dict(cwd=str(self.repo), session_id='session', turn_id=turn)
            prompt = encoded(dict(fields, hook_event_name='UserPromptSubmit', prompt='local question'))
            reply = encoded(dict(fields, hook_event_name='Stop', last_assistant_message='local answer'))
            with patch('obsidian_agent.sync_events.load_settings', return_value=settings), \
                    patch('obsidian_agent.drive_sync.load_settings', return_value=settings), \
                    patch('obsidian_agent.sync_drive.connect') as connect, \
                    patch('obsidian_agent.sync_events.subprocess.Popen') as launch:
                adapter.handle(prompt, 'codex')
                adapter.handle(reply, 'codex')
                launch.assert_called_once()
                command = launch.call_args.args[0]
                self.assertNotIn('local question', str(command))
                self.assertNotIn('local answer', str(command))
                self.assertEqual(command[4:], ['flush-local', '--project-id', self.pid])
                self.assertEqual(main(command[4:]), 0)
                connect.assert_not_called()
            raw = [self.store.read(r['record_id'])[1] for r in self.store.verified_rows()]
            self.assertEqual(raw[-2:], [prompt, reply])
            self.assertTrue(self.store._path('views.json').exists())

    def test_mixed_packets_defer_only_paused_records_and_retry_after_interruption(self):
        other = self.registry.register(None, 'other', ['claude'])['project_id']
        self.record(self.a, 'shared')
        self.sync(self.a)
        self.sync(self.b, project_roots=self.bind)
        self.update(self.a, drive_paused=True)
        self.assertEqual([r['project_id'] for r in list_targets(self.a)], [other])
        self.record(self.a, 'private')
        self.record(self.a, 'active-a', pid=other)
        self.record(self.b, 'later')
        self.record(self.b, 'active-b', pid=other)
        previous = self.raw(self.a)
        self.assertEqual(self.sync(self.b)['uploaded_records'], 2)
        result = self.sync(self.a)
        self.assertEqual((result['downloaded_records'], result['uploaded_records']), (1, 1))
        self.assertEqual(self.sessions(self.a, self.pid), {'shared', 'private'})
        self.assertEqual(self.sessions(self.a, other), {'active-a', 'active-b'})
        self.sync(self.b, project_roots=self.bind)
        self.assertEqual(self.sessions(self.b, self.pid), {'shared', 'later'})
        self.assertEqual(self.sessions(self.b, other), {'active-a', 'active-b'})
        self.cloud.reads.clear()
        self.sync(self.a)
        self.assertEqual(self.cloud.reads, [])
        state = self.a / '.obsidian_agent/drive-sync/state.json'
        saved = read_json(state)
        self.assertTrue(saved['deferred'])
        self.assertEqual(len(saved['known']), 3)
        self.update(self.a, drive_paused=False)
        with patch('obsidian_agent.sync_apply.apply_records', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.sync(self.a)
        self.assertEqual(read_json(state), saved)
        result = self.sync(self.a)
        self.assertEqual((result['downloaded_records'], result['uploaded_records']), (1, 1))
        self.assertNotIn('deferred', read_json(state))
        self.assertTrue(previous.items() <= self.raw(self.a).items())
        self.sync(self.b)
        for vault in (self.a, self.b):
            self.assertEqual(self.sessions(vault, self.pid), {'shared', 'private', 'later'})
            self.assertEqual(len(RecordStore(vault, self.pid).list()), 3)

    def test_mixed_groups_daily_and_project_preferences_catch_up_from_last_shared_base(self):
        other = self.registry.register(None, 'other', ['claude'])['project_id']
        atomic(policy_path(self.a), encoded(dict(schema=1, sources={})))
        left, right = ProjectGroups(self.a), ProjectGroups(self.b)
        members = [dict(project_id=pid, mode='all') for pid in (self.pid, other)]
        mixed = left.create('mixed', members)['group_id']
        active = left.create('active', members[1:])['group_id']
        left.set_default(other, mixed)
        self.sync(self.a)
        self.sync(self.b, project_roots=self.bind)
        paused = self.update(self.a, drive_paused=True, auto_context=False)
        self.update(self.b, auto_save=False)
        select_source(self.b, self.pid, 'claude', 'remote')
        McpChat(self.b, self.pid).configure()
        left.update(active, left.get(active)['revision'], name='local group')
        right.update(mixed, right.get(mixed)['revision'], name='remote group')
        self.sync(self.b)
        self.sync(self.a)
        self.sync(self.b)
        self.assertEqual(self.registry.get(self.pid), paused)
        self.assertFalse(McpChat(self.a, self.pid).config_path.exists())
        self.assertEqual(read_json(policy_path(self.a))['sources'], {})
        self.assertEqual(left.resolve(project_id=other)['name'], 'mixed')
        self.assertEqual(right.resolve(project_id=other)['name'], 'remote group')
        self.assertEqual(right.get(active)['name'], 'local group')
        remote = ProjectRegistry(self.b).get(self.pid)
        self.assertNotIn('drive_paused', remote)
        self.assertNotIn('auto_context', remote)
        self.update(self.a, drive_paused=False)
        self.sync(self.a)
        self.sync(self.b)
        self.assertTrue(McpChat(self.a, self.pid).config_path.exists())
        self.assertEqual(read_json(policy_path(self.a))['sources'][self.pid], {'claude': 'remote'})
        self.assertEqual(left.resolve(project_id=other)['name'], 'remote group')
        for vault in (self.a, self.b):
            row = ProjectRegistry(vault).get(self.pid)
            self.assertFalse(row['auto_context'])
            self.assertFalse(row['auto_save'])

    def test_explicit_scope_before_first_exchange_keeps_private_records_and_enrollment_local(self):
        other = self.registry.register(None, 'other', ['claude'])['project_id']
        ids = [other, self.pid]
        self.record(self.a, 'offline')
        self.update(self.a, drive_paused=True, auto_save=False)
        self.sync(self.a, project_ids=ids)
        self.sync(self.b, project_ids=ids)
        self.assertEqual([r['project_id'] for r in ProjectRegistry(self.b).list()], [other])
        self.update(self.a, drive_paused=False)
        self.assertEqual(len(list_targets(self.a)), 2)
        self.assertEqual(self.sync(self.a, project_ids=ids)['uploaded_records'], 1)
        self.sync(self.b, project_ids=ids)
        self.assertEqual(self.sessions(self.b, self.pid), {'offline'})
        self.assertNotIn('drive_paused', ProjectRegistry(self.b).get(self.pid))
