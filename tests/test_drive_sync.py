"""End-to-end two-PC exchange using a shared append-only Drive in memory."""
from copy import deepcopy
import json
import os
from pathlib import Path
from unittest.mock import patch

from obsidian_agent.daily_chat import policy_path, select_source
from obsidian_agent.display_numbers import numbered_sources, read_numbers
from obsidian_agent.drive_backup import configure_default, list_targets
from obsidian_agent.drive_sync import sync_once
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.portable_backup import rehearse
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.project_identity import resolve_project
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import atomic, digest, encoded
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from obsidian_agent.search_scope import list_group_conversations
from tests.record_helpers import RecordCase


class Cloud:
    folder_id = 'private-sync'

    def __init__(self):
        self.data = {}
        self.reads, self.writes, self.lists = [], [], 0
        self.offline = False

    def metadata(self, name):
        body = self.data[name]
        return dict(id=digest(name.encode()), name=name, parents=[self.folder_id], trashed=False,
                    size=str(len(body)), sha256Checksum=digest(body), version='1')

    def list_files(self):
        self.lists += 1
        if self.offline:
            raise OSError('offline')
        return [self.metadata(name) for name in reversed(self.data)]

    def download(self, item, destination):
        self.reads.append(item['name'])
        with destination.open('xb') as f:
            f.write(self.data[item['name']])

    def upload(self, name, data):
        assert name not in self.data
        assert name.endswith(digest(data)+'.json')
        assert len(data) <= 4 * 1024 ** 2
        self.writes.append(name)
        self.data[name] = data
        return self.metadata(name)


class SyncCase(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.a = self.vault
        self.b = self.root / 'pc-b'
        self.b.mkdir()
        self.code_b = self.root / 'code-b'
        self.code_b.mkdir()
        self.cloud = Cloud()
        configure_default(self.a, 'nightly', 'nightly-job', [self.pid])
        self.bind = {self.pid: str(self.code_b)}

    def record(self, vault, key, text=None, *, pid=None):
        store = RecordStore(vault, pid or self.pid)
        src = self.source(key)
        src['session_id'] = key
        src['messages'][0]['text'] = text or key
        return store.append(json.dumps({'prompt': text or key}, ensure_ascii=False).encode() + b'\r\n', src)

    def raw(self, vault):
        return {p.relative_to(vault): p.read_bytes() for kind in ['receipts', 'raw']
                for p in (vault/'projects').glob('*/.obsidian_agent/records/'+kind+'/*.json')}

    def sync(self, vault, **options):
        return sync_once(vault, self.cloud, **options)


class DriveSyncTests(SyncCase):
    def test_restore_two_way_with_local_paths_pins_numbers_and_unchanged_backup(self):
        row = self.record(self.a, 'one', '원문 그대로 ✓\n')
        project_records(self.a, self.pid)
        atomic(policy_path(self.a), encoded(dict(schema=1, sources={})))
        select_source(self.a, self.pid, 'claude', 'stable')
        McpChat(self.a, self.pid).configure()
        numbered_sources(self.a, self.pid)
        cid = next(iter(read_numbers(self.a)[1][self.pid]))
        groups = ProjectGroups(self.a)
        g = groups.create('two PCs', [dict(project_id=self.pid, mode='selected',
                                           source_conversation_ids=[cid])])
        groups.set_default(self.pid, g['group_id'])
        before = self.raw(self.a)
        first = self.sync(self.a)
        self.assertEqual(first['uploaded_records'], 1)
        self.assertEqual(first['status'], 'synced')
        self.assertEqual(self.sync(self.b, project_roots=self.bind)['downloaded_records'], 1)
        self.assertEqual(read_numbers(self.a), read_numbers(self.b))
        self.assertEqual(self.raw(self.b), before)
        self.assertEqual(resolve_project(self.b, 'claude', source_project='stable')['project_id'], self.pid)
        self.assertEqual(resolve_project(self.b, 'codex', cwd=self.code_b)['project_id'], self.pid)
        self.assertIsNone(resolve_project(self.b, 'codex', cwd=self.repo))
        self.assertEqual(list_targets(self.a), list_targets(self.b))
        self.assertEqual(list_group_conversations(self.b, project_id=self.pid)['group_id'], g['group_id'])
        self.assertTrue(McpChat(self.b, self.pid).config_path.exists())
        self.assertEqual(RecordStore(self.b, self.pid).read(row['record_id'])[1],
                         self.store.read(row['record_id'])[1])
        self.cloud.reads.clear()
        self.cloud.writes.clear()
        self.sync(self.b)
        self.sync(self.a)
        self.assertEqual((self.cloud.reads, self.cloud.writes), ([], []))
        self.record(self.b, 'two')
        self.assertEqual(self.sync(self.b)['uploaded_records'], 1)
        self.assertEqual(self.sync(self.a)['downloaded_records'], 1)
        self.assertTrue(all(self.raw(self.a)[k] == v for k, v in before.items()))
        self.assertEqual(self.registry.get(self.pid)['project_root'], self.reg['project_root'])
        self.assertEqual(self.store.verify(), dict(record_count=2, orphan_blobs=[]))
        report = rehearse(self.a, self.pid, self.root / 'nightly')
        self.assertTrue(report['local_restore_verified'])
        self.assertEqual(report['verified_message_links'], 2)
        self.assertFalse(any((self.root / 'nightly/restored').rglob('drive-sync')))

    def test_offline_divergent_sequences_converge_without_echo_or_rewrite(self):
        self.record(self.a, 'common')
        self.sync(self.a)
        self.sync(self.b)
        self.cloud.offline = True
        for pc, key in ((self.a, 'left'), (self.b, 'right')):
            self.record(pc, key)
            with self.assertRaises(OSError):
                self.sync(pc)
        before = {pc:self.raw(pc) for pc in (self.a, self.b)}
        self.cloud.offline = False
        for pc in (self.a, self.b, self.a, self.b):
            self.sync(pc)
        for pc in before:
            store = RecordStore(pc, self.pid)
            self.assertEqual([r['sequence'] for r in store.verified_rows()], [1, 2, 3])
            self.assertEqual({r['source']['session_id'] for r in store.list()}, {'left','right','common'})
            self.assertTrue(before[pc].items() <= self.raw(pc).items())
        self.assertEqual(self.sync(self.a)['uploaded_records'], 0)

    def test_concurrent_branches_merge_disjoint_groups_on_a_new_pc(self):
        self.record(self.a, 'same')
        self.sync(self.a)
        self.sync(self.b)
        common = self.cloud.list_files()
        for pc, title in ((self.a, 'first'), (self.b, 'second')):
            ProjectGroups(pc).create(title, [dict(project_id=self.pid, mode='all')])
            with patch.object(self.cloud, 'list_files', return_value=common):
                self.sync(pc)
        c = self.root / 'third'
        c.mkdir()
        for pc in (c, self.a, self.b):
            self.sync(pc)
            self.assertEqual({g['name'] for g in ProjectGroups(pc).list()}, {'first','second'})
            self.assertEqual(len(RecordStore(pc, self.pid).list()), 1)

    def test_concurrent_number_conflict_keeps_local_and_remote_reservations(self):
        self.record(self.a, 'common')
        numbered_sources(self.a, self.pid)
        self.sync(self.a)
        self.sync(self.b)
        for pc, name in ((self.a, 'left'),(self.b, 'right')):
            self.record(pc, name)
            numbered_sources(pc, self.pid)
        self.sync(self.a)
        before = self.raw(self.b), read_numbers(self.b), deepcopy(self.cloud.data)
        with self.assertRaisesRegex(ValueError, '(?i)number'):
            self.sync(self.b)
        self.assertEqual((self.raw(self.b),read_numbers(self.b),self.cloud.data),before)

    def test_failed_commit_is_invisible_and_retries_without_duplicate_parts(self):
        self.record(self.a,'first')
        upload = self.cloud.upload
        def interrupt(name, data):
            if '-part-' not in name:
                raise OSError('lost internet')
            return upload(name,data)
        with patch.object(self.cloud, 'upload', side_effect=interrupt), self.assertRaises(OSError):
            self.sync(self.a)
        self.assertEqual(len(self.cloud.writes), 1)
        self.sync(self.b)
        self.assertFalse(ProjectRegistry(self.b).list())
        self.sync(self.a)
        self.sync(self.b)
        self.assertEqual(len(RecordStore(self.b,self.pid).list()), 1)
        self.assertEqual(len([n for n in self.cloud.writes if '-part-' in n]), 1)

    def test_tampering_missing_parts_duplicate_delivery_and_interrupted_ack(self):
        self.record(self.a,'origin')
        uploaded = self.cloud.upload
        def lose_ack(name, data):
            result = uploaded(name, data)
            if '-part-' not in name:
                raise OSError('lost acknowledgement')
            return result
        with patch.object(self.cloud,'upload',side_effect=lose_ack), self.assertRaises(OSError):
            self.sync(self.a)
        self.sync(self.a)
        self.assertEqual(len(self.cloud.writes),2)
        part = next(n for n in self.cloud.data if '-part-' in n)
        data = self.cloud.data.pop(part)
        with self.assertRaises(ValueError):
            self.sync(self.b)
        self.cloud.data[part] = data+b'x'
        with self.assertRaises(ValueError):
            self.sync(self.b)
        self.assertFalse(ProjectRegistry(self.b).list())
        self.cloud.data[part] = data
        self.sync(self.b)
        self.cloud.data.pop(part)
        with self.assertRaises(ValueError):
            self.sync(self.a)
        self.assertEqual(self.raw(self.a),self.raw(self.b))

    def test_interrupted_first_install_retries_after_registry_and_before_backup_policy(self):
        self.record(self.a, 'first')
        self.sync(self.a)
        with patch('obsidian_agent.sync_apply.apply_records', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.sync(self.b)
        self.assertEqual(len(ProjectRegistry(self.b).list()), 1)
        self.assertFalse((self.b/'.obsidian_agent/drive-backup.json').exists())
        self.assertEqual(self.sync(self.b)['downloaded_records'], 1)
        self.assertEqual(self.raw(self.a),self.raw(self.b))
        self.assertEqual(list_targets(self.a),list_targets(self.b))

    def test_retry_rebuilds_views_if_process_exits_after_receipt_publication(self):
        self.record(self.a, 'first')
        self.sync(self.a)
        with patch('obsidian_agent.drive_sync.project_records', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.sync(self.b)
        before = self.raw(self.b)
        result = self.sync(self.b)
        self.assertEqual((result['uploaded_records'], result['downloaded_records']), (0,0))
        self.assertEqual(self.raw(self.b),before)
        self.assertTrue(RecordStore(self.b,self.pid)._path('views.json').is_file())

    def test_stopped_project_propagates_pause_and_existing_bindings_survive_resume(self):
        self.record(self.a, 'origin')
        self.sync(self.a)
        self.sync(self.b,project_roots=self.bind)
        self.record(self.b, 'offline')
        self.registry.set_enabled(self.pid, False, self.registry.get(self.pid)['revision'])
        self.sync(self.a)
        self.assertEqual(self.sync(self.b)['uploaded_records'], 0)
        self.assertIsNone(resolve_project(self.b,'codex',cwd=self.code_b))
        self.registry.set_enabled(self.pid, True, self.registry.get(self.pid)['revision'])
        self.sync(self.a)
        self.assertEqual(self.sync(self.b)['uploaded_records'], 1)
        self.assertEqual(resolve_project(self.b,'codex',cwd=self.code_b)['project_id'],self.pid)
        self.sync(self.a)
        self.assertEqual(len(self.store.list()), 2)

    def test_large_event_part_boundaries_and_no_partial_apply(self):
        with patch('obsidian_agent.sync_log._CHUNK', 2048):
            data = os.urandom(22000)
            row = self.store.append(data, self.source('large'))
            self.sync(self.a)
        self.assertGreater(len(self.cloud.data), 3)
        self.sync(self.b)
        self.assertEqual(RecordStore(self.b,self.pid).read(row['record_id'])[1], data)

    def test_previously_synchronized_receipt_removed_locally_is_never_reported_successful(self):
        row=self.record(self.a,'first')
        self.sync(self.a)
        self.store._path('receipts/'+row['record_id']+'.json').unlink()
        writes=self.cloud.writes.copy()
        with self.assertRaises(ValueError):
            self.sync(self.a)
        self.assertEqual(self.cloud.writes,writes)

    def test_opted_out_project_data_and_local_setup_never_leave_machine(self):
        private = self.registry.register(None, 'private', ['claude'])['project_id']
        configure_default(self.a, 'nightly', 'nightly-job', [self.pid])
        self.record(self.a,'one')
        self.record(self.a,'sensitive',pid=private)
        atomic(self.store._path('client-setup.json'), encoded({'token':'secret'}))
        self.sync(self.a, project_ids=[self.pid])
        self.sync(self.b, project_ids=[self.pid])
        self.assertEqual([r['project_id'] for r in ProjectRegistry(self.b).list()], [self.pid])
        self.assertFalse(RecordStore(self.b,self.pid)._path('client-setup.json').exists())
        self.assertIsNone(ProjectRegistry(self.b).get(self.pid)['project_root'])
        self.assertEqual(RecordStore(self.b,self.pid).verify()['record_count'], 1)
        self.assertFalse((self.b/'.obsidian_agent/backup-status').exists())
        with self.assertRaises(ValueError):
            self.sync(self.b, project_ids=[private])
