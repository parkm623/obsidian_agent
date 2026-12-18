"""Exercise the Obsidian picker with exact source identities and real Markdown edits."""
import os
from unittest.mock import patch

from obsidian_agent.conversation_catalog import conversation_key
from obsidian_agent.group_notes import NOTE, apply_group_note_changes, preview_group_note_changes, refresh_group_note
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_io import encoded
from obsidian_agent.record_store import RecordStore
from tests.record_helpers import RecordCase


class PickerTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))
        self.pid = self.reg['project_id']
        self.other = self.registry.register(None, '다른 프로젝트', ['claude'])['project_id']
        self.note = self.vault / NOTE
        self.groups = ProjectGroups(self.vault)
        self.a = self.add(self.pid, 'one', '동일 제목')
        self.b = self.add(self.pid, 'two', '동일 제목', 'claude')
        self.c = self.add(self.other, 'three', '다른 제목', 'claude')

    def add(self, pid, key, title, client='codex'):
        src = dict(self.source(key), client=client, session_id=key, conversation_title=title)
        src['messages'][0]['text'] = 'NO-BODY-' + key
        RecordStore(self.vault, pid).append(encoded(src), src)
        return conversation_key(src)

    def edit(self, old, new):
        raw = self.note.read_bytes()
        self.assertIn(old.encode(), raw)
        self.note.write_bytes(raw.replace(old.encode(), new.encode(), 1))

    def refresh(self, *ids):
        return refresh_group_note(self.vault, picker_project_ids=list(ids))

    def select(self, label):
        self.edit('- [ ] ' + label, '- [x] ' + label)

    def confirm(self):
        draft = self.note.read_bytes()
        report = preview_group_note_changes(self.vault)
        self.assertTrue(report['can_apply'])
        self.assertEqual(self.note.read_bytes(), draft)
        apply_group_note_changes(self.vault, report['preview_token'])
        self.assertFalse(preview_group_note_changes(self.vault)['can_apply'])
        return report['changes']

    def test_cross_project_create_with_persistent_numbers_no_body_or_change_to_originals(self):
        def originals():
            return {p: p.read_bytes() for p in (self.vault / 'projects').rglob('*') if p.is_file()}
        before = originals()
        self.assertEqual(self.refresh(self.pid, self.other)['picker_chat_count'], 3)
        self.assertTrue(self.note.read_bytes().startswith(b'<!-- obsidian-agent:groups v2 '))
        self.edit('- 새 그룹 이름', '- 새 그룹 이름 통합')
        self.select('1-1 · Claude')
        self.select('2-1 · Claude')
        self.assertFalse(self.groups.path.exists())
        changes = self.confirm()
        self.assertIn(self.b, str(changes))
        self.assertNotIn(self.a, str(changes))
        group, = self.groups.list()
        members = self.groups.get(group['group_id'])['members']
        self.assertEqual({m['project_id']: m['source_conversation_ids'] for m in members},
                         {self.pid: [self.b], self.other: [self.c]})
        self.assertEqual(originals(), before)
        self.assertIn('1-1', self.note.read_text(encoding='utf8'))
        self.assertNotIn('NO-BODY-', self.note.read_text(encoding='utf8'))
        self.select('추가할 그룹 · 통합')
        self.select('1-2 · Codex')
        self.confirm()
        self.assertEqual(self.groups.get(group['group_id'])['members'][0]['source_conversation_ids'],
                         [self.b, self.a])

    def test_only_current_rows_even_if_new_chat_arrives_after_checking_all(self):
        self.refresh(self.pid)
        self.assertNotIn('다른 제목', self.note.read_text(encoding='utf8'))
        self.edit('- 새 그룹 이름', '- 새 그룹 이름 고정')
        self.select('이 프로젝트의 현재 목록 모두 선택')
        self.add(self.pid, 'late', '나중')
        self.confirm()
        group, = self.groups.list()
        member, = self.groups.get(group['group_id'])['members']
        self.assertEqual(member['mode'], 'selected')
        self.assertCountEqual(member['source_conversation_ids'], [self.a, self.b])
        refresh_group_note(self.vault)
        self.assertIn('1-3 · Codex · 나중', self.note.read_text(encoding='utf8'))
        self.refresh()
        self.assertTrue(self.note.read_bytes().startswith(b'<!-- obsidian-agent:groups v1 '))
        self.assertNotIn('나중', self.note.read_text(encoding='utf8'))

    def test_select_all_extends_partial_group_and_does_not_add_duplicates(self):
        group = self.groups.create('기존', [dict(project_id=self.pid, mode='selected',
                                             source_conversation_ids=[self.b])])
        self.refresh(self.pid)
        self.select('추가할 그룹 · 기존')
        self.select('이 프로젝트의 현재 목록 모두 선택')
        change, = self.confirm()
        self.assertEqual(change['source_conversation_ids'], [self.a])
        self.assertEqual(change['numbers'], ['1-2'])
        self.assertEqual(self.groups.get(group['group_id'])['members'][0]['source_conversation_ids'],
                         [self.b, self.a])
        self.select('추가할 그룹 · 기존')
        self.select('이 프로젝트의 현재 목록 모두 선택')
        self.assertFalse(preview_group_note_changes(self.vault)['can_apply'])

    def test_explicit_scope_no_automatic_titles_and_no_markdown_injection(self):
        self.add(self.pid, 'private', None)
        self.add(self.pid, 'inject', '[[malicious]] <!-- oa:pick --> %%')
        refresh_group_note(self.vault)
        self.assertNotIn('동일 제목', self.note.read_text(encoding='utf8'))
        self.refresh(self.pid)
        text = self.note.read_text(encoding='utf8')
        for marker in ('NO-BODY', '[[malicious]]', '<!-- oa:pick -->', '다른 제목', '%%'):
            self.assertNotIn(marker, text)
        self.assertIn('제목 미수집', text)
        self.assertFalse(preview_group_note_changes(self.vault)['can_apply'])
        for bad in (['unknown'], [self.pid, self.pid], self.pid):
            with self.assertRaises(ValueError):
                refresh_group_note(self.vault, picker_project_ids=bad)
        self.assertEqual(self.note.read_text(encoding='utf8'), text)

    def test_default_refresh_excludes_stopped_project_and_preserves_crlf_and_memo(self):
        self.refresh(self.pid, self.other)
        original = self.note.read_bytes()
        memo = '## 메모\r\n- [x] 1-1 · Claude\r\n'.encode()
        self.note.write_bytes(original.replace(b'\n', b'\r\n') + memo)
        self.assertFalse(refresh_group_note(self.vault)['changed'])
        reg = self.registry.get(self.other)
        self.registry.set_enabled(self.other, False, reg['revision'])
        result = refresh_group_note(self.vault)
        self.assertEqual(result['picker_project_ids'], [self.pid])
        self.assertEqual(result['picker_chat_count'], 2)
        self.assertNotIn('다른 제목', self.note.read_text(encoding='utf8'))
        self.assertTrue(self.note.read_bytes().endswith(memo))
        self.assertFalse(preview_group_note_changes(self.vault)['can_apply'])

    def test_unchecked_target_ambiguous_target_and_modified_label_fail_closed(self):
        self.groups.create('기존')
        self.refresh(self.pid)
        self.select('1-1 · Claude')
        with self.assertRaises(ValueError):
            preview_group_note_changes(self.vault)
        self.select('추가할 그룹 · 기존')
        self.edit('- 새 그룹 이름', '- 새 그룹 이름 새것')
        with self.assertRaises(ValueError):
            preview_group_note_changes(self.vault)
        self.edit('- 새 그룹 이름 새것', '- 새 그룹 이름')
        self.assertTrue(preview_group_note_changes(self.vault)['can_apply'])
        self.edit('1-1 · Claude', '1-2 · Claude')
        with self.assertRaises(ValueError):
            preview_group_note_changes(self.vault)
        with self.assertRaises(ValueError):
            refresh_group_note(self.vault)

    def test_stale_preview_disabled_project_and_changed_chat_reference_rejected(self):
        self.refresh(self.pid)
        self.edit('- 새 그룹 이름', '- 새 그룹 이름 범위')
        self.select('1-1 · Claude')
        preview = preview_group_note_changes(self.vault)
        self.select('1-2 · Codex')
        with self.assertRaises(ValueError):
            apply_group_note_changes(self.vault, preview['preview_token'])
        with patch('obsidian_agent.project_groups.chat_reference',
                   return_value=dict(source_conversation_id=self.b, session_hash='a' * 64, anchor_record_id='0' * 32)):
            with self.assertRaises(ValueError):
                preview_group_note_changes(self.vault)
        self.registry.set_enabled(self.pid, False, self.reg['revision'])
        with self.assertRaises(ValueError):
            preview_group_note_changes(self.vault)
        self.assertFalse(self.groups.path.exists())

    def test_picker_cannot_expand_whole_project_or_change_during_deletion(self):
        self.groups.create('기존', [dict(project_id=self.pid, mode='all')])
        self.refresh(self.pid)
        self.select('추가할 그룹 · 기존')
        self.select('1-1 · Claude')
        with self.assertRaises(ValueError):
            preview_group_note_changes(self.vault)
        self.select('그룹 삭제')
        with self.assertRaises(ValueError):
            preview_group_note_changes(self.vault)
