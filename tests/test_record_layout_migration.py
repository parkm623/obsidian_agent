from pathlib import Path
from tests.record_helpers import RecordCase
from obsidian_agent.record_io import encoded, digest, atomic
from obsidian_agent.record_views import project_records, locate_message, _day
from obsidian_agent.record_layout import migrate_layout


class LayoutMigrationTests(RecordCase):
    def legacy(self, annotation=''):
        row = self.store.append(b'{}', self.source())
        day = _day(row)
        relative = f'projects/demo/대화/{day}/old-session.md'
        generated = '<!-- record-view:old -->\n# old\n<!-- end-record-view -->\n'
        atomic(self.vault / relative, (generated + '\n## 내 메모\n\n' + annotation).encode())
        atomic(self.store._path('views.json'), encoded({'schema':1,'files':{relative:{'generated':generated,'actual_path':relative}},'messages':{}}))
        title = '원문 보존'
        old_topic = self.store.area / '주제' / (digest(title.encode()) + '.md')
        atomic(old_topic, f'# 주제\n\n```text\n{title}\n```\n\n[[{relative[:-3]}]]\n<!-- managed-links -->\n<!-- end-managed-links -->\n'.encode())
        return row, self.vault / relative, old_topic

    def test_preserves_originals_annotations_and_retargets_links(self):
        row, old, topic = self.legacy('사람이 쓴 메모')
        raw_before = self.store.read(row['record_id'])[1]
        result = migrate_layout(self.vault, self.reg['project_id'])
        self.assertTrue(old.exists())  # No message identity links this legacy note to a new conversation.
        self.assertFalse(topic.exists())
        self.assertEqual(len(list((self.store.area/'대화').rglob('*.md'))),2)
        daily = locate_message(self.vault,self.reg['project_id'],row['record_id'],'m1')['note_path']
        self.assertIn('사람이 쓴 메모',old.read_text(encoding='utf-8'))
        renamed = self.store.area/'주제/원문 보존.md'
        self.assertIn(old.relative_to(self.vault).with_suffix('').as_posix(),renamed.read_text(encoding='utf-8'))
        self.assertEqual(self.store.read(row['record_id'])[1],raw_before)
        self.assertTrue(result['snapshot'])
        second=migrate_layout(self.vault,self.reg['project_id'])
        self.assertEqual(second['moved'],[])
        self.assertEqual(old.read_text(encoding='utf-8').count('사람이 쓴 메모'),1)

    def test_edited_generated_area_is_not_removed(self):
        row,old,topic=self.legacy()
        old.write_text('manual replacement',encoding='utf-8')
        with self.assertRaises(ValueError):
            migrate_layout(self.vault,self.reg['project_id'])
        self.assertEqual(old.read_text(),'manual replacement')
        self.assertTrue(topic.exists())

    def test_manual_links_move_but_literal_examples_remain(self):
        row, old, topic = self.legacy()
        link = '[[' + topic.relative_to(self.vault).with_suffix('').as_posix() + ']]'
        with old.open('a', encoding='utf-8') as handle:
            handle.write('\n' + link + '\n```text\n' + link + '\n```\n')
        migrate_layout(self.vault, self.reg['project_id'])
        daily = locate_message(self.vault, self.reg['project_id'], row['record_id'], 'm1')['note_path']
        text = old.read_text(encoding='utf-8')
        self.assertIn('[[projects/demo/주제/원문 보존|원문 보존]]', text)
        self.assertEqual(text.count(link), 1)
