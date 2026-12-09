from tests.record_helpers import RecordCase
from obsidian_agent.project_notes import ProjectNotes
from obsidian_agent.record_views import project_records


class NotesTests(RecordCase):
    def test_topic_decision_and_edit_survive_rebuild(self):
        row = self.store.append(b'{}', self.source())
        project_records(self.vault, self.reg['project_id'])
        notes = ProjectNotes(self.vault, self.reg['project_id'])
        topic = notes.create_topic('보존')
        decision = notes.record_decision('Keep originals', [{'record_id': row['record_id'], 'message_id': 'm1'}])
        changed = notes.update_links(topic['path'], [decision['path']], topic['content_hash'])
        text = (self.vault / topic['path']).read_bytes()
        self.assertIn(b'[[', text)
        project_records(self.vault, self.reg['project_id'])
        self.store.rebuild_index()
        self.assertEqual((self.vault / topic['path']).read_bytes(), text)
        with self.assertRaises(ValueError):
            notes.update_links(topic['path'], [], topic['content_hash'])
        notes.update_links(topic['path'], [], changed['content_hash'])

    def test_missing_sources_and_outside_links_rejected(self):
        notes = ProjectNotes(self.vault, self.reg['project_id'])
        with self.assertRaises(ValueError):
            notes.record_decision('No source', [])
        topic = notes.create_topic('test')
        with self.assertRaises(ValueError):
            notes.update_links(topic['path'], ['../other.md'], topic['content_hash'])
