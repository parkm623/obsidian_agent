"""Local half of the connected Drive automation. No real network or production vault."""
import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from obsidian_agent.conversation_access import list_source_conversations
from obsidian_agent.drive_backup import configure_default, list_targets
from obsidian_agent.group_backup import export_group_settings, preview_group_restore
from obsidian_agent.group_drive import GroupDrive
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_io import digest, encoded, read_json
from tests.record_helpers import RecordCase


class GroupDriveTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.job = GroupDrive(self.vault, 'test-job', 'test-folder')
        self.work = self.root / 'run'
        self.download = self.root / 'downloaded.json'
        self.policy = self.vault / '.obsidian_agent/drive-backup.json'
        self.groups = ProjectGroups(self.vault)
        self.pid = self.reg['project_id']

    def configure(self):
        configure_default(self.vault, 'test-folder', 'test-job')

    def stage(self):
        self.configure()
        self.group = self.groups.create('업무')
        return self.simulate_drive(self.job.prepare(self.work))

    def simulate_drive(self, item):
        shutil.copyfile(item['path'], self.download)
        return dict(file_id='drive-id', parent_id=item['folder_id'], size=item['size'], name=item['name'])

    def test_policy_gate_and_missing_registry_create_nothing(self):
        untouched = self.root / 'unconfigured'
        untouched.mkdir()
        self.assertEqual(GroupDrive(untouched, 'job', 'folder').prepare(self.work)['action'], 'skipped')
        self.assertFalse(list(untouched.iterdir()))
        self.assertEqual(self.job.prepare(self.work)['action'], 'skipped')
        self.configure()
        self.assertEqual(self.job.prepare(self.work)['reason'], 'no_settings')
        self.assertFalse(self.groups.path.exists())
        self.groups.create('test')
        for job, folder in [('other', 'test-folder'), ('test-job', 'other')]:
            run = GroupDrive(self.vault, job, folder)
            self.assertEqual(run.prepare(self.work)['action'], 'skipped')
        self.policy.write_bytes(encoded(dict(read_json(self.policy), enabled=False)))
        self.assertEqual(self.job.prepare(self.work)['action'], 'skipped')
        self.policy.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            self.job.prepare(self.work)
        self.assertFalse(self.work.exists())

    def test_group_settings_only_even_with_no_eligible_projects_and_no_memo_or_messages(self):
        self.configure()
        self.assertEqual(list_targets(self.vault), [])
        src = dict(self.source(), session_id='secret-session', conversation_title='secret-title')
        src['messages'][0]['text'] = 'secret-text'
        self.store.append(encoded(src), src)
        cid = list_source_conversations(self.vault, self.pid)[0]['source_conversation_id']
        group = self.groups.create('그룹 A', [dict(project_id=self.pid, mode='selected',
                                               source_conversation_ids=[cid])])
        self.groups.set_default(self.pid, group['group_id'])
        (self.vault / '.obsidian_agent/display-numbers.json').write_bytes(b'{"secret-numbers": 1}')
        note = self.vault / '프로젝트 그룹/그룹 관리.md'
        note.parent.mkdir()
        note.write_bytes(b'secret-memo')
        before = {p: p.read_bytes() for p in self.vault.rglob('*') if p.is_file()}
        export = export_group_settings(self.vault, str(self.root / 'manual.json'))
        item = self.job.prepare(self.work)
        self.assertEqual(item['action'], 'lookup')
        self.assertEqual(item['sha256'], export['sha256'])
        self.assertEqual(item['name'], 'obsidian-group-settings-' + item['sha256'] + '.json')
        self.assertNotIn(b'secret-', Path(item['path']).read_bytes())
        self.assertIsNone(item['previous_file_id'])
        self.assertEqual(self.job.check(self.work)['action'], 'upload')
        self.assertEqual({p: p.read_bytes() for p in self.vault.rglob('*') if p.is_file()}, before)
        self.assertFalse(self.job.status()['verified'])
        metadata = self.simulate_drive(item)
        result = self.job.verify(self.work, self.download, **metadata)
        self.assertEqual(result['action'], 'verified')
        self.assertEqual(digest(self.download.read_bytes()), result['sha256'])
        self.assertTrue(preview_group_restore(self.vault, str(self.download))['can_restore'])
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        self.assertEqual(list_targets(self.vault), [])

    def test_previous_receipt_rechecked_without_duplicate_upload_and_empty_reset_is_backed_up(self):
        metadata = self.stage()
        self.job.verify(self.work, self.download, **metadata)
        job = GroupDrive(self.vault, 'test-job', 'test-folder')
        self.assertTrue(job.status()['verified'])
        repeat = self.root / 'next'
        self.assertEqual(job.prepare(repeat)['previous_file_id'], 'drive-id')
        with self.assertRaises(ValueError):
            job.check(repeat)
        with self.assertRaises(ValueError):
            job.check(repeat, missing_file_id='other')
        self.assertEqual(job.check(repeat, missing_file_id='drive-id')['action'], 'upload')
        self.assertEqual(job.verify(repeat, self.download, **metadata)['action'], 'verified')
        self.groups.delete(self.group['group_id'], self.group['revision'])
        self.assertFalse(job.status()['verified'])
        empty = job.prepare(self.root / 'empty')
        self.assertIsNone(empty['previous_file_id'])
        self.assertEqual(read_json(empty['path'])['settings']['groups'], [])
        self.assertNotEqual(empty['name'], metadata['name'])

    def test_reject_unrelated_metadata_and_local_files_without_publishing_success(self):
        metadata = self.stage()
        for key, value in [('name', 'other'), ('parent_id', 'elsewhere'), ('file_id', ''),
                           ('size', 1), ('size', True)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.job.verify(self.work, self.download, **{**metadata, key: value})
        with self.assertRaises(ValueError):
            self.job.verify(self.work, self.work / metadata['name'], **metadata)
        self.download.write_bytes(b'?' + self.download.read_bytes()[1:])
        with self.assertRaises(ValueError):
            self.job.verify(self.work, self.download, **metadata)
        self.assertFalse(self.job.status()['verified'])

    def test_recheck_policy_settings_staged_content_before_upload_and_publication(self):
        metadata = self.stage()
        staged = self.work / metadata['name']
        for path in (staged, self.groups.path, self.policy):
            original = path.read_bytes()
            if path == self.groups.path:
                self.groups.create('new')
            elif path == self.policy:
                configure_default(self.vault, 'other-folder', 'test-job')
            else:
                path.write_bytes(original + b' ')
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.job.check(self.work)
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.job.verify(self.work, self.download, **metadata)
            path.write_bytes(original)
        self.assertFalse(self.job.status()['verified'])

    def test_different_approved_destination_requires_a_new_run_and_receipt(self):
        metadata = self.stage()
        self.job.verify(self.work, self.download, **metadata)
        configure_default(self.vault, 'new-folder', 'test-job')
        changed = GroupDrive(self.vault, 'test-job', 'new-folder')
        self.assertFalse(changed.status()['verified'])
        with self.assertRaises(ValueError):
            changed.check(self.work)
        self.assertIsNone(changed.prepare(self.root / 'new')['previous_file_id'])

    def test_bad_receipt_never_permits_an_unchecked_upload(self):
        metadata = self.stage()
        self.job.verify(self.work, self.download, **metadata)
        receipt, = (self.vault / '.obsidian_agent/group-drive-status').glob('*.json')
        receipt.write_bytes(encoded(dict(read_json(receipt), download_hash_verified=False)))
        with self.assertRaises(ValueError):
            self.job.status()
        with self.assertRaises(ValueError):
            self.job.check(self.work)

    def test_preview_failure_or_changes_during_preview_do_not_publish(self):
        metadata = self.stage()

        def changed(vault, path):
            result = preview_group_restore(vault, path)
            self.groups.create('after')
            return result

        with patch('obsidian_agent.group_drive.preview_group_restore',
                   return_value=dict(can_restore=False)), self.assertRaises(ValueError):
            self.job.verify(self.work, self.download, **metadata)
        before = self.groups.path.read_bytes()
        with patch('obsidian_agent.group_drive.preview_group_restore', side_effect=changed), self.assertRaises(ValueError):
            self.job.verify(self.work, self.download, **metadata)
        self.groups.path.write_bytes(before)
        self.assertFalse(self.job.status()['verified'])

    def test_no_existing_output_or_vault_staging(self):
        self.stage()
        for path in (self.work, self.vault / 'inside', self.root / '..' / 'escaped', Path('relative')):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.job.prepare(path)
        self.assertFalse((self.vault / 'inside').exists())

    def test_cli_roundtrip(self):
        self.configure()
        self.groups.create('그룹')

        def cli(*args):
            result = subprocess.run([sys.executable, '-B', '-m', 'obsidian_agent.group_drive', str(self.vault),
                                     '--automation-id', 'test-job', '--folder-id', 'test-folder', *map(str, args)],
                                    capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        item = cli('prepare', self.work)
        self.assertEqual(cli('check', self.work)['action'], 'upload')
        metadata = self.simulate_drive(item)
        self.assertEqual(cli('verify', self.work, self.download, '--name', metadata['name'], '--size', metadata['size'],
                             '--file-id', 'drive-id', '--parent-id', 'test-folder')['action'], 'verified')
        self.assertEqual(cli('status')['previous_file_id'], 'drive-id')
