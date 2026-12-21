"""Check settings changes together with real immutable record plans."""
from copy import deepcopy
from unittest.mock import patch

from obsidian_agent.conversation_access import list_source_conversations
from obsidian_agent.daily_chat import policy_path, select_source
from obsidian_agent.display_numbers import numbered_sources, read_numbers
from obsidian_agent.drive_backup import configure_default, list_targets
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import atomic, digest, encoded, read_json, recording_lock
from obsidian_agent.record_store import RecordStore
from obsidian_agent.sync_apply import apply_settings, plan_settings
from obsidian_agent.sync_records import export_records, plan_records
from obsidian_agent.sync_settings import canonical_group, merge_settings, portable_settings
from tests.record_helpers import RecordCase


class SyncApplyTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.target = self.root / 'pc'
        self.target.mkdir()
        self.pc = ProjectRegistry(self.target)
        self.local = self.pc.register(None, 'not shared', ['claude'])['project_id']
        self.local_groups = ProjectGroups(self.target)
        self.local_group = self.local_groups.create('local group', [dict(project_id=self.local, mode='all')])
        self.local_groups.set_default(self.local, self.local_group['group_id'])
        for vault in (self.vault, self.target):
            atomic(policy_path(vault), encoded(dict(schema=1, sources={})))
        select_source(self.target, self.local, 'claude', 'local')
        select_source(self.vault, self.pid, 'claude', 'remote')
        configure_default(self.vault, 'folder', 'job', [self.pid])
        self.store.append(b'{"prompt":"hello"}', self.source())
        McpChat(self.vault, self.pid).configure()
        cid = list_source_conversations(self.vault, self.pid)[0]['source_conversation_id']
        numbered_sources(self.vault, self.pid)
        self.groups = ProjectGroups(self.vault)
        self.group = self.groups.create('remote group', [dict(project_id=self.pid, mode='selected',
                                                                source_conversation_ids=[cid])])
        self.groups.set_default(self.pid, self.group['group_id'])
        self.remote = portable_settings(self.vault, [self.pid])
        self.local_state = portable_settings(self.target, [])
        self.incoming = list(export_records(self.vault, [self.pid], {}))

    def files(self):
        return {p.relative_to(self.target): p.read_bytes() for p in self.target.rglob('*')
                if p.is_file() and p.suffix != '.lock'}

    def sync(self, base=None, roots=None):
        current = portable_settings(self.target, [self.pid])
        merged = merge_settings(base, current, self.remote)
        with recording_lock(self.target):
            before = self.files()
            plan = plan_settings(self.target, current, merged, roots, base=base)
            records = plan_records(self.target, [self.pid], self.incoming, registrations=plan.registrations)
            self.assertEqual(self.files(), before)
            return apply_settings(self.target, plan, records)

    def test_register_then_publish_validated_pins_and_preserve_unrelated_settings(self):
        original = self.pc.get(self.local)
        self.assertEqual(self.sync(), [self.pid])
        self.assertEqual(self.pc.get(self.local), original)
        self.assertIsNone(self.pc.get(self.pid)['project_root'])
        self.assertEqual(self.pc.get(self.pid)['vault_root'], str(self.target))
        self.assertEqual(read_numbers(self.target), read_numbers(self.vault))
        self.assertEqual(list_targets(self.target), list_targets(self.vault))
        self.assertEqual(read_json(policy_path(self.target))['sources'][self.local], {'claude': 'local'})
        self.assertEqual(self.local_groups.resolve(project_id=self.local)['revision'], self.local_group['revision'])
        self.assertEqual(portable_settings(self.target, [self.pid]), self.remote)
        self.assertEqual(RecordStore(self.target, self.pid).list(), self.store.list())
        self.assertEqual(self.local_groups.resolve(project_id=self.pid)['group_id'], self.group['group_id'])
        before = self.files()
        with patch('obsidian_agent.sync_apply.atomic', side_effect=AssertionError('redundant write')):
            self.assertEqual(self.sync(self.remote), [])
        self.assertEqual(before, self.files())

    def test_root_activation_and_version_survive_group_edits(self):
        self.sync(roots={self.pid: str(self.repo)})
        original = self.pc.get(self.pid)
        self.assertEqual(original['project_root'], str(self.repo))
        initial_group = self.local_groups.resolve(project_id=self.pid)
        old = self.remote
        self.groups.update(self.group['group_id'], self.group['revision'], name='renamed')
        current = self.registry.get(self.pid)
        self.registry.set_enabled(self.pid, False, current['revision'])
        self.remote = portable_settings(self.vault, [self.pid])
        self.sync(old)
        updated = self.pc.get(self.pid)
        revision = updated.pop('revision')
        self.assertEqual(revision, digest(encoded(updated)))
        self.assertFalse(updated['enabled'])
        self.assertEqual(updated['project_root'], original['project_root'])
        self.assertNotEqual(self.local_groups.get(self.group['group_id'])['revision'], initial_group['revision'])
        self.assertEqual(portable_settings(self.target, [self.pid]), self.remote)
        with self.assertRaises(ValueError):
            self.sync(self.remote, roots={self.pid: str(self.vault)})

    def test_invalid_pin_never_publishes_group_or_numbers_and_retry_is_safe(self):
        good = deepcopy(self.remote)
        g = self.remote['groups']['groups'][0]
        g['members'][0]['chat_refs'][0]['session_hash'] = 'f' * 64
        self.remote['groups']['groups'][0] = canonical_group(g)
        with self.assertRaises(ValueError):
            self.sync()
        self.assertEqual(read_numbers(self.target), ({}, {}))
        self.assertEqual(len(self.local_groups.list()), 1)
        self.remote = good
        self.sync()
        self.assertEqual(RecordStore(self.target, self.pid).list(), self.store.list())
        self.assertEqual(portable_settings(self.target, [self.pid]), good)

    def test_duplicate_sources_local_project_and_unregistered_files_block_before_writing(self):
        for key, value in [('daily', dict(schema=1, sources={self.pid: {'claude': 'local'}})),
                           ('projects', {self.pid: dict(self.remote['projects'][self.pid], project_name='not shared')})]:
            before = self.files()
            with self.assertRaises(ValueError):
                plan_settings(self.target, self.local_state, dict(self.remote, **{key: value}))
            self.assertEqual(self.files(), before)
        atomic(self.target / 'projects/demo/note.md', b'mine')
        before = self.files()
        with self.assertRaises(ValueError):
            plan_settings(self.target, self.local_state, self.remote)
        self.assertEqual(self.files(), before)

    def test_overlapping_workspace_and_vault_are_rejected(self):
        for root in (self.root, self.target, 'relative'):
            with self.assertRaises(ValueError):
                plan_settings(self.target, self.local_state, self.remote, {self.pid: str(root)})
        self.pc.register(str(self.repo), 'other', ['codex'])
        with self.assertRaises(ValueError):
            plan_settings(self.target, self.local_state, self.remote, {self.pid: str(self.repo)})

    def test_late_registry_change_stops_publication(self):
        plan = plan_settings(self.target, self.local_state, self.remote)
        self.pc.register(None, 'created during sync', ['claude'])
        with recording_lock(self.target):
            before = self.files()
            with self.assertRaises(ValueError):
                apply_settings(self.target, plan, [])
            self.assertEqual(self.files(), before)

    def test_no_remote_redirection_of_existing_backup_or_loss_of_local_extensions(self):
        self.sync()
        rows = self.pc.list()
        registered = next(row for row in rows if row['project_id'] == self.pid)
        registered['drive_backup']['local_setting'] = 'device only'
        registered['revision'] = digest(encoded({k: v for k, v in registered.items() if k != 'revision'}))
        self.pc._save(rows)
        redirected = deepcopy(self.remote)
        redirected['projects'][self.pid]['drive_backup']['folder_id'] = 'elsewhere'
        with self.assertRaises(ValueError):
            plan_settings(self.target, self.remote, redirected)
        before = deepcopy(self.remote)
        current = self.registry.get(self.pid)
        self.registry.set_enabled(self.pid, False, current['revision'])
        self.remote = portable_settings(self.vault, [self.pid])
        self.sync(before)
        self.assertEqual(self.pc.get(self.pid)['drive_backup']['local_setting'], 'device only')

    def test_local_only_default_is_not_replaced_with_a_remote_scope(self):
        self.sync()
        linked = self.local_groups.create('both projects', [
            dict(project_id=pid, mode='all') for pid in (self.pid, self.local)])
        self.local_groups.set_default(self.pid, linked['group_id'])
        current = portable_settings(self.target, [self.pid])
        before = self.files()
        with self.assertRaises(ValueError):
            plan_settings(self.target, current, self.remote)
        self.assertEqual(self.files(), before)
