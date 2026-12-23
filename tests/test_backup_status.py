import json
from pathlib import Path
import shutil
import subprocess
import sys
from tests.record_helpers import RecordCase
from obsidian_agent.drive_backup import configure_default
from obsidian_agent.record_views import project_records
from obsidian_agent.record_api import RecordingService
from obsidian_agent.backup_status import import_backup_receipt, import_scheduler_receipt
from review.prepare_backup_rehearsal import rehearse
from review.verify_drive_backup import verify


class BackupStatusTests(RecordCase):
    def evidence(self):
        self.store.append(b'{"prompt":"hello"}', self.source())
        project_records(self.vault, self.reg['project_id'])
        folder = self.root / 'evidence'
        report = rehearse(self.vault, self.reg['project_id'], folder)
        shutil.copyfile(folder / 'selected-project.zip', folder / 'downloaded-from-drive.zip')
        verify(folder / 'downloaded-from-drive.zip', report['archive_sha256'], folder / 'remote-restored')
        return self.receipt(folder, report)

    def receipt(self, folder, report):
        receipt = dict(project_id=self.reg['project_id'], snapshot_at=report['created_at'],
                       archive_sha256=report['archive_sha256'], archive_bytes=report['archive_bytes'],
                       record_count=1, verified_message_links=1, local_restore_verified=True,
                       cloud_upload_verified=True, remote_download_hash_verified=True, remote_restore_verified=True,
                       drive_file_id='test-file', drive_file_url='https://drive.google.com/file/d/test-file/view',
                       drive_folder_id='test-folder', verification_report='remote-restored/verification.json')
        path = folder / 'drive-receipt.json'
        path.write_text(json.dumps(receipt), encoding='utf-8')
        return path

    def test_backup_scripts_round_trip_outside_repository(self):
        """Simulate the documented Drive download with a local copy in a disposable vault."""
        def run(script, *args):
            path = Path(__file__).resolve().parents[1] / 'review' / script
            result = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', str(path), *args],
                                    cwd=self.root, capture_output=True, encoding='utf-8', timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        pid = self.reg['project_id']
        configure_default(self.vault, 'test-folder', 'job', [pid])
        targets = run('drive_backup_targets.py', self.vault, '--automation-id', 'job')
        self.assertEqual([(row['project_id'], row['folder_id']) for row in targets], [(pid, 'test-folder')])
        row = self.store.append(b'{"prompt":"hello"}', self.source())
        project_records(self.vault, pid)
        before = self.store.read(row['record_id'])
        folder = self.root / '백업 시험'
        report = run('prepare_backup_rehearsal.py', self.vault, pid, folder)
        self.assertTrue(report['local_restore_verified'])
        download = folder / 'downloaded-from-drive.zip'
        shutil.copyfile(folder / 'selected-project.zip', download)
        checked = run('verify_drive_backup.py', download, report['archive_sha256'], folder / 'remote-restored')
        self.assertEqual(checked['verified_message_links'], 1)
        restored = Path(checked['restored_vault']) / row['raw_path']
        self.assertEqual(restored.read_bytes(), before[1])
        receipt = self.receipt(folder, report)
        result = run('publish_backup_status.py', self.vault, pid, '--backup-receipt', receipt)
        self.assertEqual(result['backup']['archive_sha256'], report['archive_sha256'])
        self.assertTrue(RecordingService(self.vault).status(pid)['restore_test_verified'])
        self.assertEqual(self.store.read(row['record_id']), before)

    def test_verified_snapshot_is_reported_without_claiming_new_records_are_backed_up(self):
        receipt = self.evidence()
        import_backup_receipt(self.vault, self.reg['project_id'], receipt)
        self.store.append(b'{"new":true}', self.source('t2'))
        status = RecordingService(self.vault).status(self.reg['project_id'])
        self.assertTrue(status['separate_backup_verified'])
        self.assertTrue(status['restore_test_verified'])
        self.assertEqual(status['backup']['last_verified_snapshot']['record_count'], 1)
        self.assertEqual(status['backup']['records_not_in_snapshot'], 1)
        self.assertFalse(status['backup']['scheduler']['new_backup_execution_verified'])

    def test_wrong_project_and_corrupt_download_do_not_publish_success(self):
        path = self.evidence()
        with self.assertRaises(ValueError):
            import_backup_receipt(self.vault, 'not-this-project', path)
        (path.parent / 'downloaded-from-drive.zip').write_bytes(b'corrupt')
        with self.assertRaises(ValueError):
            import_backup_receipt(self.vault, self.reg['project_id'], path)
        self.assertFalse(RecordingService(self.vault).status(self.reg['project_id'])['separate_backup_verified'])

    def test_scheduler_duplicate_skip_does_not_claim_scheduled_upload(self):
        path = self.root / 'run.json'
        path.write_text(json.dumps(dict(project_id=self.reg['project_id'], automation_id='obsidian-drive',
            trigger_received_at='2026-10-19T02:02:53Z', execution_mode='actual heartbeat invocation',
            result='skipped_already_verified_today', scheduler_trigger_verified=True,
            scheduled_upload_execution_verified=False)), encoding='utf-8')
        import_scheduler_receipt(self.vault, self.reg['project_id'], path)
        status = RecordingService(self.vault).status(self.reg['project_id'])
        self.assertTrue(status['backup']['scheduler']['trigger_verified'])
        self.assertFalse(status['backup']['scheduler']['new_backup_execution_verified'])
        self.assertFalse(status['separate_backup_verified'])

    def test_corrupt_saved_status_is_reported_without_crashing_or_success(self):
        folder = self.vault / '.obsidian_agent/backup-status' / self.reg['project_id']
        folder.mkdir(parents=True)
        (folder / 'broken.json').write_text('[]', encoding='utf-8')
        status = RecordingService(self.vault).status(self.reg['project_id'])
        self.assertFalse(status['separate_backup_verified'])
        self.assertTrue(status['backup']['errors'])

    def test_later_skip_keeps_previous_scheduled_upload_verification(self):
        path = self.evidence()
        snapshot = import_backup_receipt(self.vault, self.reg['project_id'], path)
        run = dict(project_id=self.reg['project_id'], automation_id='job',
                   trigger_received_at='2026-10-20T12:00:00Z', execution_mode='actual heartbeat invocation',
                   result='backup_verified', scheduler_trigger_verified=True, new_upload_performed=True,
                   new_remote_restore_performed=True, archive_sha256=snapshot['archive_sha256'])
        path = self.root / 'run.json'
        path.write_text(json.dumps(run), encoding='utf-8')
        import_scheduler_receipt(self.vault, self.reg['project_id'], path)
        run.update(trigger_received_at='2026-10-21T12:00:00Z', result='skipped_already_verified_today',
                   new_upload_performed=False, new_remote_restore_performed=False)
        path.write_text(json.dumps(run), encoding='utf-8')
        import_scheduler_receipt(self.vault, self.reg['project_id'], path)
        status = RecordingService(self.vault).status(self.reg['project_id'])['backup']['scheduler']
        self.assertTrue(status['new_backup_execution_verified'])
        self.assertEqual(status['last_new_backup_verified_at'], '2026-10-20T12:00:00Z')
        self.assertEqual(status['last_result'], 'skipped_already_verified_today')
