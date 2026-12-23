"""Drive-only setup must not overwrite or publish anything until verified."""
from copy import deepcopy
from unittest.mock import patch

from obsidian_agent import new_pc_restore as setup
from obsidian_agent.display_numbers import numbered_sources, read_numbers
from obsidian_agent.portable_backup import rehearse
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import digest, encoded
from obsidian_agent.record_views import project_records
from obsidian_agent.search_scope import list_group_conversations
from tests.test_drive_sync import SyncCase


class NewPcRestoreTests(SyncCase):
    def setUp(self):
        super().setUp()
        self.record(self.a, 'before', '그대로\n')
        project_records(self.a, self.pid)
        numbered_sources(self.a, self.pid)
        cid = next(iter(read_numbers(self.a)[1][self.pid]))
        groups = ProjectGroups(self.a)
        self.group = groups.create('설치 확인', [dict(project_id=self.pid, mode='selected',
                                                   source_conversation_ids=[cid])])
        groups.set_default(self.pid, self.group['group_id'])
        rows = self.registry.list()
        row = rows[0]
        row['sync_notes'] = True
        del row['revision']
        row['revision'] = digest(encoded(row))
        self.registry._save(rows)
        self.area = self.registry.area(self.pid)
        self.memo = next((self.area / '대화').glob('*.md'))
        self.memo.write_bytes(self.memo.read_bytes() + '보존할 메모\r\n'.encode())
        (self.area / '노트.md').write_bytes(b'![[photo.png]]')
        (self.area / 'photo.png').write_bytes(b'\x89PNG\x00\xff')

    def start(self, **kwargs):
        self.assertEqual(self.sync(self.a, **kwargs)['note_sync']['status'], 'synced')
        self.cloud.writes.clear()
        preview = setup.inspect_drive(self.cloud)
        self.assertIn('scope', preview)
        return preview

    def restore(self, preview, notes=True):
        return setup.restore(self.cloud, preview, self.b, roots={self.pid: self.code_b},
                             note_projects=[self.pid] if notes else [])

    def test_preview_then_restore_and_resume_with_new_local_folder(self):
        preview = self.start()
        self.assertEqual(preview['scope'], 'enrolled')
        self.assertEqual(preview['projects'][self.pid]['project_name'], 'demo')
        self.assertEqual(preview['project_numbers'], {self.pid: 1})
        self.assertEqual(preview['note_projects'], [self.pid])
        self.assertEqual((preview['groups'], preview['numbers']), (1, 2))
        self.assertFalse(any('part-' in name for name in self.cloud.reads))
        self.assertFalse(any(self.b.iterdir()))
        save = self.raw(self.a)
        before = dict(self.cloud.data)
        result = self.restore(preview)
        self.assertEqual(result['status'], 'restored')
        self.assertEqual([result[k] for k in ('projects', 'records', 'groups', 'numbers', 'notes', 'links')],
                         [1, 1, 1, 2, 3, 1])
        self.assertEqual(self.cloud.data, before)
        self.assertEqual(self.raw(self.b), save)
        self.assertEqual(self.raw(self.a), save)
        registry = ProjectRegistry(self.b)
        installed = registry.get(self.pid)
        self.assertEqual(installed['vault_root'], str(self.b))
        self.assertEqual(installed['project_root'], str(self.code_b))
        self.assertTrue(installed['sync_notes'])
        self.assertEqual(read_numbers(self.a), read_numbers(self.b))
        group = list_group_conversations(self.b, project_id=self.pid)
        self.assertEqual(group['group_id'], self.group['group_id'])
        for src in (self.memo, self.area / '노트.md', self.area / 'photo.png'):
            dest = registry.area(self.pid) / src.relative_to(self.area)
            self.assertEqual(dest.read_bytes(), src.read_bytes())
        self.assertEqual(self.sync(self.b)['note_sync']['status'], 'synced')
        self.assertEqual(self.cloud.writes, [])
        self.assertEqual(len(set(self.cloud.reads)), len(self.cloud.reads))
        self.assertTrue(rehearse(self.b, self.pid, self.root / 'zip')['local_restore_verified'])
        self.record(self.b, 'after')
        (registry.area(self.pid) / '노트.md').write_bytes(b'revised')
        self.assertEqual(self.sync(self.b)['uploaded_records'], 1)
        self.assertEqual(self.sync(self.a)['downloaded_records'], 1)
        self.assertEqual((self.area / '노트.md').read_bytes(), b'revised')
        self.assertTrue(save.items() <= self.raw(self.a).items())

    def test_explicit_scope_no_notes_and_initially_absent_destination(self):
        self.b.rmdir()
        preview = self.start(project_ids=[self.pid])
        self.assertEqual(preview['scope'], [self.pid])
        result = self.restore(preview, notes=False)
        self.assertEqual(result['notes'], 0)
        self.assertFalse(any('obsidian-notes-' in name for name in self.cloud.reads))
        registry = ProjectRegistry(self.b)
        self.assertNotIn('sync_notes', registry.get(self.pid))
        self.assertFalse((registry.area(self.pid) / '노트.md').exists())
        self.assertEqual(self.raw(self.a), self.raw(self.b))
        self.assertEqual(self.sync(self.b, project_ids=[self.pid])['status'], 'synced')
        self.assertEqual(self.cloud.writes, [])

    def test_multiple_projects_keep_their_device_local_note_permissions(self):
        other = self.registry.register(None, '두 번째', ['claude'])['project_id']
        self.record(self.a, 'other', pid=other)
        project_records(self.a, other)
        rows = self.registry.list()
        second = next(row for row in rows if row['project_id'] == other)
        second['sync_notes'] = True
        del second['revision']
        second['revision'] = digest(encoded(second))
        self.registry._save(rows)
        (self.registry.area(other) / 'private.md').write_bytes(b'do not restore')
        preview = self.start()
        self.assertEqual(set(preview['note_projects']), {self.pid, other})
        report = self.restore(preview)
        self.assertEqual((report['projects'], report['records'], report['notes']), (2, 2, 3))
        self.assertFalse(any('obsidian-notes-' in n and other in n for n in self.cloud.reads))
        local = ProjectRegistry(self.b)
        self.assertIsNone(local.get(other)['project_root'])
        self.assertNotIn('sync_notes', local.get(other))
        self.assertFalse((local.area(other) / 'private.md').exists())
        self.assertEqual(self.raw(self.b), self.raw(self.a))
        self.assertEqual(self.cloud.writes, [])

    def test_empty_folder_and_incomplete_commit_graph_cannot_be_installed(self):
        with self.assertRaises(ValueError):
            setup.inspect_drive(self.cloud)
        self.start()
        commit = next(name for name in self.cloud.data
                      if name.startswith('obsidian-sync-v1-') and '-part-' not in name)
        ProjectGroups(self.a).create('latest', [dict(project_id=self.pid, mode='all')])
        self.sync(self.a)
        del self.cloud.data[commit]
        with self.assertRaises(ValueError):
            setup.inspect_drive(self.cloud)

    def test_changed_configuration_and_tampered_preview_require_fresh_confirmation(self):
        preview = self.start()
        changed = deepcopy(preview)
        changed['projects'][self.pid]['project_name'] = 'tampered'
        with self.assertRaises(ValueError):
            self.restore(changed)
        ProjectGroups(self.a).create('new group', [dict(project_id=self.pid, mode='all')])
        self.sync(self.a)
        self.cloud.writes.clear()
        with self.assertRaises(ValueError):
            self.restore(preview)
        self.assertEqual(self.cloud.writes, [])
        self.assertFalse(any(self.b.iterdir()))

    def test_another_question_while_reviewing_does_not_invalidate_the_settings(self):
        preview = self.start()
        self.record(self.a, 'while reading')
        self.sync(self.a)
        self.cloud.writes.clear()
        self.assertEqual(self.restore(preview)['records'], 2)
        self.assertEqual(self.raw(self.a), self.raw(self.b))
        self.assertEqual(self.cloud.writes, [])

    def test_appended_records_while_downloading_are_taken_by_the_next_sync(self):
        preview = self.start()
        before = self.cloud.list_files()
        self.record(self.a, 'during restore')
        self.sync(self.a)
        self.cloud.writes.clear()
        during = self.cloud.list_files()
        with patch.object(self.cloud, 'list_files', side_effect=[before, during]):
            self.assertEqual(self.restore(preview)['records'], 1)
        self.assertEqual(self.sync(self.b)['downloaded_records'], 1)
        self.assertEqual(self.raw(self.a), self.raw(self.b))
        self.assertEqual(self.cloud.writes, [])

    def test_removal_of_a_record_only_commit_is_detected(self):
        self.start()
        before = set(self.cloud.data)
        self.record(self.a, 'important')
        self.sync(self.a)
        preview = setup.inspect_drive(self.cloud)
        for name in self.cloud.data.keys() - before:
            del self.cloud.data[name]
        with self.assertRaises(ValueError):
            self.restore(preview)
        self.assertFalse(any(self.b.iterdir()))

    def test_mid_install_settings_change_keeps_existing_vault_empty(self):
        preview = self.start()
        before = self.cloud.list_files()
        ProjectGroups(self.a).create('latest', [dict(project_id=self.pid, mode='all')])
        self.sync(self.a)
        self.cloud.writes.clear()
        during = self.cloud.list_files()
        with patch.object(self.cloud, 'list_files', side_effect=[before, during]), self.assertRaises(ValueError):
            self.restore(preview)
        self.assertFalse(any(self.b.iterdir()))
        self.assertEqual(self.cloud.writes, [])

    def test_incomplete_and_corrupt_objects_never_publish(self):
        preview = self.start()
        for prefix in ('obsidian-sync-v1-part-', 'obsidian-notes-v1-part-'):
            name = next(k for k in self.cloud.data if k.startswith(prefix))
            with self.subTest(name=name), patch.dict(self.cloud.data, {name: b'broken'}):
                with self.assertRaises(ValueError):
                    self.restore(preview)
                self.assertFalse(any(self.b.iterdir()))
            with self.subTest(name=name), patch.dict(self.cloud.data):
                del self.cloud.data[name]
                with self.assertRaises(ValueError):
                    self.restore(preview)
                self.assertFalse(any(self.b.iterdir()))
        self.assertEqual(self.cloud.writes, [])

    def test_damaged_download_after_successful_metadata_checks_discards_partial_stage(self):
        preview = self.start()
        download = self.cloud.download

        def damage(item, path):
            download(item, path)
            if item['name'].startswith('obsidian-notes-v1-part-'):
                path.write_bytes(b'bad download')

        with patch.object(self.cloud, 'download', side_effect=damage), self.assertRaises(ValueError):
            self.restore(preview)
        self.assertFalse(any(self.b.iterdir()))
        self.assertFalse(list(self.root.glob('.oa-*')))
        self.assertEqual(self.cloud.writes, [])
        self.assertEqual(self.restore(preview)['notes'], 3)

    def test_output_is_guarded_even_when_created_while_downloading(self):
        preview = self.start()
        download = self.cloud.download

        def save(item, path):
            (self.b / 'mine.md').write_bytes(b'keep')
            download(item, path)

        with patch.object(self.cloud, 'download', side_effect=save), self.assertRaises(ValueError):
            self.restore(preview)
        with self.assertRaises(ValueError):
            self.restore(preview)
        self.assertEqual(list(self.b.iterdir()), [self.b / 'mine.md'])
        self.assertEqual((self.b / 'mine.md').read_bytes(), b'keep')
        self.assertEqual(self.cloud.writes, [])

    def test_unapproved_project_and_overlapping_root_are_rejected(self):
        preview = self.start()
        for roots, notes in (({}, ['other']), ({self.pid: self.root}, []), ({self.pid: self.b}, [])):
            with self.assertRaises(ValueError):
                setup.restore(self.cloud, preview, self.b, roots=roots, note_projects=notes)
        self.assertFalse(any(self.b.iterdir()))
        self.assertEqual(self.cloud.writes, [])

    def test_unsafe_upload_attempt_is_blocked(self):
        preview = self.start()

        def unexpected(vault, drive, **kw):
            drive.upload('never', b'never')

        with patch.object(setup.drive_sync, 'sync_once', side_effect=unexpected), self.assertRaises(ValueError):
            self.restore(preview)
        self.assertFalse(any(self.b.iterdir()))
        self.assertEqual(self.cloud.writes, [])
