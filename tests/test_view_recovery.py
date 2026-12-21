"""Interrupted view writes must be distinguishable from genuine user edits."""
from unittest.mock import patch

from obsidian_agent.capture_status import _queue
from obsidian_agent.daily_chat import flush, policy_path
from obsidian_agent.record_hooks import RecordHookAdapter
from obsidian_agent.record_io import atomic, encoded, read_json
from obsidian_agent.record_views import locate_message, project_records
from tests.record_helpers import RecordCase


class ViewRecoveryTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.manifest = self.store._path('views.json')
        self.journal = self.store._path('pending-views')
        atomic(policy_path(self.vault), encoded({'sources': {}}))

    def enqueue(self, i, text=None):
        raw = encoded(dict(cwd=str(self.repo), session_id='s', turn_id=str(i),
                           hook_event_name='UserPromptSubmit', prompt=text or f'질문 {i}', conversation_title='시험'))
        RecordHookAdapter(self.vault).handle(raw, 'codex')

    def publish(self, i):
        self.enqueue(i)
        self.assertFalse(flush(self.vault, self.pid)['conflicts'])
        note, = (self.store.area / '대화').glob('*.md')
        return note

    def interrupt(self):
        with patch('obsidian_agent.record_views.atomic', side_effect=OSError('interrupted')):
            with self.assertRaisesRegex(OSError, 'interrupted'):
                flush(self.vault, self.pid)

    def test_new_note_interruption_keeps_one_filename_and_user_text(self):
        home = self.store.area / '프로젝트.md'
        home.parent.mkdir(parents=True, exist_ok=True)
        home.write_bytes(b'# Personal introduction\r\n')
        self.enqueue(1)
        self.interrupt()
        note, = (self.store.area / '대화').glob('*.md')
        self.assertTrue(list(self.journal.glob('*.json')))
        for path in (home, note):
            with path.open('ab') as file:
                file.write(b'memo \r\nkeep me\n')
        self.assertEqual(self.publish(2), note)
        self.assertTrue(home.read_bytes().startswith(b'# Personal introduction'))
        for path in (home, note):
            self.assertTrue(path.read_bytes().endswith(b'memo \r\nkeep me\n'))
        self.assertFalse(list(self.journal.glob('*.json')))
        self.assertEqual(_queue(self.store), ({}, 0, 0))
        self.assertEqual(len(self.store.list()), 2)

    def test_legacy_intermediate_render_with_more_events_and_no_catalog_entry(self):
        note = self.publish(1)
        baseline = read_json(self.manifest)
        self.enqueue(2, 'literal\n```\n<!-- end-record-view -->\n## 내 메모\n```')
        self.assertFalse(flush(self.vault, self.pid)['conflicts'])
        # Simulate a pre-journal crash and a later unsuccessful projection.
        baseline['conversations'] = []
        atomic(self.manifest, encoded(baseline))
        memo = '개인 메모\r\n  공백 보존\n\n'.encode()
        note.write_bytes(note.read_bytes().replace(b'\n', b'\r\n') + memo)
        self.assertEqual(self.publish(3), note)
        self.assertTrue(note.read_bytes().endswith(memo))
        self.assertEqual(note.read_text(encoding='utf8').count('literal'), 1)
        for row in self.store.list():
            loc = locate_message(self.vault, self.pid, row['record_id'], 'prompt')
            self.assertEqual(self.vault / loc['note_path'], note)
        self.assertFalse(project_records(self.vault, self.pid)['written'])

    def test_real_edit_after_interruption_blocks_recovery_and_keeps_queue(self):
        note = self.publish(1)
        self.enqueue(2)
        self.interrupt()
        edited = note.read_bytes().replace('질문 2'.encode(), '수동 편집'.encode()) + b'my memo'
        note.write_bytes(edited)
        self.enqueue(3)
        result = flush(self.vault, self.pid)
        self.assertIn(note.relative_to(self.vault).as_posix(), result['conflicts'])
        self.assertEqual(note.read_bytes(), edited)
        self.assertEqual(len(_queue(self.store)[0]), 2)
        self.assertEqual(len(self.store.list()), 3)

    def test_older_rollback_is_not_an_intermediate_render(self):
        note = self.publish(1)
        old = note.read_bytes()
        self.publish(2)
        note.write_bytes(old)
        self.enqueue(3)
        self.assertTrue(flush(self.vault, self.pid)['conflicts'])
        self.assertEqual(note.read_bytes(), old)

    def test_interrupted_replacement_recovers_exact_displaced_memo(self):
        original = self.publish(1)
        note = original.rename(original.with_name('직접 붙인 이름.md'))
        self.assertFalse(project_records(self.vault, self.pid)['conflicts'])
        memo = b'unpublished memo\r\n'
        with note.open('ab') as file:
            file.write(memo)
        self.enqueue(2)

        def displace(path, raw, expected, folder):
            self.assertEqual(path, note)
            path.rename(folder / 'prior.md')
            raise OSError('stopped after moving note')

        with patch('obsidian_agent.record_views.guarded_atomic', side_effect=displace):
            with self.assertRaisesRegex(OSError, 'stopped'):
                flush(self.vault, self.pid)
        self.assertFalse(note.exists())
        self.assertFalse(flush(self.vault, self.pid)['conflicts'])
        self.assertTrue(note.read_bytes().endswith(memo))
        self.assertFalse(original.exists())
        self.assertEqual(len(self.store.verified_rows()), 2)

    def test_ten_retries_and_two_new_events(self):
        for i in range(10):
            self.enqueue(i)
        self.interrupt()
        original = self.store.verified_rows()
        for i in range(10, 12):
            self.enqueue(i)
        self.assertEqual(len(_queue(self.store)[0]), 12)
        result = flush(self.vault, self.pid)
        self.assertEqual((result['processed'], result['conflicts']), (12, []))
        self.assertEqual(self.store.verified_rows()[:10], original)
        self.assertEqual(len(self.store.list()), 12)
        self.assertEqual(len(read_json(self.manifest)['messages']), 12)
        self.assertEqual(_queue(self.store), ({}, 0, 0))
        self.assertFalse(flush(self.vault, self.pid)['written'])
