from tests.record_helpers import RecordCase
from obsidian_agent.record_views import project_records, locate_message
from obsidian_agent.notes import extract_links


class ViewTests(RecordCase):
    def test_original_timestamp_and_korean_midnight(self):
        source = self.source()
        source['messages'] = [dict(source['messages'][0], message_id='early', source_time='2020-01-01T14:59:00Z'),
                              dict(source['messages'][0], message_id='late', source_time='2020-01-01T15:00:00Z')]
        row = self.store.append(b'{}', source)
        project_records(self.vault, self.reg['project_id'])
        early = locate_message(self.vault, self.reg['project_id'], row['record_id'], 'early')['note_path']
        late = locate_message(self.vault, self.reg['project_id'], row['record_id'], 'late')['note_path']
        self.assertEqual(early, late)
        body = (self.vault / early).read_text(encoding='utf-8')
        self.assertIn('2020-01-01 23:59 KST', body)
        self.assertIn('2020-01-02 00:00 KST', body)

    def test_renamed_note_navigation_uses_actual_path(self):
        row = self.store.append(b'{}', self.source())
        project_records(self.vault, self.reg['project_id'])
        target = locate_message(self.vault, self.reg['project_id'], row['record_id'], 'm1')
        path = self.vault / target['note_path']
        renamed = path.with_name('renamed.md')
        path.rename(renamed)
        project_records(self.vault, self.reg['project_id'])
        hub = (self.store.area / '프로젝트.md').read_text(encoding='utf-8')
        self.assertIn(renamed.relative_to(self.vault).with_suffix('').as_posix(), [link.split('|')[0] for link in extract_links(hub)])
        self.assertFalse(path.exists())

    def test_visible_navigation_and_regeneration(self):
        source = self.source()
        source['messages'][0]['text'] = '[[Fake]] <img src="https://example.invalid/a">\n```\ncode\n```'
        row = self.store.append(b'{}', source)
        result = project_records(self.vault, self.reg['project_id'])
        self.assertTrue(result['written'])
        target = locate_message(self.vault, self.reg['project_id'], row['record_id'], 'm1')
        path = self.vault / target['note_path']
        text = path.read_text(encoding='utf-8')
        self.assertIn('\\[\\[Fake\\]\\]', text)
        self.assertEqual(self.store.read(row['record_id'])[0]['source']['messages'][0]['text'], source['messages'][0]['text'])
        self.assertNotIn('Fake', extract_links(text))
        path.write_text(text + '\nMy annotation\n', encoding='utf-8')
        newer = self.source('t2')
        self.store.append(b'{"new":true}', newer)
        project_records(self.vault, self.reg['project_id'])
        self.assertIn('My annotation', path.read_text(encoding='utf-8'))
        self.assertEqual(project_records(self.vault, self.reg['project_id'])['written'], [])
        self.assertTrue((self.store.area / '프로젝트.md').exists())

    def test_manual_edit_conflict_and_deleted_view_recovery(self):
        row = self.store.append(b'{}', self.source())
        project_records(self.vault, self.reg['project_id'])
        target = locate_message(self.vault, self.reg['project_id'], row['record_id'], 'm1')
        path = self.vault / target['note_path']
        path.write_text('manual replacement', encoding='utf-8')
        self.assertTrue(project_records(self.vault, self.reg['project_id'])['conflicts'])
        self.assertEqual(path.read_text(), 'manual replacement')
        path.unlink()
        self.assertTrue(project_records(self.vault, self.reg['project_id'])['written'])
        self.assertEqual(self.store.read(row['record_id'])[1], b'{}')
