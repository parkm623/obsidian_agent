"""A search group must not change original records or the unit of backup."""
import json
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from obsidian_agent.conversation_access import list_source_conversations, read_conversation
from obsidian_agent.daily_chat import policy_path, select_source
from obsidian_agent.drive_backup import configure_default, list_targets
from obsidian_agent.record_io import atomic, encoded
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from tests.record_helpers import RecordCase


class GroupBackupTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.local = self.reg['project_id']
        self.backed = self.registry.register(None, 'backed', ['claude'])['project_id']
        configure_default(self.vault, 'test-folder', 'test-job', [self.backed])
        atomic(policy_path(self.vault), encoded(dict(schema=1, sources={})))
        select_source(self.vault, self.backed, 'claude', 'source-project')
        self.seed(self.local, ['local-only-message'])
        self.seed(self.backed, ['selected-message', 'unselected-message'])
        self.ids = {c['title']: c['source_conversation_id']
                    for c in list_source_conversations(self.vault, self.backed)}
        self.assertCountEqual(self.ids, ['selected-message', 'unselected-message'])
        self.selected = self.ids['selected-message']
        self.before = self.protected_files()
        self.targets = list_targets(self.vault, 'test-job')
        self.assertEqual([t['project_id'] for t in self.targets], [self.backed])

    def seed(self, pid, texts):
        store = RecordStore(self.vault, pid)
        for text in texts:
            source = self.source()
            source.update(client='claude', session_id=text, conversation_title=text)
            source['messages'][0]['text'] = text
            store.append(encoded({'prompt': text}), source)
        self.assertFalse(project_records(self.vault, pid)['conflicts'])
        store.rebuild_index()

    def protected_files(self):
        paths = [self.registry.path, policy_path(self.vault), self.vault / '.obsidian_agent/drive-backup.json']
        paths.extend((self.vault / 'projects').rglob('*'))
        return {p.relative_to(self.vault): p.read_bytes() for p in paths if p.is_file()}

    def check_unchanged(self):
        self.assertEqual(self.protected_files(), self.before)
        self.assertEqual(list_targets(self.vault, 'test-job'), self.targets)

    def connect_group(self):
        from obsidian_agent.project_groups import ProjectGroups
        self.groups = ProjectGroups(self.vault)
        group = self.groups.create('backup-isolation')
        gid = group['group_id']
        self.check_unchanged()
        group = self.groups.add_member(gid, self.local, 'all', group['revision'])
        self.check_unchanged()
        self.groups.add_member(gid, self.backed, 'selected', group['revision'], [self.selected])
        self.check_unchanged()
        self.groups.set_default(self.local, gid)
        self.check_unchanged()
        return gid

    def disconnect_group(self, gid):
        self.groups.set_default(self.local, None)
        self.check_unchanged()
        group = self.groups.remove_member(gid, self.backed, self.groups.get(gid)['revision'])
        self.check_unchanged()
        self.groups.delete(gid, group['revision'])
        self.check_unchanged()

    def test_group_membership_and_reads_leave_both_projects_and_drive_policy_unchanged(self):
        gid = self.connect_group()
        from obsidian_agent.search_scope import list_group_conversations, read_group_conversation
        listing = list_group_conversations(self.vault, project_id=self.local)
        self.assertEqual(listing['group_id'], gid)
        self.assertCountEqual([c['project_id'] for c in listing['conversations']], [self.local, self.backed])
        page = read_group_conversation(self.vault, gid, self.backed, self.selected)
        self.assertEqual([m['text'] for m in page['messages']], ['selected-message'])
        self.check_unchanged()
        self.disconnect_group(gid)

    def snapshot(self, name):
        tools = Path(__file__).resolve().parents[1] / 'review'
        if not all((tools / script).is_file() for script in ('prepare_backup_rehearsal.py', 'verify_drive_backup.py')):
            self.skipTest('Local ZIP verification tools are unavailable')
        from review.prepare_backup_rehearsal import rehearse
        report = rehearse(self.vault, self.backed, self.root / name)
        self.assertTrue(report['local_restore_verified'])
        with ZipFile(report['archive']) as archive:
            files = json.loads(archive.read('manifest.json'))['files']
        return report, files

    def test_group_does_not_expand_or_narrow_the_backed_project_zip(self):
        _, baseline = self.snapshot('before')
        from review.verify_drive_backup import verify
        gid = self.connect_group()
        active, files = self.snapshot('active')
        self.assertEqual(files, baseline)
        with ZipFile(active['archive']) as archive:
            self.assertNotIn('vault/.obsidian_agent/project-groups.json', archive.namelist())
            for name in archive.namelist():
                data = archive.read(name)
                for token in (self.local, gid, 'local-only-message', 'backup-isolation'):
                    self.assertNotIn(token.encode(), data, name)
        result = verify(active['archive'], active['archive_sha256'], self.root / 'restore')
        self.assertEqual(result['record_count'], 2)
        self.assertEqual(result['verified_message_links'], 2)
        restored = Path(result['restored_vault'])
        for text, cid in self.ids.items():
            page = read_conversation(restored, self.backed, cid)
            self.assertEqual([m['text'] for m in page['messages']], [text])
        self.disconnect_group(gid)
        _, after = self.snapshot('after')
        self.assertEqual(after, baseline)

    def check_read_only_search(self, vault, gid, expected):
        from obsidian_agent.message_search import read_group_message_context, search_group_messages

        def snapshot_files():
            return {p.relative_to(vault): p.read_bytes() for p in vault.rglob('*') if p.is_file()}

        before = snapshot_files()
        result = search_group_messages(vault, 'message', group_id=gid)
        self.assertEqual(snapshot_files(), before)
        self.assertCountEqual([hit['project_id'] for hit in result['results']], expected.keys())
        for hit in result['results']:
            pid = hit['project_id']
            cid = hit['source_conversation_id']
            if pid == self.backed:
                self.assertEqual(cid, self.selected)
            context = read_group_message_context(vault, gid, pid, cid, hit['hit_id'])
            self.assertEqual(context['match_index'], 0)
            self.assertEqual([m['text'] for m in context['messages']], [expected[pid]])
            self.assertEqual(snapshot_files(), before)

    def test_search_and_context_leave_existing_indexes_and_drive_targets_unchanged(self):
        gid = self.connect_group()
        expected = {self.local: 'local-only-message', self.backed: 'selected-message'}
        self.check_read_only_search(self.vault, gid, expected)
        self.check_unchanged()

    def test_search_preserves_zip_contents_and_works_after_restoring_without_groups(self):
        gid = self.connect_group()
        _, baseline = self.snapshot('before-search')
        from review.verify_drive_backup import verify
        from obsidian_agent.project_groups import ProjectGroups

        expected = {self.local: 'local-only-message', self.backed: 'selected-message'}
        self.check_read_only_search(self.vault, gid, expected)
        backup, files = self.snapshot('after-search')
        self.assertEqual(files, baseline)
        result = verify(backup['archive'], backup['archive_sha256'], self.root / 'restored')
        restored = Path(result['restored_vault'])
        groups = ProjectGroups(restored)
        self.assertEqual(groups.list(), [])
        selected = dict(project_id=self.backed, mode='selected', source_conversation_ids=[self.selected])
        fresh = groups.create('restored selection', [selected])
        self.check_read_only_search(restored, fresh['group_id'], {self.backed: 'selected-message'})
        self.check_unchanged()

    def rename_by_note(self, gid):
        from obsidian_agent.group_notes import apply_group_note_changes, preview_group_note_changes, refresh_group_note

        previous = self.groups.path.read_bytes()
        generated = refresh_group_note(self.vault)
        self.assertEqual(generated['note_path'], '프로젝트 그룹/그룹 관리.md')
        note = self.vault / generated['note_path']
        text = note.read_text(encoding='utf-8')
        self.assertIn('## backup-isolation', text)
        self.check_unchanged()
        note.write_text(text.replace('## backup-isolation', '## renamed-isolation', 1), encoding='utf-8')
        edited = note.read_bytes()
        preview = preview_group_note_changes(self.vault)
        self.assertTrue(preview['can_apply'])
        self.assertEqual(self.groups.path.read_bytes(), previous)
        self.assertEqual(note.read_bytes(), edited)
        self.check_unchanged()
        self.assertTrue(apply_group_note_changes(self.vault, preview['preview_token'])['applied'])
        self.assertEqual(self.groups.get(gid)['name'], 'renamed-isolation')
        self.check_unchanged()

    def save_and_restore_settings(self, gid):
        from obsidian_agent.group_backup import export_group_settings, preview_group_restore, restore_group_settings

        destination = self.root / 'group-settings.json'
        before = self.groups.path.read_bytes()
        saved = export_group_settings(self.vault, str(destination))
        self.assertEqual(Path(saved['path']), destination)
        payload = destination.read_bytes()
        self.assertEqual(saved['sha256'], sha256(payload).hexdigest())
        content = str(json.loads(payload))
        for token in (gid, self.local, self.backed, self.selected):
            self.assertIn(token, content)
        for token in ('local-only-message', 'selected-message', 'unselected-message', 'manual-note-marker',
                      self.ids['unselected-message'], str(self.repo), 'test-folder', 'test-job', 'source-project'):
            self.assertNotIn(token, content)
        self.assertEqual(self.groups.path.read_bytes(), before)
        self.check_unchanged()

        # Replace the original group and change the default to a broader scope.
        self.groups.delete(gid, self.groups.get(gid)['revision'])
        replacement = self.groups.create('temporary-group', [dict(project_id=p, mode='all')
                                                             for p in (self.local, self.backed)])
        self.groups.set_default(self.local, replacement['group_id'])
        self.check_unchanged()
        current = self.groups.path.read_bytes()
        preview = preview_group_restore(self.vault, str(destination))
        self.assertTrue(preview['can_restore'])
        self.assertEqual(self.groups.path.read_bytes(), current)
        self.check_unchanged()
        restored = restore_group_settings(self.vault, str(destination), preview['preview_token'])
        self.assertTrue(restored['restored'])
        self.assertEqual(destination.read_bytes(), payload)
        self.assertEqual([g['group_id'] for g in self.groups.list()], [gid])
        self.assertEqual(self.groups.get(gid)['name'], 'renamed-isolation')
        self.check_unchanged()

    def test_management_note_and_settings_restore_only_the_selected_search_scope(self):
        from obsidian_agent.message_search import search_group_messages
        from obsidian_agent.search_scope import read_group_conversation

        for pid in (self.local, self.backed):
            note = next((self.registry.area(pid) / '대화').glob('*.md'))
            with note.open('a', encoding='utf-8') as stream:
                stream.write('manual-note-marker\n')
        self.before = self.protected_files()
        gid = self.connect_group()
        self.rename_by_note(gid)
        self.save_and_restore_settings(gid)

        page = search_group_messages(self.vault, 'message', project_id=self.local)
        self.assertEqual(page['group_id'], gid)
        self.assertCountEqual([r['project_id'] for r in page['results']], [self.local, self.backed])
        self.assertNotIn('unselected-message', str(page))
        with self.assertRaises(ValueError):
            read_group_conversation(self.vault, gid, self.backed, self.ids['unselected-message'])
        self.check_read_only_search(self.vault, gid, {self.local: 'local-only-message', self.backed: 'selected-message'})
        self.check_unchanged()

    def test_project_zip_payload_stays_identical_after_group_note_and_settings_restore(self):
        def payload(report):
            # The ZIP timestamp and manifest creation time vary across rehearsals.
            with ZipFile(report['archive']) as archive:
                return {name: archive.read(name) for name in archive.namelist() if name != 'manifest.json'}

        baseline, files = self.snapshot('before-settings')
        original = payload(baseline)
        gid = self.connect_group()
        self.rename_by_note(gid)
        self.save_and_restore_settings(gid)
        after, restored_files = self.snapshot('after-settings')
        self.assertEqual(restored_files, files)
        self.assertEqual(payload(after), original)
        with ZipFile(after['archive']) as archive:
            for name in archive.namelist():
                self.assertNotIn('프로젝트 그룹/', name)
                self.assertNotIn('project-groups.json', name)
                data = archive.read(name)
                for token in (gid, self.local, 'local-only-message', 'backup-isolation', 'renamed-isolation',
                              'temporary-group', '그룹 관리.md'):
                    self.assertNotIn(token.encode(), data, name)
        self.check_unchanged()
