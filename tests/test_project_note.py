"""The project note is a draft until a deliberate apply, never an alternate registry."""
import asyncio
from contextlib import redirect_stdout
from io import StringIO
import json
import os
import sys
from unittest.mock import patch

from obsidian_agent import project_registry
from obsidian_agent.daily_chat import policy_path
from obsidian_agent.display_numbers import read_numbers
from obsidian_agent.drive_backup import configure_default, list_targets
from obsidian_agent.record_io import atomic, encoded
from obsidian_agent.record_views import project_records
from tests.helpers import load_server
from tests.record_helpers import RecordCase


class ProjectNoteTests(RecordCase):
    def setUp(self):
        super().setUp()
        from obsidian_agent import project_note
        self.editor = project_note
        self.pid = self.reg['project_id']
        self.other = self.registry.register(None, 'hi_%%test%%', ['claude'])['project_id']
        atomic(policy_path(self.vault), encoded(dict(sources={self.other: {'claude': 'native'}})))
        configure_default(self.vault, 'private-folder', 'existing-schedule', [self.pid])
        self.path = self.vault / '프로젝트 관리.md'
        self.refresh = lambda: project_note.refresh_project_note(self.vault)
        self.preview = lambda: project_note.preview_project_note_changes(self.vault)
        self.apply = lambda token: project_note.apply_project_note_changes(self.vault, token)
        self.process = lambda: project_note.process_project_note(self.vault)

    def edit(self, before, after):
        raw = self.path.read_bytes()
        self.assertIn(before.encode(), raw)
        self.path.write_bytes(raw.replace(before.encode(), after.encode(), 1))

    def submit(self):
        self.edit('- [ ] 변경 사항 적용', '- [x] 변경 사항 적용')

    def test_obsidian_table_padding_is_safe_for_preview_apply_and_refresh(self):
        self.refresh()
        self.edit('| 번호 | 프로젝트 |', '|  번호 | 프로젝트                |')
        self.edit('| ---: | --- |', '| --: | -------------------- |')
        self.edit('| 1 | demo |', '|   1 | demo                 |')
        self.assertEqual(self.preview()['changes'], [])
        self.edit('- [x] 이전 대화 자동 참고', '- [ ] 이전 대화 자동 참고')
        self.submit()
        self.assertTrue(self.process()['applied'])
        self.assertFalse(self.registry.get(self.pid)['auto_context'])
        self.edit('| 1 | demo |', '|   1 | demo                 |')
        self.assertTrue(self.refresh()['written'])
        self.edit('| 1 | demo |', '|   2 | demo                 |')
        with self.assertRaises(ValueError):
            self.preview()
        with self.assertRaises(ValueError):
            self.refresh()

    def test_refresh_and_preview_leave_project_data_and_eligibility_alone(self):
        before = self.registry.path.read_bytes()
        self.assertFalse(self.path.exists())
        self.process()
        self.assertFalse(self.path.exists())
        self.assertTrue(self.refresh()['written'])
        self.assertFalse(self.refresh()['written'])
        self.assertEqual(read_numbers(self.vault)[0], {self.pid: 1, self.other: 2})
        self.assertEqual(self.preview()['changes'], [])
        view = self.path.read_text(encoding='utf-8')
        for secret in ('private-folder', 'existing-schedule', str(self.repo), self.pid, '%%test%%'):
            self.assertNotIn(secret, view)
        self.assertEqual(view.count('- [x] Google Drive'), 1)
        self.assertEqual(view.count('- [ ] Google Drive'), 1)
        self.edit('- [x] 자동 저장', '- [ ] 자동 저장')
        self.process()
        self.assertEqual(self.registry.path.read_bytes(), before)
        self.assertEqual([p['project_id'] for p in list_targets(self.vault)], [self.pid])
        draft = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.refresh()
        self.assertEqual(draft, self.path.read_bytes())
        self.assertTrue(self.preview()['can_apply'])
        self.assertEqual(self.registry.path.read_bytes(), before)

    def test_approved_checkboxes_commit_once_and_preserve_memo_links_and_raw_bytes(self):
        self.store.append(b'original', self.source())
        project_records(self.vault, self.pid)
        rows = self.store.verified_rows()
        links = self.store._path('views.json').read_bytes()
        self.refresh()
        memo = '메모 그대로  \r\n- [x] 자동 저장\n'.encode()
        self.path.write_bytes(self.path.read_bytes().replace(b'\n', b'\r\n') + memo)
        self.edit('- [x] 자동 저장', '- [ ] 자동 저장')
        self.edit('- [ ] Google Drive', '- [X] Google Drive')
        self.submit()
        self.assertTrue(self.process()['applied'])
        self.assertFalse(self.registry.get(self.pid)['auto_save'])
        self.assertTrue(self.registry.get(self.pid)['enabled'])
        self.assertNotIn('auto_context', self.registry.get(self.pid))
        self.assertEqual([p['project_id'] for p in list_targets(self.vault)], [self.pid, self.other])
        self.assertTrue(self.path.read_bytes().endswith(memo))
        self.assertEqual(self.preview()['changes'], [])
        committed = self.registry.path.read_bytes()
        self.process()
        self.assertEqual(self.registry.path.read_bytes(), committed)
        self.assertEqual(self.store.verified_rows(), rows)
        self.assertEqual(self.store._path('views.json').read_bytes(), links)
        self.edit('- [ ] 자동 저장', '- [x] 자동 저장')
        self.edit('- [x] 이전 대화 자동 참고', '- [ ] 이전 대화 자동 참고')
        self.edit('- [x] Google Drive', '- [ ] Google Drive')
        self.apply(self.preview()['preview_token'])
        row = self.registry.get(self.pid)
        self.assertTrue(row['auto_save'])
        self.assertFalse(row['auto_context'])
        self.assertTrue(row['drive_paused'])
        self.assertEqual([p['project_id'] for p in list_targets(self.vault)], [self.other])
        self.edit('- [ ] Google Drive', '- [x] Google Drive')
        self.apply(self.preview()['preview_token'])
        self.assertEqual(len(list_targets(self.vault)), 2)
        self.assertEqual(self.store.verified_rows(), rows)

    def test_label_changes_or_stale_selection_cannot_redirect_a_drive_upload(self):
        self.refresh()
        original = self.path.read_bytes()
        self.edit('- [ ] Google Drive', '- [x] Google Drive')
        token = self.preview()['preview_token']
        self.edit('- [x] 이전 대화 자동 참고', '- [ ] 이전 대화 자동 참고')
        with self.assertRaises(ValueError):
            self.apply(token)
        self.edit('demo', 'other')
        self.submit()
        with self.assertRaises(ValueError):
            self.preview()
        self.process()
        self.assertEqual(len(list_targets(self.vault)), 1)
        self.path.write_bytes(original)
        self.edit('- [ ] Google Drive', '- [x] Google Drive')
        self.submit()
        configure_default(self.vault, 'replacement', 'some-schedule', [self.pid])
        before = self.registry.path.read_bytes()
        self.process()
        with self.assertRaises(ValueError):
            self.apply(token)
        self.assertEqual(self.registry.path.read_bytes(), before)

    def test_stopped_project_clean_refresh_and_preservation_of_foreign_files(self):
        self.path.write_bytes(b'my own note')
        with self.assertRaises(ValueError):
            self.refresh()
        self.process()
        self.assertEqual(self.path.read_bytes(), b'my own note')
        self.path.unlink()
        self.refresh()
        self.registry.set_enabled(self.pid, False, self.registry.get(self.pid)['revision'])
        self.refresh()
        self.assertEqual(self.path.read_text(encoding='utf8').count('- [x] 자동 저장'), 1)
        self.assertFalse(self.registry.get(self.pid)['enabled'])
        self.assertNotIn(self.pid, [p['project_id'] for p in list_targets(self.vault)])

    def test_missing_drive_policy_never_enrolls_and_other_settings_still_work(self):
        (self.vault / '.obsidian_agent/drive-backup.json').unlink()
        self.refresh()
        self.edit('- [x] 이전 대화 자동 참고', '- [ ] 이전 대화 자동 참고')
        self.apply(self.preview()['preview_token'])
        self.assertFalse(self.registry.get(self.pid)['auto_context'])
        self.assertEqual(list_targets(self.vault), [])
        self.assertNotIn('- [ ] Google Drive', self.path.read_text(encoding='utf8'))

    def test_failed_registry_write_preserves_draft_and_original_state(self):
        self.refresh()
        self.edit('- [x] 자동 저장', '- [ ] 자동 저장')
        before = self.registry.path.read_bytes()
        draft = self.path.read_bytes()
        token = self.preview()['preview_token']
        with patch.object(project_registry.ProjectRegistry, '_save', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.apply(token)
        self.assertEqual(self.path.read_bytes(), draft)
        self.assertEqual(self.registry.path.read_bytes(), before)
        self.assertTrue(self.apply(token)['applied'])

    def test_refresh_after_remote_changes_only_touches_clean_existing_notes(self):
        self.editor.refresh_if_clean(self.vault)
        self.assertFalse(self.path.exists())
        self.refresh()
        self.registry.register(None, 'third', ['claude'])
        self.editor.refresh_if_clean(self.vault)
        self.assertIn('third', self.path.read_text(encoding='utf8'))
        self.edit('- [x] 자동 저장', '- [ ] 자동 저장')
        pending = self.path.read_bytes()
        self.registry.register(None, 'fourth', ['claude'])
        self.editor.refresh_if_clean(self.vault)
        self.assertEqual(self.path.read_bytes(), pending)

    def test_cli_mcp_and_real_first_question_consume_only_a_submitted_change(self):
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch.dict(sys.modules))
        server = load_server(self.vault)
        def cli(*command):
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(server.cli_main(list(command)), 0)
            return json.loads(output.getvalue())
        self.assertTrue(cli('project-note')['written'])
        self.edit('- [x] 이전 대화 자동 참고', '- [ ] 이전 대화 자동 참고')
        proposal = cli('project-note-preview')
        self.assertEqual(proposal['changes'][0]['project_number'], 1)
        self.assertTrue(server.apply_project_note_changes(proposal['preview_token'])['applied'])
        self.edit('- [ ] 이전 대화 자동 참고', '- [x] 이전 대화 자동 참고')
        self.edit('- [x] 자동 저장', '- [ ] 자동 저장')
        self.submit()
        result = asyncio.run(server.resolve_recording_project(service='codex', cwd=str(self.repo),
                             conversation_key='check', query='first', capture_mode='code-hooks'))
        self.assertTrue(result['resolved'])
        self.assertTrue(result['auto_context'])
        self.assertFalse(result['auto_save'])
        self.assertFalse(server.preview_project_note_changes()['can_apply'])
        self.assertFalse(server.refresh_project_note()['written'])

    def test_hook_observes_checkboxes_before_capturing_the_very_first_question(self):
        from obsidian_agent.record_hooks import RecordHookAdapter
        from obsidian_agent.capture_status import _queue
        self.refresh()
        self.edit('- [x] 자동 저장', '- [ ] 자동 저장')
        self.submit()
        adapter = RecordHookAdapter(self.vault)
        raw = encoded(dict(cwd=str(self.repo), session_id='s', turn_id='a',
                           hook_event_name='UserPromptSubmit', prompt='ask'))
        adapter.handle(raw, 'codex')
        self.assertFalse(self.registry.get(self.pid)['auto_save'])
        self.assertEqual(_queue(self.store), ({}, 0, 0))
        self.edit('- [ ] 자동 저장', '- [x] 자동 저장')
        self.submit()
        adapter.handle(raw, 'codex')
        self.assertEqual(len(_queue(self.store)[0]), 1)

    def configure(self, text):
        path = self.root / 'config.toml'
        path.write_text(text, encoding='utf8')
        self.enterContext(patch.dict(os.environ, OBSIDIAN_AGENT_CONFIG=str(path),
                                     OBSIDIAN_VAULT_PATH=str(self.vault)))
        from obsidian_agent.config import load_settings
        return load_settings(self.root)

    def test_pausing_explicit_sync_never_silently_adds_a_scheduled_backup(self):
        self.configure(f'[drive_sync]\nenabled = true\nfolder_id = "sync"\nproject_ids = ["{self.other}"]')
        for policy in ('valid', 'missing'):
            if policy == 'missing':
                (self.vault / '.obsidian_agent/drive-backup.json').unlink()
            self.refresh()
            for before, after, paused in [('x', ' ', True), (' ', 'x', False)]:
                a, b = (f'- [{v}] Google Drive 동기화' for v in (before, after))
                self.edit(a, b)
                self.submit()
                self.assertTrue(self.process()['applied'])
                row = self.registry.get(self.other)
                self.assertEqual(row.get('drive_paused', False), paused)
                self.assertNotIn('drive_backup', row)
                self.assertNotIn(self.other, [t['project_id'] for t in list_targets(self.vault)])

    def test_disabled_sync_does_not_break_refresh(self):
        self.configure('drive_sync = false')
        self.refresh()
        self.assertFalse(self.preview()['changes'])

    def test_cached_server_cannot_send_to_a_different_folder_than_the_current_note(self):
        from obsidian_agent.drive_sync import run_sync
        settings = self.configure('[drive_sync]\nenabled=true\nfolder_id="prior"')
        self.configure('[drive_sync]\nenabled=true\nfolder_id="updated"')
        self.refresh()
        with patch('obsidian_agent.sync_drive.connect', side_effect=AssertionError('stale destination')):
            status = run_sync(settings)
        self.assertEqual(status['status'], 'blocked')
        self.assertEqual(status['reason'], 'restart_required')

    def test_stale_submitted_pause_blocks_upload_until_user_recovers_draft(self):
        from obsidian_agent.drive_sync import run_sync
        settings = self.configure('[drive_sync]\nenabled=true\nfolder_id="private-sync"')
        self.refresh()
        self.edit('- [x] Google Drive', '- [ ] Google Drive')
        self.submit()
        memo = '내 메모 그대로\r\n'.encode()
        self.path.write_bytes(self.path.read_bytes() + memo)
        draft = self.path.read_bytes()
        self.registry.register(None, 'late', ['claude'])
        with patch('obsidian_agent.sync_drive.connect', side_effect=AssertionError('unexpected upload')):
            status = run_sync(settings)
        self.assertEqual(status['status'], 'blocked')
        self.assertEqual(status['reason'], 'review_project_note')
        self.assertEqual(self.path.read_bytes(), draft)
        result = self.editor.refresh_project_note(self.vault, preserve_draft_as_copy=True)
        self.assertEqual((self.vault / result['draft_copy']).read_bytes(), draft)
        self.assertTrue(self.path.read_bytes().endswith(memo))
        self.assertEqual(self.preview()['changes'], [])
        self.assertNotIn('drive_paused', self.registry.get(self.pid))
