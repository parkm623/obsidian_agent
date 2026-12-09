from pathlib import Path
from unittest.mock import patch
from tests.record_helpers import RecordCase
from obsidian_agent.record_views import project_records, locate_message
from obsidian_agent.project_notes import ProjectNotes
from obsidian_agent.notes import extract_tags


class DailyLayoutTests(RecordCase):
    def test_manifest_failure_retains_full_recovery_snapshot(self):
        row = self.store.append(b'{}', self.source())
        project_records(self.vault, self.reg['project_id'])
        path = self.vault / locate_message(self.vault, self.reg['project_id'], row['record_id'], 'm1')['note_path']
        before = path.read_bytes()
        self.store.append(b'next', self.source('next'))
        with patch('obsidian_agent.record_views.atomic', side_effect=OSError('manifest failure')):
            with self.assertRaises(OSError):
                project_records(self.vault, self.reg['project_id'])
        copies = list(self.store._path('manual-backups').glob('*.md'))
        self.assertIn(before, [p.read_bytes() for p in copies])

    def test_seven_sessions_have_separate_notes_with_stable_sources(self):
        rows = []
        for i in range(7):
            source = self.source(str(i))
            source['session_id'] = 'session-' + str(i)
            source['messages'][0]['text'] = 'session text ' + str(i)
            rows.append(self.store.append(str(i).encode(), source))
        project_records(self.vault, self.reg['project_id'])
        paths = {locate_message(self.vault, self.reg['project_id'], r['record_id'], 'm1')['note_path'] for r in rows}
        self.assertEqual(len(paths), 7)
        for i, row in enumerate(rows):
            location = locate_message(self.vault,self.reg['project_id'],row['record_id'],'m1')
            text = (self.vault / location['note_path']).read_text(encoding='utf-8')
            self.assertIn('session text ' + str(i), text)
            self.assertIn('record-map', extract_tags(text))

    def test_repeated_generation_keeps_only_distinct_manual_notes(self):
        row = self.store.append(b'{}', self.source())
        project_records(self.vault, self.reg['project_id'])
        path = self.vault / locate_message(self.vault, self.reg['project_id'], row['record_id'], 'm1')['note_path']
        path.write_text(path.read_text(encoding='utf-8') + '\n내가 쓴 메모\n', encoding='utf-8')
        for i in range(5):
            self.store.append(str(i).encode(), self.source('next-' + str(i)))
            project_records(self.vault, self.reg['project_id'])
        copies = list(self.store._path('manual-backups').glob('*.md'))
        self.assertLessEqual(len(copies), 1)
        self.assertIn('내가 쓴 메모', path.read_text(encoding='utf-8'))
        snapshots = list(self.store._path('manual-fragments').glob('*.md'))
        self.assertEqual(len(snapshots), 1)
        self.assertNotIn('hello', snapshots[0].read_text(encoding='utf-8'))

    def test_readable_map_nodes_and_stable_topic_identity(self):
        row = self.store.append(b'{}', self.source())
        project_records(self.vault, self.reg['project_id'])
        notes = ProjectNotes(self.vault, self.reg['project_id'])
        topic = notes.create_topic('대화 원문 보존')
        decision = notes.record_decision('원문을 보존한다', [{'record_id': row['record_id'], 'message_id': 'm1'}])
        self.assertEqual(Path(topic['path']).stem, '대화 원문 보존')
        self.assertIn('원문을 보존한다', Path(decision['path']).stem)
        for note in (topic, decision):
            self.assertIn('record-map', extract_tags((self.vault / note['path']).read_text(encoding='utf-8')))
        moved = self.vault / topic['path']
        moved.rename(moved.with_name('내가 바꾼 이름.md'))
        self.assertTrue(notes.create_topic('대화 원문 보존')['path'].endswith('내가 바꾼 이름.md'))
