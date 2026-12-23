import asyncio
from contextlib import redirect_stdout
from io import StringIO
import json
import os
import sys
from threading import Event
from unittest.mock import patch

from obsidian_agent.daily_chat import policy_path
from obsidian_agent.drive_sync import run_sync, sync_status
from obsidian_agent.record_hooks import RecordHookAdapter
from obsidian_agent.record_io import atomic, encoded
from obsidian_agent.record_store import RecordStore
from tests.helpers import load_server
from tests.test_drive_sync import SyncCase


class EventTests(SyncCase):
    def setUp(self):
        super().setUp()
        self.config = self.root / 'sync.toml'
        self.config.write_text('[drive_sync]\nenabled = true\nfolder_id = "private-sync"\n', encoding='utf8')
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch.dict(sys.modules))
        self.connect = self.enterContext(patch('obsidian_agent.sync_drive.connect', return_value=self.cloud))

    def test_local_token_path_used_by_both_chat_and_startup(self):
        path = str(self.root / 'private' / 'sync.json')
        with self.config.open('a') as f:
            f.write('token_file = ' + json.dumps(path) + '\n')
        server = load_server(self.a, self.config)
        for trigger in ('startup', 'chat'):
            self.assertEqual(run_sync(server.SETTINGS, trigger)['status'], 'synced')
            self.assertEqual(self.connect.call_args.kwargs.get('token_file'), path)
            self.assertEqual(self.connect.call_args.kwargs.get('timeout', 8), 2 if trigger == 'chat' else 8)
        self.assertFalse(any(path.encode() in content for content in self.cloud.data.values()))

    def test_disabled_has_no_network_or_local_sync_files(self):
        server = load_server(self.a)
        with patch.object(server.mcp, 'run'), patch.object(sys, 'argv', ['server.py']):
            server.cli_entry()
        self.assertEqual(server.sync_drive_now()['status'],'disabled')
        server.list_recording_projects()
        self.assertFalse((self.a / '.obsidian_agent/drive-sync').exists())
        self.connect.assert_not_called()

    def test_mcp_startup_group_change_chat_and_number_allocations(self):
        server = load_server(self.a,self.config)
        with patch.object(server.mcp, 'run'), patch.object(sys, 'argv', ['server.py']), redirect_stdout(StringIO()) as out:
            server.cli_entry()
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(self.cloud.lists,1)
        server.configure_project_chat(self.pid)
        server.sync_project_chat(self.pid, 'chat', 'one', 'first')
        server.save_project_reply(self.pid, 'chat','one','second')
        server.list_recording_projects()
        server.list_source_conversations(self.pid)
        g = server.create_project_group('team', [dict(project_id=self.pid,mode='all')])
        server.set_default_search_group(self.pid,g['group_id'])
        self.assertEqual(server.get_drive_sync_status()['status'], 'synced')
        self.assertEqual(self.sync(self.b)['downloaded_records'],2)
        from obsidian_agent.project_groups import ProjectGroups
        from obsidian_agent.display_numbers import read_numbers
        self.assertTrue(ProjectGroups(self.b).list(self.pid)[0]['is_default'])
        self.assertEqual(read_numbers(self.b), read_numbers(self.a))

    def test_mcp_can_initialize_during_slow_first_sync_and_worker_exits(self):
        server = load_server(self.a, self.config)
        started, serving, finished = Event(), Event(), Event()
        order = []

        def slow_connect(folder):
            started.set()
            order.append(serving.wait(2))
            finished.set()
            return self.cloud

        def serve():
            self.assertTrue(started.wait(2))
            serving.set()
            self.assertTrue(finished.wait(2))

        self.connect.side_effect = slow_connect
        with patch.object(server.mcp, 'run', side_effect=serve), patch.object(sys, 'argv', ['server.py']):
            server.cli_entry()
        self.assertEqual(order, [True])
        self.connect.assert_called_once()
        self.assertEqual(self.cloud.lists, 1)

    def test_only_registered_first_chat_pulls_after_startup_then_reuses_local_state(self):
        self.record(self.a, 'one')
        self.sync(self.a)
        with self.config.open('a') as f:
            f.write(f'[drive_sync.project_roots]\n"{self.pid}" = "{self.code_b.as_posix()}"\n')
        server = load_server(self.b,self.config)
        def identify(key):
            return asyncio.run(server.resolve_recording_project('codex', cwd=str(self.code_b),
                               conversation_key=key,capture_mode='code-hooks'))
        # A configured restore path is not itself a registered workspace.
        self.assertFalse(identify('thread-one')['resolved'])
        self.connect.assert_not_called()
        self.assertEqual(run_sync(server.SETTINGS, 'startup')['downloaded_records'], 1)
        self.connect.reset_mock()
        self.assertTrue(identify('thread-one')['resolved'])
        self.connect.assert_called_once()
        calls = self.cloud.lists
        identify('thread-one')
        self.assertEqual(self.cloud.lists,calls)
        self.record(self.a,'later')
        self.sync(self.a)
        identify('thread-two')
        self.assertEqual(len(RecordStore(self.b,self.pid).list()),2)

    def test_offline_during_save_retries_on_next_event_without_undoing_local_record(self):
        server=load_server(self.a,self.config)
        server.configure_project_chat(self.pid)
        self.cloud.offline = True
        before=self.cloud.lists
        response=server.sync_project_chat(self.pid,'c','1','private text')
        self.assertTrue(response['saved'])
        self.assertEqual(len(self.store.verified_rows()),1)
        self.assertEqual(self.cloud.lists, before+1)
        self.assertEqual(sync_status(self.a)['status'],'pending')
        self.assertNotIn('private text',str(sync_status(self.a)))
        self.cloud.offline=False
        server.save_project_reply(self.pid,'c','1','ok')
        self.assertEqual(sync_status(self.a)['status'],'synced')
        self.assertEqual(self.sync(self.b)['downloaded_records'],2)

    def test_hook_stop_schedules_once_and_pending_flush_preserves_received_bytes(self):
        server=load_server(self.a,self.config)
        atomic(policy_path(self.a), encoded(dict(schema=1,sources={})))
        def hook(event, **data):
            raw=encoded(dict(hook_event_name=event,cwd=str(self.repo),session_id='daily',turn_id='1',**data))
            RecordHookAdapter(self.a).handle(raw,'codex')
            return raw
        with patch('obsidian_agent.sync_events.subprocess.Popen') as launch:
            first = hook('UserPromptSubmit',prompt='hello')
            launch.assert_not_called()
            second = hook('Stop',last_assistant_message='reply')
            launch.assert_called_once()
            self.assertNotIn('reply',str(launch.call_args))
        self.assertEqual(run_sync(server.SETTINGS)['uploaded_records'],2)
        self.assertEqual([self.store.read(r['record_id'])[1] for r in self.store.list()], [first,second])
        self.assertEqual(self.sync(self.b)['downloaded_records'],2)
        self.assertEqual(self.raw(self.a),self.raw(self.b))

    def test_bad_configuration_or_offline_does_not_disclose_secrets(self):
        server=load_server(self.a,self.config)
        self.connect.side_effect=ValueError('token secret-123')
        self.assertEqual(run_sync(server.SETTINGS)['status'],'pending')
        self.assertNotIn('secret-123',str(sync_status(self.a)))
        server.SETTINGS.config['drive_sync']['project_ids']=[]
        self.assertEqual(run_sync(server.SETTINGS)['status'],'blocked')
        self.connect.assert_called_once()
