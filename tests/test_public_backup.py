"""Public profile ZIP jobs use only synthetic vaults and an in-memory Drive."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
import zipfile
from unittest.mock import patch

from obsidian_agent import public_backup
from obsidian_agent.display_numbers import numbered_sources, read_numbers
from obsidian_agent.drive_backup import configure_default
from obsidian_agent.drive_restore import restore_from_drive
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_io import digest, encoded
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from tests.record_helpers import RecordCase


class Archives:
    folder_id = 'private-archives'

    def __init__(self):
        self.files = {}
        self.metadata = {}
        self.writes = []
        self.lists = 0

    def list_files(self):
        self.lists += 1
        return list(self.metadata.values())

    def upload(self, name, path):
        assert name not in self.files
        data = self.files[name] = path.read_bytes()
        self.writes.append(name)
        item = dict(id=f'obj-{len(self.files)}', name=name, size=str(len(data)), sha256Checksum=digest(data),
                    parents=[self.folder_id], ownedByMe=True, shared=False, trashed=False,
                    modifiedTime=f'2026-06-01T00:00:{len(self.files):02d}Z')
        self.metadata[name] = item
        return dict(item)

    def download(self, item, path):
        path.write_bytes(self.files[item['name']])

    def archive(self):
        return zipfile.ZipFile(BytesIO(self.files[max(n for n in self.files if n.endswith('.zip'))]))


class PublicBackupTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.other = self.registry.register(None, 'private-project', ['claude'])['project_id']
        self.drive = Archives()
        configure_default(self.vault, self.drive.folder_id, 'public-drive-v1', [self.pid])
        self.time = datetime(2026, 7, 5, 23, 59, tzinfo=timezone(timedelta(hours=9)))

    def backup(self):
        return public_backup.run(self.vault, self.drive, clock=lambda: self.time)

    def change(self, **options):
        rows = self.registry.list()
        row = next(r for r in rows if r['project_id'] == self.pid)
        row.update(options)
        row.pop('revision')
        row['revision'] = digest(encoded(row))
        self.registry._save(rows)

    def populate(self):
        self.receipt = self.store.append('원문\r\n'.encode(), self.source())
        project_records(self.vault, self.pid)
        numbered_sources(self.vault, self.pid)
        cid = next(iter(read_numbers(self.vault)[1][self.pid]))
        groups = ProjectGroups(self.vault)
        member = dict(project_id=self.pid, mode='selected', source_conversation_ids=[cid])
        group = groups.create('chosen', [member])
        groups.set_default(self.pid, group['group_id'])
        groups.create('private-group', [dict(project_id=self.other, mode='all')])
        self.chat = next((self.store.area / '대화').glob('*.md'))
        self.chat.write_bytes(self.chat.read_bytes() + b'personal memo')
        (self.store.area / 'private.md').write_bytes(b'private note')
        (self.store.area / 'login-token.md').write_bytes(b'must not escape')
        (self.store.area / 'img.png').write_bytes(b'\x89PNG\0')

    def test_restore_compatible_zip_filtered_notes_scoped_groups_and_reserved_numbers(self):
        self.populate()
        prior = self.store.read(self.receipt['record_id'])
        original = self.chat.read_bytes()
        result = self.backup()
        self.assertEqual(result['status'], 'synced')
        self.assertEqual((result['uploaded'], result['groups_uploaded']), (1, 1))
        self.assertEqual(self.store.read(self.receipt['record_id']), prior)
        self.assertEqual(self.chat.read_bytes(), original)
        with self.drive.archive() as z:
            data = b'\n'.join(z.read(name) for name in z.namelist())
            for private in (b'personal memo', b'private note', b'must not escape', b'private.md', b'private-project'):
                self.assertNotIn(private, data)
        group_data = next(data for name, data in self.drive.files.items() if name.endswith('.json'))
        self.assertNotIn(b'private-group', group_data)
        target = self.root / 'fresh'
        result = restore_from_drive(target, self.drive)
        self.assertEqual((result['project_count'], result['record_count'], result['group_count']), (1, 1, 1))
        self.assertEqual(read_numbers(target), read_numbers(self.vault))
        self.assertEqual(RecordStore(target, self.pid).read(self.receipt['record_id']), prior)

    def test_only_opted_in_notes_and_memos_are_included(self):
        self.populate()
        self.change(sync_notes=True)
        self.assertEqual(self.backup()['status'], 'synced')
        target = self.root / 'fresh'
        restore_from_drive(target, self.drive)
        area = RecordStore(target, self.pid).area
        self.assertEqual((area / 'private.md').read_bytes(), b'private note')
        self.assertEqual((area / 'img.png').read_bytes(), b'\x89PNG\0')
        self.assertFalse((area / 'login-token.md').exists())
        self.assertTrue(next((area / '대화').glob('*.md')).read_bytes().endswith(b'personal memo'))

    def test_device_only_mcp_configuration_cannot_leak_through_public_settings(self):
        self.populate()
        chat = self.store._path('mcp-chat.json')
        chat.write_bytes(encoded(dict(schema=1, configured_at={'token': 'never-copy'}, local_secret='never-copy')))
        self.assertEqual(self.backup()['status'], 'synced')
        with self.drive.archive() as z:
            path = next(key for key in z.namelist() if key.endswith('/mcp-chat.json'))
            self.assertEqual(z.read(path), encoded(dict(schema=1)))

    def test_new_project_same_minute_keeps_group_snapshot_consistent(self):
        self.populate()
        self.assertEqual(self.backup()['uploaded'], 1)
        configure_default(self.vault, self.drive.folder_id, 'public-drive-v1', [self.pid, self.other])
        other = RecordStore(self.vault, self.other)
        other.append(b'new', dict(self.source(), client='claude'))
        self.assertEqual(self.backup()['uploaded'], 1)
        self.assertEqual(restore_from_drive(self.root / 'fresh', self.drive)['record_count'], 2)
        self.time += timedelta(days=1)
        self.assertEqual(self.backup()['status'], 'synced')
        self.assertEqual(restore_from_drive(self.root / 'later', self.drive)['group_count'], 2)

    def test_checkpoints_skip_same_day_work_and_unchanged_days(self):
        self.populate()
        self.assertEqual(self.backup()['uploaded'], 1)
        self.drive.lists = 0
        with patch.object(public_backup, '_archive', side_effect=AssertionError('repeated ZIP')):
            self.assertEqual(self.backup()['uploaded'], 0)
            self.assertEqual(self.drive.lists, 0)
            self.time += timedelta(minutes=2)
            self.assertEqual(self.backup()['uploaded'], 0)
        self.store.append(b'next', self.source('next'))
        self.assertEqual(self.backup()['uploaded'], 0)
        self.time += timedelta(days=1)
        self.assertEqual(self.backup()['uploaded'], 1)
        self.assertEqual(len(self.drive.writes), 3)
        self.assertEqual(restore_from_drive(self.root / 'fresh', self.drive)['record_count'], 2)

    def test_missing_login_scope_or_paused_registration_never_touches_drive(self):
        self.populate()
        self.change(drive_paused=True)
        self.assertEqual(self.backup()['status'], 'disabled')
        self.change(drive_paused=False, enabled=False)
        self.assertEqual(self.backup()['status'], 'disabled')
        self.change(enabled=True)
        configure_default(self.vault, self.drive.folder_id, 'personal-job', [self.pid])
        self.assertEqual(self.backup()['status'], 'disabled')
        configure_default(self.vault, 'different-folder', 'public-drive-v1', [self.pid])
        self.assertNotEqual(self.backup()['status'], 'synced')
        self.assertEqual(self.drive.lists, 0)
        self.assertEqual(self.drive.files, {})

    def test_registration_does_not_consume_the_daily_backup_before_the_first_turn(self):
        self.assertEqual(self.backup()['uploaded'], 0)
        self.assertEqual(self.drive.files, {})
        self.store.append(b'first', self.source())
        self.assertEqual(self.backup()['uploaded'], 1)

    def test_two_clients_activating_at_once_publish_one_daily_archive(self):
        self.populate()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.backup(), range(2)))
        self.assertEqual([item['status'] for item in results], ['synced', 'synced'])
        self.assertEqual(sum(item['uploaded'] for item in results), 1)
        self.assertEqual(self.drive.lists, 1)
        self.assertEqual(len(self.drive.writes), 2)

    def test_local_pause_during_drive_listing_cancels_publication(self):
        self.populate()

        def pause_before_upload():
            self.change(drive_paused=True)
            return []

        with patch.object(self.drive, 'list_files', side_effect=pause_before_upload):
            self.assertEqual(self.backup()['status'], 'pending')
        self.assertEqual(self.drive.writes, [])

    def test_corrupt_record_does_not_leave_an_unverified_backup_or_touch_real_files(self):
        self.populate()
        blob = self.vault / self.receipt['raw_path']
        blob.write_bytes(b'broken')
        self.assertEqual(self.backup()['status'], 'pending')
        self.assertEqual(self.drive.writes, [])
        self.assertEqual(blob.read_bytes(), b'broken')

    def test_lost_upload_ack_recovers_without_publishing_the_same_zip_again(self):
        self.populate()
        self.time -= timedelta(hours=1)
        upload = self.drive.upload

        def interrupted(name, path):
            result = upload(name, path)
            if name.endswith('.zip'):
                raise OSError('private network details')
            return result

        with patch.object(self.drive, 'upload', side_effect=interrupted):
            result = self.backup()
            self.assertEqual(result['status'], 'pending')
            self.assertNotIn('private network details', str(result))
        self.time += timedelta(minutes=1)
        self.store.append(b'new turn', self.source('after-ack'))
        self.assertEqual(self.backup()['status'], 'synced')
        self.assertEqual(len(self.drive.writes), 2)
        self.assertEqual(restore_from_drive(self.root / 'fresh', self.drive)['record_count'], 1)
        self.time += timedelta(days=1)
        self.assertEqual(self.backup()['uploaded'], 1)
        self.assertEqual(restore_from_drive(self.root / 'later', self.drive)['record_count'], 2)

    def test_unsafe_or_unverified_cloud_acks_are_not_reported_as_successful(self):
        self.populate()
        upload = self.drive.upload

        def incorrect_checksum(name, path):
            return dict(upload(name, path), sha256Checksum='a' * 64)

        with patch.object(self.drive, 'upload', side_effect=incorrect_checksum):
            self.assertEqual(self.backup()['status'], 'pending')
        self.assertEqual(self.backup()['status'], 'synced')

    def test_deleted_cloud_archive_is_republished_on_next_day(self):
        self.populate()
        self.assertEqual(self.backup()['uploaded'], 1)
        key = next(k for k in self.drive.files if k.endswith('.zip'))
        self.drive.files.pop(key)
        self.drive.metadata.pop(key)
        self.time += timedelta(days=1)
        self.assertEqual(self.backup()['uploaded'], 1)
