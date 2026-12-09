from unittest.mock import patch
from tests.record_helpers import RecordCase
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_io import digest


class StoreTests(RecordCase):
    def test_bytes_and_identity(self):
        raw = b'{"prompt":"hello"}'
        a = self.store.append(raw, self.source())
        self.assertEqual(a['raw_sha256'], digest(raw))
        self.assertEqual(self.store.read(a['record_id'])[1], raw)
        self.assertEqual(self.store.append(raw, self.source())['record_id'], a['record_id'])
        self.store.append(b'{"prompt": "hello"}', self.source())
        self.store.append(raw, self.source(None))
        self.store.append(raw, self.source(None))
        self.assertEqual(len(self.store.list()), 4)
        self.assertEqual([r['sequence'] for r in self.store.list()], [1, 2, 3, 4])

    def test_failure_keeps_blob_but_no_receipt_and_retry(self):
        with patch.object(self.store, '_publish_receipt', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                self.store.append(b'{}', self.source())
        self.assertEqual(self.store.list(), [])
        self.assertEqual(len(self.store.verify()['orphan_blobs']), 1)
        self.store.append(b'{}', self.source())
        self.assertEqual(self.store.verify()['orphan_blobs'], [])

    def test_corruption_and_rebuild(self):
        a = self.store.append(b'{}', self.source())
        before = {p: p.read_bytes() for p in self.store.root.rglob('*.json')}
        self.store.rebuild_index()
        self.assertEqual(before, {p: p.read_bytes() for p in self.store.root.rglob('*.json')})
        (self.vault / a['raw_path']).write_bytes(b'bad')
        with self.assertRaises(ValueError):
            self.store.read(a['record_id'])

    def test_stop_prevents_new_commit(self):
        self.registry.set_enabled(self.reg['project_id'], False, self.reg['revision'])
        with self.assertRaises(ValueError):
            self.store.append(b'{}', self.source())
        self.assertEqual(self.store.list(), [])

