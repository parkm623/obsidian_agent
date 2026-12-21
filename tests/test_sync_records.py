"""Offline record exchange between independent temporary vaults."""
import base64
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import atomic, digest, encoded, recording_lock
from obsidian_agent.record_store import RecordStore
from obsidian_agent.sync_records import (apply_records, export_records, fingerprint, plan_records,
                                         record_key)
from tests.record_helpers import RecordCase


class SyncRecordTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.peer = self.root / 'peer'
        self.peer.mkdir()
        self.peer_registry = ProjectRegistry(self.peer)
        self.peer_registry._save([self.reg])
        self.peer_store = RecordStore(self.peer, self.pid)
        self.raw = b'\xef\xbb\xbf{"prompt":"hello"}\r\n'

    def incoming(self, event='a', raw=None):
        raw = self.raw if raw is None else raw
        row = self.store.append(raw, self.source(event))
        return dict(receipt=row, raw_b64=base64.b64encode(raw).decode('ascii'))

    @staticmethod
    def resign(item):
        row = item['receipt']
        row.pop('receipt_sha256')
        row['receipt_sha256'] = digest(encoded(row))
        return item

    @staticmethod
    def immutable_files(vault):
        return {p.relative_to(vault): p.read_bytes() for p in vault.rglob('*.json')}

    def receive(self, vault, items):
        with recording_lock(vault):
            return apply_records(vault, plan_records(vault, [self.pid], items))

    def test_byte_exact_no_echo_and_independent_delivery_times(self):
        item = self.incoming()
        self.assertEqual(list(export_records(self.vault, [self.pid], {})), [item])
        self.assertEqual(record_key(item), self.pid + '/' + item['receipt']['record_id'])
        self.assertEqual(self.receive(self.peer, [item, deepcopy(item)]), [self.pid])
        self.assertEqual(self.peer_store.read(item['receipt']['record_id']), (item['receipt'], self.raw))
        before = self.immutable_files(self.peer)
        twin = deepcopy(item)
        twin['receipt']['received_at'] = '2026-08-01T00:00:00+00:00'
        self.resign(twin)
        self.assertEqual(self.receive(self.peer, [twin]), [])
        known = {record_key(twin): fingerprint(twin)}
        self.assertEqual(list(export_records(self.peer, [self.pid], known)), [])
        self.assertEqual(self.immutable_files(self.peer), before)

    def test_parallel_offline_sequences_preserve_each_local_receipt_and_all_originals(self):
        first = self.incoming('first')
        second = self.incoming('second', b'{"prompt":"second"}')
        local = self.peer_store.append(b'{"prompt":"local"}', self.source('local'))
        outbound = list(export_records(self.peer, [self.pid], {}))
        before = {v: self.immutable_files(v) for v in (self.vault, self.peer)}
        self.receive(self.peer, [second, first])
        self.receive(self.vault, outbound)
        self.assertEqual([r['record_id'] for r in self.peer_store.list()],
                         [local['record_id'], first['receipt']['record_id'], second['receipt']['record_id']])
        for vault in (self.vault, self.peer):
            store = RecordStore(vault, self.pid)
            self.assertEqual(store.verify(), {'record_count': 3, 'orphan_blobs': []})
            self.assertEqual([r['sequence'] for r in store.list()], [1, 2, 3])
            for path, content in before[vault].items():
                self.assertEqual((vault / path).read_bytes(), content)
            known = {record_key(item): fingerprint(item) for item in [first, second, *outbound]}
            self.assertEqual(list(export_records(vault, [self.pid], known)), [])
            self.assertEqual(self.receive(vault, [first, second, *outbound]), [])

    def test_incomplete_raw_only_retry_preserves_existing_blob_and_allows_other_receipts(self):
        first = self.incoming('first')
        second = self.incoming('second')
        blob = self.peer / first['receipt']['raw_path']
        atomic(blob, self.raw)
        original = blob.stat().st_mtime_ns
        self.receive(self.peer, [first, second])
        self.assertEqual(self.peer_store.verify(), {'record_count': 2, 'orphan_blobs': []})
        self.assertEqual(blob.stat().st_mtime_ns, original)
        self.assertEqual(blob.read_bytes(), self.raw)

    def test_scope_and_proposed_registration_verified_before_any_data_writes(self):
        item = self.incoming()
        with self.assertRaises(ValueError):
            plan_records(self.peer, [], [item])
        new = self.root / 'new-vault'
        new.mkdir()
        with self.assertRaises(ValueError):
            plan_records(new, [self.pid], [item])
        with self.assertRaises(ValueError):
            plan_records(new, [self.pid], [item], registrations=[dict(self.reg, project_name='wrong')])
        plan = plan_records(new, [self.pid], [item], registrations=[self.reg])
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0].project_id, self.pid)
        self.assertEqual(list(new.iterdir()), [])
        with recording_lock(new):
            ProjectRegistry(new)._save([self.reg])
            apply_records(new, plan)
        self.assertEqual(RecordStore(new, self.pid).list(), self.store.list())

    def test_invalid_raw_source_metadata_and_paths_abort_before_publication(self):
        first = self.incoming('first')
        second = self.incoming('second')
        before = self.immutable_files(self.peer)
        corrupt = [dict(second, raw_b64='invalid'), dict(second, raw_b64='YmFk'),
                   dict(second, receipt=dict(second['receipt'], receipt_sha256='0' * 64)), {},
                   dict(second, receipt=None)]
        for key, value in (('raw_path', '../escape.json'), ('raw_sha256', '../escape'),
                           ('project_id', 'outside'), ('record_id', '../receipt'),
                           ('record_id', 'a' * 64), ('sequence', False), ('sequence', 0),
                           ('received_at', 'invalid'), ('source', None),
                           ('source', dict(self.source('second'), messages=[None]))):
            item = deepcopy(second)
            item['receipt'][key] = value
            corrupt.append(self.resign(item))
        for index, bad in enumerate(corrupt):
            with self.subTest(index=index), self.assertRaises(ValueError):
                plan_records(self.peer, [self.pid], [first, bad])
        self.assertEqual(self.immutable_files(self.peer), before)

    def test_same_id_different_sources_fail_locally_in_batch_and_in_known_index(self):
        item = self.incoming()
        changed = deepcopy(item)
        changed['receipt']['source']['messages'][0]['text'] = 'changed'
        self.resign(changed)
        with self.assertRaises(ValueError):
            plan_records(self.peer, [self.pid], [item, changed])
        with self.assertRaises(ValueError):
            plan_records(self.vault, [self.pid], [changed])
        with self.assertRaises(ValueError):
            list(export_records(self.vault, [self.pid], {record_key(item): fingerprint(changed)}))
        self.assertEqual(self.store.read(item['receipt']['record_id']), (item['receipt'], self.raw))

    def test_no_raw_reads_for_known_items_and_no_extra_projects_exported(self):
        item = self.incoming()
        other = self.registry.register(None, 'independent', ['claude'])['project_id']
        RecordStore(self.vault, other).append(self.raw, self.source('a'))
        known = {record_key(item): fingerprint(item)}
        first_blob = self.vault / item['receipt']['raw_path']
        read = Path.read_bytes

        def read_new(path):
            self.assertNotEqual(path, first_blob)
            return read(path)

        second = self.incoming('second', b'new')
        with patch.object(Path, 'read_bytes', read_new):
            self.assertEqual(list(export_records(self.vault, [self.pid], known)), [second])
        self.assertEqual(len(list(export_records(self.vault, [self.pid, other], known))), 2)

    def test_damaged_raw_files_are_never_replaced_or_sent(self):
        item = self.incoming()
        self.receive(self.peer, [item])
        blob = self.peer / item['receipt']['raw_path']
        blob.write_bytes(b'damaged')
        before = self.immutable_files(self.peer)
        with self.assertRaises(ValueError):
            list(export_records(self.peer, [self.pid], {}))
        with self.assertRaises(ValueError):
            plan_records(self.peer, [self.pid], [item])
        self.assertEqual(self.immutable_files(self.peer), before)

    def test_cached_noop_reads_neither_receipt_nor_blob_and_checks_known_hash(self):
        item = self.incoming()
        cached = {}
        self.assertEqual(list(export_records(self.vault, [self.pid], {}, receipt_cache=cached)), [item])
        known = {record_key(item): fingerprint(item)}
        read = Path.read_bytes

        def read_non_record(path):
            self.assertFalse(path.is_relative_to(self.store.root))
            return read(path)

        with patch.object(Path, 'read_bytes', read_non_record):
            self.assertEqual(list(export_records(self.vault, [self.pid], known, receipt_cache=cached)), [])
            with self.assertRaises(ValueError):
                list(export_records(self.vault, [self.pid], {record_key(item): 'a' * 64}, receipt_cache=cached))
        # A local cache alone is not proof that this file is in the current Drive folder.
        self.assertEqual(list(export_records(self.vault, [self.pid], {}, receipt_cache=cached)), [item])
        second = self.incoming('second')
        self.assertEqual(list(export_records(self.vault, [self.pid], known, receipt_cache=cached)), [second])
        changed = deepcopy(item)
        changed['receipt']['source']['messages'][0]['text'] = 'a new interpretation'
        path = self.store._path('receipts/' + item['receipt']['record_id'] + '.json')
        atomic(path, encoded(self.resign(changed)['receipt']))
        with self.assertRaises(ValueError):
            list(export_records(self.vault, [self.pid], known, receipt_cache=cached))

    def test_empty_event_ids_support_immutable_random_record_ids(self):
        item = self.incoming(None, b'\x00\xff')
        self.assertEqual(list(export_records(self.vault, [self.pid], {})), [item])
        self.assertEqual(self.receive(self.peer, [item]), [self.pid])
        self.assertEqual(self.peer_store.read(item['receipt']['record_id']), (item['receipt'], b'\x00\xff'))

    def test_nonpositive_sequence_cannot_disappear_from_export(self):
        item = self.incoming()
        item['receipt']['sequence'] = 0
        path = self.store._path('receipts/' + item['receipt']['record_id'] + '.json')
        atomic(path, encoded(self.resign(item)['receipt']))
        with self.assertRaises(ValueError):
            list(export_records(self.vault, [self.pid], {}))

    def test_concurrent_writes_do_not_get_overwritten_by_stale_plan(self):
        item = self.incoming()
        plan = plan_records(self.peer, [self.pid], [item])
        self.peer_store.append(b'concurrent', self.source('event'))
        before = self.immutable_files(self.peer)
        with recording_lock(self.peer), self.assertRaises(ValueError):
            apply_records(self.peer, plan)
        self.assertEqual(self.immutable_files(self.peer), before)
        self.receive(self.peer, [item])
        self.assertEqual(self.peer_store.verify(), {'record_count': 2, 'orphan_blobs': []})
