"""Portable settings do not authorize new data sources, broaden groups or reassign numbers."""
from copy import deepcopy
import uuid

from obsidian_agent.daily_chat import policy_path, select_source
from obsidian_agent.display_numbers import number_registry
from obsidian_agent.drive_backup import configure_default
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.project_groups import ProjectGroups, _revision
from obsidian_agent.record_io import atomic, encoded, now
from obsidian_agent.sync_settings import (canonical_group, empty_settings, merge_settings,
                                           portable_settings, validate_settings)
from tests.record_helpers import RecordCase


class SyncSettingsTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.other = self.registry.register(None, 'unrelated project', ['claude'])['project_id']
        self.groups = ProjectGroups(self.vault)

    def snapshot(self):
        return {p.relative_to(self.vault): p.read_bytes() for p in self.vault.rglob('*') if p.is_file()}

    def test_scoped_read_is_private_and_never_assigns_numbers(self):
        configure_default(self.vault, 'backup-folder', 'job', [self.pid])
        atomic(policy_path(self.vault), encoded(dict(schema=1, sources={}, token='private')))
        select_source(self.vault, self.pid, 'claude', 'source')
        select_source(self.vault, self.other, 'claude', 'private binding')
        McpChat(self.vault, self.pid).configure()
        McpChat(self.vault, self.other).configure()
        rows = self.registry.list()
        rows[0]['extra_secret'] = 'private credentials'
        rows[0]['drive_backup']['authorization'] = 'private key'
        self.registry._save(rows)
        first = self.groups.create('sharing', [dict(project_id=self.pid, mode='all')])
        self.groups.set_default(self.pid, first['group_id'])
        self.groups.create('private group', [dict(project_id=pid, mode='all') for pid in (self.pid, self.other)])
        before = self.snapshot()
        data = portable_settings(self.vault, {self.pid})
        self.assertEqual(before, self.snapshot())
        self.assertEqual(set(data['projects']), {self.pid})
        self.assertEqual(data['mcp_chat'], {self.pid: {'schema': 1}})
        self.assertEqual(data['daily'], dict(schema=1, sources={self.pid: {'claude': 'source'}}))
        self.assertEqual(data['drive']['folder_id'], 'backup-folder')
        self.assertEqual(data['groups']['defaults'], {self.pid: first['group_id']})
        self.assertEqual(data['numbers'], number_registry({}, {}))
        for text in ('project_root', 'vault_root', 'private', self.other, 'configured_at', 'unrelated project'):
            self.assertNotIn(text.encode(), encoded(data))

    def test_restore_revision_changes_are_not_settings_changes(self):
        group = self.groups.create('stable')
        before = portable_settings(self.vault, {self.pid})
        saved = self.groups._load()
        entry = saved['groups'][0]
        entry['version'] = uuid.uuid4().int
        entry['revision'] = _revision(entry)
        self.groups._save(saved)
        self.assertNotEqual(entry['revision'], group['revision'])
        self.assertEqual(before, portable_settings(self.vault, {self.pid}))
        self.assertEqual(canonical_group(entry), before['groups']['groups'][0])

    def test_invalid_local_policy_or_config_is_not_exported(self):
        for name in (policy_path(self.vault), self.store._path('mcp-chat.json')):
            for invalid in ([], {'schema': True, 'sources': {}}):
                atomic(name, encoded(invalid))
                with self.assertRaises(ValueError):
                    portable_settings(self.vault, [self.pid])
            atomic(name, encoded(dict(schema=1, sources={})))

    def test_bootstrap_and_disjoint_registration_updates_in_both_orders(self):
        local = portable_settings(self.vault, {self.pid})
        remote = portable_settings(self.vault, {self.other})
        expected = portable_settings(self.vault, {self.pid, self.other})
        self.assertEqual(merge_settings(None, local, remote), expected)
        self.assertEqual(merge_settings(empty_settings(), remote, local), expected)
        left, right = deepcopy(expected), deepcopy(expected)
        row = right['projects'][self.pid]
        row['enabled'] = False
        row['intervals'][0]['end'] = now()
        left['projects'][self.pid]['relay_sources'] = {'claude': 'one'}
        right['projects'][self.pid]['relay_sources'] = {'chatgpt': 'two'}
        left['mcp_chat'][self.other] = {'schema': 1}
        merged = merge_settings(expected, left, right)
        self.assertFalse(merged['projects'][self.pid]['enabled'])
        self.assertEqual(merged['projects'][self.pid]['relay_sources'], {'claude': 'one', 'chatgpt': 'two'})
        self.assertEqual(merged['mcp_chat'], left['mcp_chat'])
        self.assertEqual(merge_settings(expected, right, left), merged)
        self.assertTrue(expected['projects'][self.pid]['enabled'])

    def test_disjoint_group_updates_deletion_and_defaults(self):
        group = self.groups.create('one', [dict(project_id=self.pid, mode='all')])
        self.groups.set_default(self.pid, group['group_id'])
        base = portable_settings(self.vault, {self.pid})
        self.groups.create('two', [dict(project_id=self.pid, mode='all')])
        left = portable_settings(self.vault, {self.pid})
        right = deepcopy(base)
        right['groups'] = empty_settings()['groups']
        merged = merge_settings(base, left, right)
        self.assertEqual([g['name'] for g in merged['groups']['groups']], ['two'])
        self.assertEqual(merged['groups']['defaults'], {})
        self.assertEqual(merge_settings(base, right, left), merged)

    def test_concurrent_group_edits_and_pin_changes_do_not_widen_selection(self):
        self.groups.create('one', [dict(project_id=self.pid, mode='all')])
        base = portable_settings(self.vault, {self.pid})
        group = base['groups']['groups'][0]
        pin = dict(source_conversation_id='1' * 64, anchor_record_id='2' * 64, session_hash='3' * 64)
        group['members'][0].update(mode='selected', chat_refs=[pin])
        group['revision'] = _revision(group)
        left = deepcopy(base)
        edited = left['groups']['groups'][0]
        edited['members'][0]['chat_refs'][0]['session_hash'] = '4' * 64
        edited['revision'] = _revision(edited)
        with self.assertRaises(ValueError):
            merge_settings(base, left, base)
        left = portable_settings(self.vault, {self.pid})
        right = deepcopy(base)
        right['groups']['groups'][0] = canonical_group(dict(group, name='renamed'))
        with self.assertRaises(ValueError):
            merge_settings(base, left, right)
        self.assertEqual(group['members'][0]['chat_refs'], [pin])

    def test_distinct_daily_sources_merge_and_duplicates_are_rejected(self):
        atomic(policy_path(self.vault), encoded(dict(schema=1, sources={})))
        base = portable_settings(self.vault, {self.pid, self.other})
        left, right = deepcopy(base), deepcopy(base)
        left['daily']['sources'][self.pid] = {'claude': 'one'}
        right['daily']['sources'][self.pid] = {'chatgpt': 'two'}
        merged = merge_settings(base, left, right)
        self.assertEqual(merged['daily']['sources'][self.pid], {'claude': 'one', 'chatgpt': 'two'})
        right['daily']['sources'][self.other] = {'claude': 'one'}
        with self.assertRaises(ValueError):
            merge_settings(base, left, right)
        right['daily']['sources'] = {self.pid: {'claude': 'two'}}
        with self.assertRaises(ValueError):
            merge_settings(base, left, right)

    def test_never_delete_rename_or_redirect_registered_projects(self):
        base = portable_settings(self.vault, {self.pid})
        renamed = deepcopy(base)
        renamed['projects'][self.pid]['project_name'] = 'elsewhere'
        for changed in (renamed, empty_settings()):
            with self.assertRaises(ValueError):
                merge_settings(base, base, changed)

    def test_merge_only_compatible_numbers_and_preserve_reserved_ids(self):
        project_slots = {self.pid: 1, self.other: 2}
        original = number_registry(project_slots, {self.pid: {}, self.other: {'a' * 64: 1}})
        atomic(self.vault / '.obsidian_agent/display-numbers.json', encoded(original))
        base = portable_settings(self.vault, {self.pid})
        self.assertEqual(base['numbers'], original)
        left, right = deepcopy(base), deepcopy(base)
        left['numbers'] = number_registry(project_slots, {self.pid: {'b' * 64: 1}, self.other: {}})
        merged = merge_settings(base, left, right)
        self.assertEqual(merged['numbers']['chats'][self.other], {'a' * 64: 1})
        self.assertEqual(merged['numbers']['chats'][self.pid], {'b' * 64: 1})
        right['numbers'] = number_registry(project_slots, {self.pid: {'c' * 64: 1}, self.other: {}})
        with self.assertRaises(ValueError):
            merge_settings(base, left, right)
        self.assertEqual(base['numbers'], original)

    def test_reject_untrusted_settings_before_merge(self):
        configure_default(self.vault, 'folder', 'job', [self.pid])
        base = portable_settings(self.vault, {self.pid})
        for change in (
                lambda data: data.update(unexpected=True),
                lambda data: data['projects'][self.pid].update(project_root='C:/unsafe'),
                lambda data: data['projects'][self.pid].update(project_name='../other'),
                lambda data: data['projects'][self.pid].update(project_name='A/.obsidian_agent/C'),
                lambda data: data['projects'][self.pid].update(project_id=self.other),
                lambda data: data['projects'][self.pid].update(clients=['../not-a-client']),
                lambda data: data['projects'][self.pid].update(enabled=1),
                lambda data: data['projects'][self.pid]['drive_backup'].update(extra='unsafe'),
                lambda data: data['mcp_chat'].update({self.other: {'schema': 1}}),
                lambda data: data.update(daily=dict(schema=1, sources={self.other: {'claude': 'external'}})),
                lambda data: data['drive'].update(folder_id='https://wrong'),
                lambda data: data['numbers'].update(sha256='a' * 64)):
            bad = deepcopy(base)
            change(bad)
            with self.assertRaises(ValueError):
                validate_settings(bad)
