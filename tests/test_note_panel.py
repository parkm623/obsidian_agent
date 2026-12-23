"""Private project file sync requires a separate, device-local consent."""
import os
from unittest.mock import patch

from obsidian_agent import project_note as panel
from obsidian_agent.drive_backup import configure_default, list_targets
from obsidian_agent.portable_backup import rehearse
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_views import project_records
from obsidian_agent.sync_settings import portable_settings
from tests.record_helpers import RecordCase


NOTES = '일반 노트·내 메모·첨부파일 동기화'
DRIVE = 'Google Drive 백업·동기화'
# Snapshot of a phase-15 panel before the upgrade, with an unchanged registry.
OLD_NOTE = """<!-- obsidian-agent:projects v1 {stamp} 4c97aa5a7c2e947c786db1c1e5513f2c7147a7102773bd3543abe92b9df5d0d1 -->
# 프로젝트 관리

## 적용 중인 설정

| 번호 | 프로젝트 | 연결 AI | 자동 저장 | 이전 대화 참고 | Drive |
| ---: | --- | --- | :---: | :---: | :---: |
| 1 | demo | Claude · Codex | 켜짐 | 켜짐 | 켜짐 |

## 설정 변경

> [!tip] 체크한 항목을 켭니다
> 원하는 항목을 바꾼 뒤 맨 아래 **변경 사항 적용**을 체크하세요.
> 다음 질문이나 동기화 때 반영되면 위 표가 바뀌고 적용 체크가 풀립니다.
> 프로젝트 이름과 표는 그대로 두고 개인 메모는 맨 아래에 적으세요.

### 1 · demo

- [x] 자동 저장
- [x] 이전 대화 자동 참고
- [x] Google Drive 백업·동기화

## 적용

자동 저장을 꺼도 기존 대화와 이미 접수한 기록은 유지됩니다. 자동 참고를 끄면 새 질문에 이전 대화를 자동으로 불러오지 않습니다. 두 설정은 동기화 대상인 다른 PC에도 반영됩니다.

Drive를 켜면 이 PC에서 기존 원문과 설정도 등록된 계정으로 전송될 수 있습니다. 끄면 이 PC의 프로젝트 백업과 동기화가 멈추고 기존 파일은 남습니다. 공용 그룹·고정 번호 백업은 별도로 유지됩니다.

- [ ] 변경 사항 적용

적용되지 않으면 AI에게 “프로젝트 관리 노트 변경 사항을 확인해 줘”라고 요청하세요.
<!-- obsidian-agent:projects:end -->

## 내 메모

남겨둔 메모  \r
"""


class NotePanelTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.path = self.vault / panel.NOTE
        self.config = self.root / 'settings.toml'
        self.enterContext(patch.dict(os.environ, OBSIDIAN_AGENT_CONFIG=str(self.config),
                                     OBSIDIAN_VAULT_PATH=str(self.vault)))
        self.config.write_text('[drive_sync]\nenabled = true\nfolder_id = "sync"\n', encoding='utf8')
        configure_default(self.vault, 'archives', 'weekly', [self.pid])
        panel.refresh_project_note(self.vault)

    def toggle(self, label, enable=True):
        old, new = (' ', 'x') if enable else ('x', ' ')
        field = f'- [{old}] {label}'.encode()
        raw = self.path.read_bytes()
        self.assertIn(field, raw)
        self.path.write_bytes(raw.replace(field, f'- [{new}] {label}'.encode(), 1))

    def apply(self):
        self.toggle('변경 사항 적용')
        self.assertTrue(panel.process_project_note(self.vault)['applied'])
        self.assertFalse(panel.preview_project_note_changes(self.vault)['submitted'])

    def test_upgrade_preserves_old_panel_and_respects_only_previously_submitted_edits(self):
        stamp = self.path.read_text(encoding='utf8').splitlines()[0].split()[3]
        previous = OLD_NOTE.format(stamp=stamp).encode()
        self.path.write_bytes(previous)
        panel.refresh_if_clean(self.vault)
        self.assertIn(('- [ ] ' + NOTES).encode(), self.path.read_bytes())
        self.assertTrue(self.path.read_bytes().endswith('남겨둔 메모  \r\n'.encode()))
        self.path.write_bytes(previous)
        self.toggle('이전 대화 자동 참고', False)
        draft = self.path.read_bytes()
        panel.refresh_if_clean(self.vault)
        self.assertEqual(self.path.read_bytes(), draft)
        self.apply()
        self.assertFalse(self.registry.get(self.pid)['auto_context'])
        self.assertNotIn('sync_notes', self.registry.get(self.pid))
        self.assertIn(('- [ ] ' + NOTES).encode(), self.path.read_bytes())
        self.assertTrue(self.path.read_bytes().endswith('남겨둔 메모  \r\n'.encode()))

    def test_opt_in_needs_submission_and_opt_out_preserves_drive_and_personal_notes(self):
        before = self.registry.get(self.pid)
        old_targets = list_targets(self.vault)
        self.assertNotIn('sync_notes', before)
        memo = '내 메모 보존  \r\n'.encode()
        self.path.write_bytes(self.path.read_bytes() + memo)
        self.toggle(NOTES)
        draft = self.path.read_bytes()
        self.assertFalse(panel.process_project_note(self.vault)['applied'])
        self.assertEqual(self.registry.get(self.pid), before)
        panel.refresh_if_clean(self.vault)
        self.assertEqual(self.path.read_bytes(), draft)
        preview = panel.preview_project_note_changes(self.vault)
        self.assertEqual([(c['project_id'], c['setting'], c['before'], c['after'])
                          for c in preview['changes']], [(self.pid, 'sync_notes', False, True)])
        self.apply()
        self.assertIs(self.registry.get(self.pid)['sync_notes'], True)
        self.assertEqual(list_targets(self.vault), old_targets)
        self.toggle(NOTES, False)
        self.apply()
        self.assertEqual(self.registry.get(self.pid), before)
        self.assertTrue(self.path.read_bytes().endswith(memo))

    def test_live_project_sync_and_rehearsal_do_not_export_permission(self):
        self.store.append(b'{"prompt":"hello"}', self.source())
        project_records(self.vault, self.pid)
        self.toggle(NOTES)
        self.apply()
        self.assertNotIn('sync_notes', portable_settings(self.vault, [self.pid])['projects'][self.pid])
        report = rehearse(self.vault, self.pid, self.root / 'archive')
        self.assertTrue(report['local_restore_verified'])
        self.assertNotIn('sync_notes', ProjectRegistry(report['restored_vault']).get(self.pid))
        self.assertTrue(self.registry.get(self.pid)['sync_notes'])

    def test_cannot_enable_files_while_pausing_drive_but_can_resume_together(self):
        self.toggle(DRIVE, False)
        self.toggle(NOTES)
        self.toggle('변경 사항 적용')
        before = self.registry.path.read_bytes()
        draft = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'Drive'):
            panel.preview_project_note_changes(self.vault)
        self.assertFalse(panel.process_project_note(self.vault)['applied'])
        self.assertEqual(self.registry.path.read_bytes(), before)
        self.assertEqual(self.path.read_bytes(), draft)
        self.toggle(NOTES, False)
        self.assertTrue(panel.process_project_note(self.vault)['applied'])
        self.assertTrue(self.registry.get(self.pid)['drive_paused'])
        self.toggle(DRIVE)
        self.toggle(NOTES)
        self.apply()
        self.assertTrue(self.registry.get(self.pid)['sync_notes'])
        self.assertNotIn('drive_paused', self.registry.get(self.pid))
        self.toggle(DRIVE, False)
        self.apply()
        self.assertEqual(list_targets(self.vault), [])
        self.assertTrue(self.registry.get(self.pid)['sync_notes'])
        self.toggle(NOTES, False)
        self.apply()
        self.assertNotIn('sync_notes', self.registry.get(self.pid))

    def test_stale_checkbox_and_projects_outside_sync_scope_never_enroll(self):
        self.toggle(NOTES)
        self.toggle('변경 사항 적용')
        self.config.write_text('[drive_sync]\nenabled=true\nfolder_id="replacement"\n', encoding='utf8')
        self.assertFalse(panel.process_project_note(self.vault)['applied'])
        self.assertNotIn('sync_notes', self.registry.get(self.pid))
        panel.refresh_project_note(self.vault, preserve_draft_as_copy=True)
        for settings in ('enabled=false', 'enabled=true\nproject_ids=["00000000-0000-0000-0000-000000000001"]'):
            self.config.write_text('[drive_sync]\nfolder_id="sync"\n' + settings, encoding='utf8')
            panel.refresh_project_note(self.vault)
            self.assertNotIn(('- [ ] ' + NOTES).encode(), self.path.read_bytes())

    def test_explicit_sync_scope_without_backup_stays_sync_only(self):
        (self.vault / '.obsidian_agent/drive-backup.json').unlink()
        pid = self.registry.register(None, 'separate', ['claude'])['project_id']
        self.config.write_text('[drive_sync]\nenabled=true\nfolder_id="sync"\n'
                               f'project_ids=["{pid}"]', encoding='utf8')
        panel.refresh_project_note(self.vault)
        self.toggle(NOTES)
        self.apply()
        self.assertTrue(self.registry.get(pid)['sync_notes'])
        self.assertNotIn('drive_backup', self.registry.get(pid))
        self.assertNotIn('sync_notes', self.registry.get(self.pid))
