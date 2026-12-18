"""Opt-in capture reports are separate from stored conversations and project ZIPs."""
import os
from unittest.mock import patch

from obsidian_agent.capture_note import _publish, refresh_capture_note
from obsidian_agent.record_io import encoded
from tests.record_helpers import RecordCase


class CaptureNoteTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))
        self.pid = self.reg['project_id']
        self.note = self.vault / '저장 상태/demo.md'

    def report(self, **changes):
        chat = dict(source_conversation_id='a' * 64, chat_number=8, title='기록 점검', title_origin='원래 제목',
                    service='Codex', message_count=11, last_saved_at='2026-12-17T16:01:02+00:00',
                    pending_count=3, retry_count=2, missing_bodies=1, pending_pair_count=4,
                    attachment_only_count=5, missing_image_count=2, note_state='conflict', status='attention',
                    complete_transcript_verified=False, actions=['충돌 노트를 확인하세요.'])
        report = dict(project_id=self.pid, project_name='demo', project_number=1, enabled=True, daily_mode=True,
                      checked_at='2026-12-18T01:11:12+00:00', record_count=12, invalid_queue_count=0,
                      status='attention', integrity='verified', errors=[], chats=[chat])
        return {**report, **changes}

    def test_note_shows_separate_counts_for_pending_events_unverified_pairs_and_missing_content(self):
        result = _publish(self.vault, self.report())
        self.assertEqual(result['note_path'], '저장 상태/demo.md')
        text = self.note.read_text(encoding='utf-8')
        self.assertIn('2026-12-18 10:11:12 KST', text)
        self.assertIn('2026-12-18 01:01:02', text)
        self.assertIn('1-8', text)
        self.assertIn('기록 점검', text)
        self.assertIn('충돌 노트를 확인하세요.', text)
        self.assertIn('첨부 원본', text)
        self.assertIn('본문을 받지 못한', text)
        self.assertIn('유실 여부', text)
        self.assertIn('이미지 미수집 2건', text)
        table = [line.strip('|').split(' | ') for line in text.splitlines() if line.startswith('|')]
        row = {}
        for start in range(0, len(table), 3):
            head, _, values = table[start:start + 3]
            row.update(zip(map(str.strip, head), map(str.strip, values), strict=True))
        self.assertEqual(row['저장 발화'], '11')
        self.assertEqual(row['저장 대기'], '3')
        self.assertEqual(row['재처리'], '2')
        self.assertEqual(row['대조 전 문답'], '4')
        self.assertEqual(row['본문 미수신'], '1')
        self.assertEqual(row['첨부 전용'], '5')
        self.assertEqual(row['노트'], '편집 충돌')

    def test_corrupt_storage_warns_instead_of_claiming_no_messages(self):
        _publish(self.vault, self.report(chats=[], integrity='error', record_count=None, invalid_queue_count=2,
                                          errors=['record_integrity_error', 'queue_invalid']))
        text = self.note.read_text(encoding='utf-8')
        self.assertIn('무결성 검사 실패', text)
        self.assertIn('대기 파일 2개', text)
        self.assertNotIn('채팅 0개', text)

    def test_reports_unavailable_notes_and_queue_totals_even_without_visible_chats(self):
        report = self.report(chats=[], errors=['projection_error'], pending_count=7, retry_count=3, duplicate_queue_count=2)
        _publish(self.vault, report)
        text = self.note.read_text(encoding='utf-8')
        self.assertIn('노트 반영 상태를 확인할 수 없습니다', text)
        self.assertIn('저장 대기 7건', text)
        self.assertIn('재처리 3건', text)
        self.assertIn('중복 대기 파일 2개', text)
        self.assertNotIn('무결성 검사 실패', text)

    def test_rejects_snapshot_if_project_was_stopped_during_the_check(self):
        report = self.report()
        self.registry.set_enabled(self.pid, False, self.reg['revision'])
        with self.assertRaises(ValueError):
            _publish(self.vault, report)
        self.assertFalse(self.note.exists())

    def test_cannot_overwrite_foreign_or_manually_edited_content(self):
        self.note.parent.mkdir()
        self.note.write_bytes(b'# Personal file')
        with self.assertRaises(ValueError):
            _publish(self.vault, self.report())
        self.assertEqual(self.note.read_bytes(), b'# Personal file')
        self.note.unlink()
        _publish(self.vault, self.report())
        edited = self.note.read_bytes().replace(b'Codex', b'Edited')
        self.note.write_bytes(edited)
        with self.assertRaises(ValueError):
            _publish(self.vault, self.report(chats=[]))
        self.assertEqual(self.note.read_bytes(), edited)

    def test_refresh_preserves_personal_suffix_and_windows_line_endings(self):
        _publish(self.vault, self.report())
        memo = '내 메모 🐈\r\n'.encode()
        raw = b'\xef\xbb\xbf' + self.note.read_bytes().replace(b'\n', b'\r\n') + memo
        self.note.write_bytes(raw)
        self.assertFalse(_publish(self.vault, self.report())['changed'])
        self.assertEqual(self.note.read_bytes(), raw)
        self.assertTrue(_publish(self.vault, self.report(chats=[]))['changed'])
        updated = self.note.read_bytes()
        self.assertNotIn('기록 점검'.encode(), updated)
        self.assertTrue(updated.startswith(b'\xef\xbb\xbf'))
        self.assertTrue(updated.endswith(memo))
        self.assertNotIn(b'\n', updated.replace(b'\r\n', b''))

    def test_nested_project_name_stays_in_one_status_folder(self):
        first = self.registry.register(None, '팀/작업', ['claude'])
        other = self.registry.register(None, '팀 작업', ['claude'])
        paths = set()
        for reg in (first, other):
            report = self.report(project_id=reg['project_id'], project_name=reg['project_name'])
            path = self.vault / _publish(self.vault, report)['note_path']
            self.assertEqual(path.parent, self.note.parent)
            paths.add(path)
        self.assertEqual(len(paths), 2)

    def test_refresh_uses_actual_project_only_without_writing_records_or_leaking_bodies(self):
        for key, title in [('one', '개발 [[악성]] %% <!-- hidden -->'), ('two', None)]:
            source = dict(self.source(key), session_id=key, conversation_title=title)
            source['messages'][0]['text'] = 'PRIVATE-BODY-' + key
            self.store.append(encoded(source), source)
        self.registry.register(None, '다른 프로젝트', ['claude'])
        def originals():
            return {p: p.read_bytes() for p in self.vault.rglob('*') if p.is_file()}
        before = originals()
        result = refresh_capture_note(self.vault, self.pid)
        self.assertEqual(result['chat_count'], 2)
        self.assertTrue(result['changed'])
        after = originals()
        text = after.pop(self.note).decode()
        self.assertEqual(after, before)
        self.assertIn('개발', text)
        for private in ('PRIVATE-BODY', '다른 프로젝트', '[[악성]]', '<!-- hidden -->', '%%'):
            self.assertNotIn(private, text)
