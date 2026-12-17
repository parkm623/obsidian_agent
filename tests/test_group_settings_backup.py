"""Group settings are portable only between vaults with the same registered sources."""
import os
import shutil
from pathlib import Path
from unittest.mock import patch

from obsidian_agent.conversation_access import list_source_conversations
from obsidian_agent.message_search import read_group_message_context, search_group_messages
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_io import digest, encoded, read_json
from obsidian_agent.search_scope import read_group_conversation
from tests.record_helpers import RecordCase


def contents(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob('*') if p.is_file()}


class GroupSettingsBackupTests(RecordCase):
    def setUp(self):
        super().setUp()
        from obsidian_agent import group_backup
        self.api = group_backup
        self.pid = self.reg['project_id']
        self.groups = ProjectGroups(self.vault)
        self.file = self.root / 'groups.json'
        src = dict(self.source(), kind='model_relay', client='mcp-chat', service='claude',
                   session_id='private-session', conversation_title='private-title')
        src['messages'][0]['text'] = 'private-body' * 60
        self.row = self.store.append(encoded(src), src)
        self.cid = list_source_conversations(self.vault, self.pid)[0]['source_conversation_id']
        member = dict(project_id=self.pid, mode='selected', source_conversation_ids=[self.cid])
        self.group = self.groups.create('선택 대화', [member])
        self.gid = self.group['group_id']
        self.groups.set_default(self.pid, self.gid)

    def export(self):
        return self.api.export_group_settings(self.vault, str(self.file))

    def preview(self):
        return self.api.preview_group_restore(self.vault, str(self.file))

    def assert_rejected(self, token):
        before = contents(self.vault)
        with self.assertRaises(ValueError):
            self.api.restore_group_settings(self.vault, str(self.file), token)
        self.assertEqual(contents(self.vault), before)

    def test_export_and_preview_are_read_only_and_never_export_source_details(self):
        before = contents(self.vault)
        report = self.export()
        self.assertEqual(report['path'], str(self.file))
        self.assertEqual(report['sha256'], digest(self.file.read_bytes()))
        saved = read_json(self.file)
        self.assertEqual(saved['settings'], read_json(self.groups.path))
        self.assertEqual(saved['settings']['defaults'], {self.pid: self.gid})
        preview = self.preview()
        self.assertTrue(preview['can_restore'])
        self.assertEqual(preview['changes']['unchanged'], [self.gid])
        for marker in ('private-body', 'private-title', 'private-session', str(self.repo), self.row['raw_path']):
            self.assertNotIn(marker, str((saved, report, preview)))
        self.assertEqual(contents(self.vault), before)

    def test_replacement_previews_deletions_and_undo_restores_previous_defaults(self):
        other = self.groups.create('전체', [dict(project_id=self.pid, mode='all')])
        self.export()
        self.groups.delete(other['group_id'], other['revision'])
        self.groups.update(self.gid, self.group['revision'], name='이전 이름')
        extra = self.groups.create('제거될 그룹', [dict(project_id=self.pid, mode='all')])
        self.groups.set_default(self.pid, extra['group_id'])
        original_records = contents(self.store.area)
        registration = self.registry.path.read_bytes()
        preview = self.preview()
        self.assertEqual(preview['changes']['added'], [other['group_id']])
        self.assertEqual(preview['changes']['updated'], [self.gid])
        self.assertEqual(preview['changes']['removed'], [extra['group_id']])
        for name in ('선택 대화', '이전 이름', '전체', '제거될 그룹'):
            self.assertIn(name, str(preview['group_changes']))
        result = self.api.restore_group_settings(self.vault, str(self.file), preview['preview_token'])
        self.assertTrue(result['restored'])
        self.assertEqual(self.groups.resolve(project_id=self.pid)['group_id'], self.gid)
        self.assertEqual(self.groups.get(self.gid)['members'][0]['source_conversation_ids'], [self.cid])
        self.assertEqual(self.groups.get(other['group_id'])['members'][0]['mode'], 'all')
        self.assertEqual(len(self.groups.list()), 2)
        undo = result['rollback_path']
        self.assertTrue(Path(undo).is_relative_to(self.vault / '.obsidian_agent'))
        token = self.api.preview_group_restore(self.vault, undo)['preview_token']
        self.api.restore_group_settings(self.vault, undo, token)
        self.assertEqual(self.groups.resolve(project_id=self.pid)['group_id'], extra['group_id'])
        self.assertEqual(self.groups.get(self.gid)['name'], '이전 이름')
        self.assertEqual(self.registry.path.read_bytes(), registration)
        self.assertEqual(contents(self.store.area), original_records)

    def test_restore_refreshes_revisions_even_when_input_matches_current_settings(self):
        self.export()
        args = self.vault, self.gid, self.pid, self.cid
        cursor = read_group_conversation(*args, max_chars=512)['next_cursor']
        self.assertTrue(cursor)
        hit, = search_group_messages(self.vault, 'private', group_id=self.gid)['results']
        token = self.preview()['preview_token']
        self.api.restore_group_settings(self.vault, str(self.file), token)
        self.assertNotEqual(self.groups.get(self.gid)['revision'], self.group['revision'])
        with self.assertRaises(ValueError):
            read_group_conversation(*args, cursor=cursor)
        with self.assertRaises(ValueError):
            read_group_message_context(*args, hit['hit_id'])
        self.assert_rejected(token)

    def test_preview_names_the_selected_chat_replaced_even_when_counts_match(self):
        self.export()
        src = dict(self.row['source'], session_id='another-session')
        self.store.append(encoded(src), src)
        ids = {item['source_conversation_id'] for item in list_source_conversations(self.vault, self.pid)}
        other, = ids - {self.cid}
        member = dict(project_id=self.pid, mode='selected', source_conversation_ids=[other])
        self.groups.update(self.gid, self.group['revision'], members=[member])
        change, = self.preview()['group_changes']
        self.assertEqual(change['action'], 'updated')
        self.assertEqual(change['before']['members'], [member])
        self.assertEqual(change['after']['members'], [dict(member, source_conversation_ids=[self.cid])])
        self.assertNotIn('private-', str(change))

    def test_restore_damaged_settings_preserves_exact_bytes_and_requires_a_fresh_preview(self):
        self.export()
        self.groups.path.write_bytes(b'{"groups":')
        old = self.preview()
        damaged = b'\xff\x00broken content\r\n'
        self.groups.path.write_bytes(damaged)
        self.assert_rejected(old['preview_token'])
        before = contents(self.vault)
        preview = self.preview()
        self.assertEqual(contents(self.vault), before)
        self.assertTrue(preview['can_restore'])
        warning, = preview['warnings']
        self.assertEqual(warning, dict(status='current_settings_invalid', sha256=digest(damaged),
                                       action='replace_all'))
        self.assertNotIn('broken content', str(preview))
        self.assertEqual(preview['changes']['added'], [self.gid])
        result = self.api.restore_group_settings(self.vault, str(self.file), preview['preview_token'])
        self.assertTrue(result['restored'])
        self.assertIsNone(result['rollback_path'])
        saved = Path(result['damaged_path'])
        self.assertTrue(saved.is_relative_to(self.vault / '.obsidian_agent'))
        self.assertEqual(saved.suffix, '.damaged')
        self.assertEqual(saved.read_bytes(), damaged)
        self.assertEqual(self.groups.resolve(project_id=self.pid)['group_id'], self.gid)
        with self.assertRaises(ValueError):
            self.api.preview_group_restore(self.vault, str(saved))

    def test_restore_of_damaged_settings_rechecks_current_file_inside_lock(self):
        self.export()
        self.groups.path.write_bytes(b'{}')
        preview = self.preview()
        original = self.api._check_sources

        def edit_during_verification(*args):
            self.groups.path.write_bytes(b'changed during verification')
            return original(*args)

        with patch.object(self.api, '_check_sources', side_effect=edit_during_verification):
            with self.assertRaises(ValueError):
                self.api.restore_group_settings(self.vault, str(self.file), preview['preview_token'])
        self.assertEqual(self.groups.path.read_bytes(), b'changed during verification')
        self.assertFalse(list(self.vault.rglob('*.damaged')))

    def test_recovery_never_ignores_path_restrictions_or_a_failed_safety_copy(self):
        self.export()
        self.groups.path.write_bytes(b'')
        token = self.preview()['preview_token']
        before = contents(self.vault)
        for target in (self.file.parent, self.groups.path):
            with self.subTest(target=target), patch.object(Path, 'is_symlink', lambda path: path == target):
                with self.assertRaises(ValueError):
                    self.preview()
                with self.assertRaises(ValueError):
                    self.api.restore_group_settings(self.vault, str(self.file), token)
        with patch.object(self.api, 'guarded_atomic', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.api.restore_group_settings(self.vault, str(self.file), token)
        self.assertEqual(contents(self.vault), before)

    def test_changed_settings_file_registration_or_selected_source_expire_the_preview(self):
        self.export()
        token = self.preview()['preview_token']
        self.groups.set_default(self.pid, None)
        self.assert_rejected(token)
        token = self.preview()['preview_token']
        other = self.root / 'other.json'
        self.api.export_group_settings(self.vault, str(other))
        other.replace(self.file)
        self.assert_rejected(token)
        token = self.preview()['preview_token']
        src = dict(self.row['source'], messages=[dict(self.row['source']['messages'][0], text='correction')])
        self.store.append(encoded(src), src)
        self.assert_rejected(token)
        token = self.preview()['preview_token']
        self.registry.set_enabled(self.pid, False, self.reg['revision'])
        self.assert_rejected(token)
        stopped = self.preview()
        self.assertTrue(stopped['can_restore'])
        self.assertIn('project_stopped', [w['status'] for w in stopped['warnings']])
        self.api.restore_group_settings(self.vault, str(self.file), stopped['preview_token'])
        self.assertFalse(self.registry.get(self.pid)['enabled'])

    def test_no_partial_restore_when_project_or_chat_is_missing(self):
        self.groups.create('empty')
        self.export()
        target = self.root / 'new-vault'
        target.mkdir()
        for status in ('project_missing', 'source_missing'):
            before = contents(target)
            preview = self.api.preview_group_restore(target, str(self.file))
            self.assertFalse(preview['can_restore'])
            self.assertIn(status, [w['status'] for w in preview['blockers']])
            with self.assertRaises(ValueError):
                self.api.restore_group_settings(target, str(self.file), preview['preview_token'])
            self.assertEqual(contents(target), before)
            if status == 'project_missing':
                (target / '.obsidian_agent').mkdir()
                shutil.copyfile(self.registry.path, target / '.obsidian_agent/projects.json')
        shutil.copytree(self.store.area, target / self.store.area.relative_to(self.vault))
        token = self.api.preview_group_restore(target, str(self.file))['preview_token']
        result = self.api.restore_group_settings(target, str(self.file), token)
        self.assertIsNone(result['rollback_path'])
        self.assertEqual(len(ProjectGroups(target).list()), 2)

    def test_late_merge_and_damaged_sources_block_restore(self):
        self.export()
        url = 'https://claude.ai/chat/11111111-1111-4111-8111-111111111111'
        src = dict(self.row['source'], session_id='different', conversation_url=url)
        self.store.append(encoded(src), src)
        link = dict(src, session_id='private-session', kind='conversation_metadata',
                    event_name='ObservedTitle', messages=[])
        self.store.append(encoded(link), link)
        merged = self.preview()
        self.assertFalse(merged['can_restore'])
        self.assertIn('source_identity_changed', [w['status'] for w in merged['blockers']])
        self.assert_rejected(merged['preview_token'])
        (self.vault / self.row['raw_path']).write_bytes(b'broken')
        damaged = self.preview()
        self.assertFalse(damaged['can_restore'])
        self.assert_rejected(damaged['preview_token'])

    def test_export_never_overwrites_or_accepts_internal_or_relative_paths(self):
        self.file.write_bytes(b'keep')
        for path in (self.file, self.vault / 'copy.json', self.root / 'wrong.md', Path('relative.json')):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.api.export_group_settings(self.vault, str(path))
        self.assertEqual(self.file.read_bytes(), b'keep')
        with self.assertRaises(ValueError):
            self.api.preview_group_restore(self.vault, str(self.groups.path))
        self.assertFalse((self.vault / 'copy.json').exists())

    def test_only_recovery_copies_are_accepted_inside_the_vault_even_via_windows_alias(self):
        self.export()
        copy = self.vault / 'not-a-recovery-copy.json'
        copy.write_bytes(self.file.read_bytes())
        paths = [str(copy)]
        if os.name == 'nt' and copy.drive.endswith(':'):
            paths.append('\\\\?\\' + str(copy))
        for path in paths:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.api.preview_group_restore(self.vault, path)

    def test_reject_corruption_and_unexpected_settings_even_with_recomputed_checksum(self):
        self.export()
        saved = read_json(self.file)
        before = contents(self.vault)
        self.file.write_bytes(encoded(dict(saved, version=2)))
        with self.assertRaises(ValueError):
            self.preview()
        saved['settings']['defaults'] = {}
        self.file.write_bytes(encoded(saved))
        with self.assertRaises(ValueError):
            self.preview()
        saved['settings']['raw'] = 'not allowed'
        saved['sha256'] = digest(encoded(saved['settings']))
        self.file.write_bytes(encoded(saved))
        with self.assertRaises(ValueError):
            self.preview()
        self.assertEqual(contents(self.vault), before)
