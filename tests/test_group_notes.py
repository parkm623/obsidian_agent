"""Explicit Obsidian controls, optimistic edits and original-chat isolation."""
import os
from unittest.mock import patch

from obsidian_agent.conversation_access import link_continuation
from obsidian_agent.conversation_catalog import conversation_key
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_io import encoded
from obsidian_agent.record_views import project_records
from tests.record_helpers import RecordCase


class GroupNoteTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))
        from obsidian_agent import group_notes
        self.api = group_notes
        self.pid = self.reg['project_id']
        self.groups = ProjectGroups(self.vault)
        self.note = self.vault / '프로젝트 그룹/그룹 관리.md'
        self.whole = dict(project_id=self.pid, mode='all')

    def add(self, session, title):
        src = dict(self.source(session), session_id=session, conversation_title=title)
        src['messages'][0]['text'] = 'PRIVATE-BODY-' + session
        self.store.append(encoded(src), src)
        return conversation_key(src)

    def select(self, *ids):
        return dict(project_id=self.pid, mode='selected', source_conversation_ids=list(ids))

    def refresh(self):
        return self.api.refresh_group_note(self.vault)

    def edit(self, old, new):
        raw = self.note.read_bytes()
        self.assertIn(old.encode(), raw)
        self.note.write_bytes(raw.replace(old.encode(), new.encode(), 1))

    def preview(self):
        return self.api.preview_group_note_changes(self.vault)

    def apply(self, preview):
        return self.api.apply_group_note_changes(self.vault, preview['preview_token'])

    def test_selected_titles_and_safe_native_links_only_never_bodies(self):
        parent = self.add('a', '외부 제목')
        child = self.add('b', '선택한 자식')
        single = self.add('c', '독립 채팅')
        untitled = self.add('d', None)
        link_continuation(self.vault, self.pid, child, parent)
        self.groups.create('관리 [[evil]]', [self.select(child, single, untitled)])
        self.refresh()
        raw = self.note.read_bytes()
        text = raw.decode()
        self.assertIn('선택한 자식', text)
        self.assertIn('[[projects/demo/대화/독립 채팅|', text)
        for marker in ['PRIVATE-BODY', '외부 제목', '[[evil]]', '[[projects/demo/프로젝트']:
            self.assertNotIn(marker, text)
        self.refresh()
        self.assertEqual(self.note.read_bytes(), raw)
        self.assertFalse(self.preview()['can_apply'])

    def test_checkboxes_rename_remove_one_chat_choose_default_and_preserve_memo(self):
        a, b = self.add('a', '첫 채팅'), self.add('b', '둘째 채팅')
        group = self.groups.create('기존', [self.select(a, b)])
        self.refresh()
        memo = '\r\n## 내 생각\r\n- [x] 그룹 삭제\r\n메모 🧪\r\n'.encode()
        self.note.write_bytes(self.note.read_bytes().replace(b'\n', b'\r\n') + memo)
        self.edit('## 기존', '## 새 이름')
        self.edit('- [ ] 기본 그룹', '- [x] 기본 그룹')
        self.edit('- [x] Codex', '- [ ] Codex')
        prior = self.groups.path.read_bytes()
        preview = self.preview()
        self.assertTrue(preview['can_apply'])
        self.assertIn('새 이름', str(preview['changes']))
        self.assertEqual(self.groups.path.read_bytes(), prior)
        self.assertTrue(self.apply(preview)['applied'])
        actual = self.groups.get(group['group_id'])
        self.assertEqual(actual['name'], '새 이름')
        self.assertEqual(actual['members'][0]['source_conversation_ids'], [b])
        self.assertTrue(actual['members'][0]['is_default'])
        self.assertTrue(self.note.read_bytes().endswith(memo))
        self.assertFalse(self.preview()['can_apply'])
        self.assertNotIn('첫 채팅', self.note.read_text(encoding='utf-8'))
        self.refresh()
        self.assertTrue(self.note.read_bytes().endswith(memo))

    def test_note_create_add_project_by_id_unlink_then_delete(self):
        self.refresh()
        self.assertFalse(self.groups.path.exists())
        self.edit('- 새 그룹 이름', '- 새 그룹 이름 디자인')
        self.apply(self.preview())
        gid = self.groups.list()[0]['group_id']
        self.edit('- 추가할 항목', '- 추가할 항목 ' + self.pid + ' 전체')
        self.apply(self.preview())
        self.assertEqual(self.groups.get(gid)['members'][0]['mode'], 'all')
        self.edit('- [x] demo', '- [ ] demo')
        self.apply(self.preview())
        self.assertEqual(self.groups.get(gid)['members'], [])
        self.edit('- [ ] 그룹 삭제', '- [x] 그룹 삭제')
        self.apply(self.preview())
        self.assertEqual(self.groups.list(), [])
        self.assertEqual(self.registry.get(self.pid), self.reg)

    def test_individual_add_by_id_and_no_implicit_expansion(self):
        a, b = self.add('a', 'A'), self.add('b', 'B')
        gid = self.groups.create('연구', [self.select(a)])['group_id']
        self.refresh()
        self.edit('- 추가할 항목', '- 추가할 항목 ' + self.pid + ' ' + b)
        self.apply(self.preview())
        self.assertEqual(self.groups.get(gid)['members'][0]['source_conversation_ids'], [a, b])
        self.edit('- 추가할 항목', '- 추가할 항목 ' + self.pid + ' 전체')
        with self.assertRaises(ValueError):
            self.preview()
        self.assertEqual(self.groups.get(gid)['members'][0]['mode'], 'selected')

    def test_project_link_stopped_status_and_external_default_change(self):
        self.add('x', '채팅')
        project_records(self.vault, self.pid)
        gid = self.groups.create('연구', [self.whole])['group_id']
        self.refresh()
        self.assertIn('[[projects/demo/프로젝트|', self.note.read_text(encoding='utf8'))
        self.groups.set_default(self.pid, gid)
        with self.assertRaises(ValueError):
            self.preview()
        self.refresh()
        self.assertIn('[x] 기본 그룹', self.note.read_text(encoding='utf8'))
        self.registry.set_enabled(self.pid, False, self.reg['revision'])
        self.refresh()
        self.assertIn('중지', self.note.read_text(encoding='utf8'))
        self.assertNotIn('[[projects/', self.note.read_text(encoding='utf8'))

    def test_refresh_and_apply_never_clobber_edits_or_accept_stale_preview(self):
        gid = self.groups.create('기존', [self.whole])['group_id']
        self.refresh()
        self.edit('## 기존', '## 수정')
        preview = self.preview()
        self.edit('## 수정', '## 다시 수정')
        raw = self.note.read_bytes()
        with self.assertRaises(ValueError):
            self.apply(preview)
        with self.assertRaises(ValueError):
            self.refresh()
        self.assertEqual(self.note.read_bytes(), raw)
        preview = self.preview()
        self.groups.set_default(self.pid, gid)
        with self.assertRaises(ValueError):
            self.apply(preview)
        self.assertEqual(self.groups.get(gid)['name'], '기존')
        self.assertEqual(self.note.read_bytes(), raw)

    def test_foreign_note_or_unrecognized_changes_are_preserved(self):
        self.note.parent.mkdir()
        self.note.write_bytes(b'user file')
        with self.assertRaises(ValueError):
            self.refresh()
        self.assertEqual(self.note.read_bytes(), b'user file')
        self.note.rename(self.note.with_name('memo.md'))
        self.refresh()
        self.edit('# 프로젝트 그룹', '# edited instructions')
        with self.assertRaises(ValueError):
            self.preview()
        with self.assertRaises(ValueError):
            self.refresh()
        self.assertFalse(self.groups.path.exists())

    def test_invalid_two_defaults_and_atomic_save_failure_preserve_original(self):
        self.groups.create('A', [self.whole])
        self.groups.create('B', [self.whole])
        self.refresh()
        prior = self.groups.path.read_bytes()
        self.edit('- [ ] 기본 그룹', '- [x] 기본 그룹')
        valid = self.note.read_bytes()
        self.edit('- [ ] 기본 그룹', '- [x] 기본 그룹')
        with self.assertRaises(ValueError):
            self.preview()
        self.note.write_bytes(valid)
        preview = self.preview()
        with patch.object(ProjectGroups, '_save', side_effect=OSError('disk full')), self.assertRaises(OSError):
            self.apply(preview)
        self.assertEqual(self.groups.path.read_bytes(), prior)
        self.assertEqual(self.note.read_bytes(), valid)

    def test_disallow_simultaneous_removal_and_default_assignment(self):
        self.groups.create('g', [self.whole])
        self.refresh()
        self.edit('- [x] demo', '- [ ] demo')
        self.edit('[ ] 기본 그룹', '[x] 기본 그룹')
        with self.assertRaises(ValueError):
            self.preview()

    def test_refresh_discards_link_when_file_content_is_replaced(self):
        cid = self.add('one', '선택된 채팅')
        self.add('other', '무관한 채팅')
        project_records(self.vault, self.pid)
        self.groups.create('g', [self.select(cid)])
        self.refresh()
        self.assertIn('[[projects/', self.note.read_text(encoding='utf8'))
        folder = self.store.area / '대화'
        (folder / '선택된 채팅.md').write_bytes((folder / '무관한 채팅.md').read_bytes())
        self.refresh()
        self.assertNotIn('[[projects/', self.note.read_text(encoding='utf8'))

    def test_service_metadata_cannot_inject_controls_into_the_editor(self):
        src = dict(self.source('bad-label'), service='custom\n- [x] 그룹 삭제', conversation_title='자료')
        self.store.append(encoded(src), src)
        self.groups.create('업무', [self.select(conversation_key(src))])
        self.refresh()
        self.assertNotIn('\n- [x] 그룹 삭제', self.note.read_text(encoding='utf8'))
        self.assertFalse(self.preview()['can_apply'])
