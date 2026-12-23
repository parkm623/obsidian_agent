"""Offline coverage for versioned note files sharing the private recording folder."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from obsidian_agent import sync_drive, sync_log
from obsidian_agent.note_transport import Store
from obsidian_agent.record_io import digest, encoded
from tests.test_drive_sync import Cloud
from tests.test_sync_drive import _FOLDER, _ITEM


PID = 'fefefefe-ffff-4000-9000-000011112222'
OTHER = '77777777-ffff-4000-9000-000011112222'


class DriveNamespaceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, OBSIDIAN_AGENT_SYNC_ACCESS_TOKEN='test-token'))
        self.data = encoded({'files': []})
        sha = digest(self.data)
        self.item = dict(_ITEM, id='notes1', name=f'obsidian-notes-v1-{PID}-{sha}.json',
                         size=str(len(self.data)), sha256Checksum=sha)

    def test_note_commits_and_parts_separate_from_record_batches(self):
        part = dict(self.item, id='notes2', name=self.item['name'].replace('v1-', 'v1-part-'))
        both = dict(files=[_ITEM, self.item, part])
        responses = [_FOLDER, dict(id='notes1'), self.item, dict(id='notes2'), part, both,
                     dict(files=[self.item], nextPageToken='page2'), dict(files=[part, _ITEM]), self.data]
        with patch.object(sync_drive, '_request', side_effect=responses) as http:
            drive = sync_drive.connect('sync1')
            for item in (self.item, part):
                self.assertEqual(drive.upload(item['name'], self.data), item)
            self.assertEqual(sync_log._catalog(drive), {_ITEM['name']: _ITEM})
            self.assertEqual(drive.list_note_files(), [self.item, part])
            queries = [parse_qs(urlsplit(call.args[0]).query) for call in http.call_args_list[5:]]
            self.assertIn("name contains 'obsidian-sync-v1-'", queries[0]['q'][0])
            self.assertIn("name contains 'obsidian-notes-v1-'", queries[1]['q'][0])
            self.assertEqual(queries[2]['pageToken'], ['page2'])
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'chunk'
                drive.download(part, path)
                self.assertEqual(path.read_bytes(), self.data)

    def test_note_metadata_keeps_owner_folder_name_and_checksum_boundaries(self):
        with patch.object(sync_drive, '_request', return_value=_FOLDER):
            drive = sync_drive.connect('sync1')
        for changed in (dict(ownedByMe=False), dict(shared=True), dict(trashed=True),
                        dict(parents=['other']), dict(sha256Checksum='0' * 64),
                        dict(name=self.item['name'].replace(PID, '../')),
                        dict(mimeType='text/plain'), dict(size='4194305')):
            with self.subTest(changed=changed), patch.object(
                    sync_drive, '_request', return_value=dict(files=[dict(self.item, **changed)])):
                with self.assertRaises(ValueError):
                    drive.list_note_files()
        with patch.object(sync_drive, '_request', side_effect=AssertionError('unexpected upload')), \
                self.assertRaises(ValueError):
            drive.upload(self.item['name'], self.data + b'\n')


class NoteStoreTests(unittest.TestCase):
    def setUp(self):
        self.cloud = Cloud()

    def test_independent_pc_reads_all_chunks_and_reuses_content_without_names_or_duplicate_writes(self):
        raw = b'\x00\xff\r\n' + bytes(range(256)) * 20000
        store = Store(self.cloud, [PID])
        parts = store.put_bytes(PID, raw)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(body) < 4 * 1024**2 for body in self.cloud.data.values()))
        self.assertTrue(store.has_parts(PID, parts))
        self.assertEqual(store.commits(PID), set())
        doc = {'title': '회의록', 'parts': parts}
        sha = store.put_commit(PID, doc)
        self.assertEqual(store.commits(PID), {sha})
        self.assertTrue(all('회의록' not in name for name in self.cloud.data))
        self.assertFalse(sync_log._catalog(self.cloud))
        other = Store(self.cloud, {PID})
        self.assertEqual(other.read_commit(PID, sha), doc)
        self.assertEqual(other.read_bytes(PID, parts, len(raw), digest(raw)), raw)
        before = list(self.cloud.writes)
        self.assertEqual(other.put_bytes(PID, raw), parts)
        self.assertEqual(other.put_commit(PID, doc), sha)
        self.assertEqual(self.cloud.writes, before)

    def test_project_selection_prevents_cross_reads_and_cross_writes(self):
        store = Store(self.cloud, [PID])
        raw = b'only on the first project'
        parts = store.put_bytes(PID, raw)
        sha = store.put_commit(PID, {'parts': parts})
        other = Store(self.cloud, {OTHER})
        self.assertFalse(other.commits(OTHER))
        self.assertFalse(other.has_parts(OTHER, parts))
        before = list(self.cloud.writes)
        with self.assertRaises(ValueError):
            other.read_commit(OTHER, sha)
        with self.assertRaises(ValueError):
            other.read_commit(PID, sha)
        with self.assertRaises(ValueError):
            other.read_bytes(OTHER, parts, len(raw), digest(raw))
        with self.assertRaises(ValueError):
            other.put_bytes(PID, raw)
        with self.assertRaises(ValueError):
            other.put_commit(PID, {})
        with self.assertRaises(ValueError):
            Store(self.cloud, ['../'])
        self.assertEqual(self.cloud.writes, before)
        self.assertFalse(self.cloud.reads)

    def test_interrupted_upload_and_missing_or_damaged_parts(self):
        store = Store(self.cloud, [PID])
        raw = b'test'
        parts = store.put_bytes(PID, raw)
        other = Store(self.cloud, [PID])
        self.assertFalse(other.commits(PID))
        self.assertTrue(other.has_parts(PID, parts))
        sha = other.put_commit(PID, {'parts': parts})
        name = self.cloud.writes[0]
        self.cloud.data[name] += b'X'
        with self.assertRaises(ValueError):
            other.read_bytes(PID, parts, len(raw), digest(raw))
        with self.assertRaises(ValueError):
            Store(self.cloud, [PID])
        del self.cloud.data[name]
        another = Store(self.cloud, [PID])
        self.assertEqual(another.commits(PID), {sha})
        self.assertFalse(another.has_parts(PID, parts))
        with self.assertRaises(ValueError):
            another.read_bytes(PID, parts, len(raw), digest(raw))

    def test_exact_bounds_empty_files_and_invalid_references(self):
        store = Store(self.cloud, [PID])
        self.assertEqual(store.put_bytes(PID, b''), [])
        self.assertTrue(store.has_parts(PID, []))
        self.assertEqual(store.read_bytes(PID, [], 0, digest(b'')), b'')
        with self.assertRaises(ValueError):
            store.put_bytes(PID, b'x' * (32 * 1024**2 + 1))
        with self.assertRaises(ValueError):
            store.put_commit(PID, {'doc': 'x' * (4 * 1024**2)})
        self.assertFalse(self.cloud.writes)
        parts = store.put_bytes(PID, b'x')
        for size, sha, refs in [(2, digest(b'x'), parts), (1, digest(b'y'), parts),
                                (1, digest(b'x'), parts * 2), (True, digest(b'x'), parts),
                                (1, digest(b'x'), [None]), (0, digest(b'y'), []),
                                (1, digest(b'x'), ['../']), (0, digest(b''), None)]:
            with self.subTest(size=size, refs=refs), self.assertRaises(ValueError):
                store.read_bytes(PID, refs, size, sha)

    def test_upload_mismatch_and_duplicate_commit_keys_rejected(self):
        class BadReceipt(Cloud):
            def upload(self, name, data):
                return dict(super().upload(name, data), parents=['elsewhere'])

        with self.assertRaises(ValueError):
            Store(BadReceipt(), [PID]).put_bytes(PID, b'attachment')
        raw = b'{"x":1,"x":2}'
        sha = digest(raw)
        self.cloud.data[f'obsidian-notes-v1-{PID}-{sha}.json'] = raw
        with self.assertRaises(ValueError):
            Store(self.cloud, [PID]).read_commit(PID, sha)

    def test_rejected_upload_is_not_visible_or_reused_during_this_exchange(self):
        class WrongSize(Cloud):
            def upload(self, name, data):
                return dict(super().upload(name, data), size='1')

        store = Store(WrongSize(), [PID])
        with self.assertRaises(ValueError):
            store.put_commit(PID, {'files': []})
        self.assertFalse(store.commits(PID))

    def test_reject_non_private_metadata_in_selected_projects_only(self):
        sha = Store(self.cloud, [PID]).put_commit(PID, {'files': []})
        meta = self.cloud.metadata(self.cloud.writes[0])
        for changed in (dict(shared=True), dict(ownedByMe=False), dict(mimeType='text/plain')):
            with self.subTest(changed=changed), patch.object(self.cloud, 'list_files',
                                                            return_value=[dict(meta, **changed)]):
                self.assertNotIn(sha, Store(self.cloud, [OTHER]).commits(OTHER))
                with self.assertRaises(ValueError):
                    Store(self.cloud, [PID])
