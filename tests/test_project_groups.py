import os
from unittest.mock import patch

from obsidian_agent.conversation_access import list_source_conversations
from obsidian_agent.record_io import encoded, read_json
from tests.record_helpers import RecordCase


class ProjectGroupTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))
        from obsidian_agent.project_groups import ProjectGroups
        self.groups = ProjectGroups(self.vault)
        self.pid = self.reg['project_id']
        self.path = self.vault / '.obsidian_agent/project-groups.json'
        self.whole = dict(project_id=self.pid, mode='all')

    def chat(self, session):
        src = dict(self.source(), session_id=session, conversation_title=session)
        src['messages'][0]['text'] = 'private body: ' + session
        self.store.append(encoded(src), src)
        return next(row['source_conversation_id'] for row in list_source_conversations(self.vault, self.pid)
                    if row['title'] == session)

    def test_empty_registry_reads_are_pure_and_group_edit_is_versioned(self):
        self.assertEqual(self.groups.list(), [])
        self.assertFalse(self.path.exists())
        created = self.groups.create(' 운영 ', [self.whole])
        gid = created['group_id']
        self.assertEqual(created['name'], '운영')
        self.assertEqual(created, type(self.groups)(self.vault).get(gid))
        self.assertEqual(self.groups.list(self.pid)[0]['group_id'], gid)
        renamed = self.groups.update(gid, created['revision'], name='다른 이름')
        self.assertNotEqual(renamed['revision'], created['revision'])
        before = self.path.read_bytes()
        for action in (lambda: self.groups.delete(gid, created['revision']),
                       lambda: self.groups.update(gid, created['revision'], members=[]),
                       lambda: self.groups.remove_member(gid, self.pid, created['revision']),
                       lambda: self.groups.create(' 다른 이름 ')):
            with self.assertRaises(ValueError):
                action()
            self.assertEqual(self.path.read_bytes(), before)
        self.groups.delete(gid, renamed['revision'])
        self.assertEqual(self.groups.list(), [])
        with self.assertRaises(ValueError):
            self.groups.get(gid)

    def test_reject_ambiguous_or_invalid_input_as_one_operation(self):
        cid = self.chat('one')
        group = self.groups.create('g')
        before = self.path.read_bytes()
        selected = dict(project_id=self.pid, mode='selected', source_conversation_ids=[cid])
        for members in ([self.whole, selected], [self.whole, dict(project_id='unknown', mode='all')],
                        [dict(self.whole, source_conversation_ids=[cid])],
                        [dict(selected, source_conversation_ids=[cid, 'b' * 64])],
                        [dict(selected, source_conversation_ids=[])], [dict(selected, mode='ALL')],
                        [dict(selected, extra='invalid')], [None]):
            with self.subTest(members=members), self.assertRaises(ValueError):
                self.groups.update(group['group_id'], group['revision'], name='new', members=members)
            self.assertEqual(self.path.read_bytes(), before)
        for value in ('', '  ', '../outside', 'bad\nname'):
            with self.assertRaises(ValueError):
                self.groups.create(value)
        self.assertEqual(self.path.read_bytes(), before)

    def test_incremental_selection_and_explicit_replacement_never_copy_text(self):
        a, b = self.chat('A'), self.chat('B')
        group = self.groups.create('g')
        gid = group['group_id']
        first = self.groups.add_member(gid, self.pid, 'selected', group['revision'], [a])
        retry = self.groups.add_member(gid, self.pid, 'selected', first['revision'], [a])
        self.assertEqual(retry, first)
        both = self.groups.add_member(gid, self.pid, 'selected', first['revision'], [b])
        self.assertCountEqual(both['members'][0]['source_conversation_ids'], [a, b])
        self.assertNotIn('private body', self.path.read_text(encoding='utf-8'))
        self.assertNotIn(str(self.repo), self.path.read_text(encoding='utf-8'))
        with self.assertRaises(ValueError):
            self.groups.add_member(gid, self.pid, 'all', both['revision'])
        remaining = self.groups.remove_member(gid, self.pid, both['revision'], [a])
        self.assertEqual(remaining['members'][0]['source_conversation_ids'], [b])
        all_chats = self.groups.update(gid, remaining['revision'], members=[self.whole])
        self.assertEqual(all_chats['members'][0]['mode'], 'all')
        with self.assertRaises(ValueError):
            self.groups.remove_member(gid, self.pid, all_chats['revision'], [b])

    def test_defaults_never_union_groups_and_are_cleared_when_membership_ends(self):
        from obsidian_agent.search_scope import list_group_conversations
        cid = self.chat('A')
        one = self.groups.create('A', [self.whole])
        two = self.groups.create('B', [dict(project_id=self.pid, mode='selected', source_conversation_ids=[cid])])
        other = self.groups.create('empty')
        with self.assertRaises(ValueError):
            self.groups.set_default(self.pid, other['group_id'])
        for g in (one, two):
            self.groups.set_default(self.pid, g['group_id'])
            self.assertEqual(list_group_conversations(self.vault, project_id=self.pid)['group_id'], g['group_id'])
            self.assertEqual([r['group_id'] for r in self.groups.list(self.pid) if r['is_default']], [g['group_id']])
        emptied = self.groups.remove_member(two['group_id'], self.pid, two['revision'], [cid])
        self.assertEqual(emptied['members'], [])
        with self.assertRaises(ValueError):
            list_group_conversations(self.vault, project_id=self.pid)
        self.groups.set_default(self.pid, one['group_id'])
        self.groups.set_default(self.pid, None)
        self.assertFalse(any(r['is_default'] for r in self.groups.list(self.pid)))
        self.groups.set_default(self.pid, one['group_id'])
        self.groups.delete(one['group_id'], one['revision'])
        self.assertNotIn(self.pid, read_json(self.path)['defaults'])

    def test_stopped_member_can_be_removed_without_enabling_recording(self):
        group = self.groups.create('g', [self.whole])
        self.registry.set_enabled(self.pid, False, self.reg['revision'])
        with self.assertRaises(ValueError):
            self.groups.create('new', [self.whole])
        with self.assertRaises(ValueError):
            self.groups.set_default(self.pid, group['group_id'])
        self.groups.remove_member(group['group_id'], self.pid, group['revision'])
        self.assertFalse(self.registry.get(self.pid)['enabled'])

    def test_change_to_default_during_read_discards_the_result(self):
        from obsidian_agent import search_scope
        self.chat('A')
        group = self.groups.create('g', [self.whole])
        self.groups.set_default(self.pid, group['group_id'])
        original = search_scope.source_snapshot

        def switch_default(*args):
            snapshot = original(*args)
            self.groups.set_default(self.pid, None)
            return snapshot

        with patch.object(search_scope, 'source_snapshot', side_effect=switch_default):
            with self.assertRaises(ValueError):
                search_scope.list_group_conversations(self.vault, project_id=self.pid)

    def test_group_selection_does_not_hold_recording_lock_during_raw_verification(self):
        from contextlib import contextmanager
        from obsidian_agent import project_groups
        cid = self.chat('one')
        locked = False

        @contextmanager
        def lock(vault):
            nonlocal locked
            locked = True
            try:
                yield
            finally:
                locked = False

        original = project_groups.source_snapshot

        def check_lock(*args):
            self.assertFalse(locked)
            return original(*args)

        member = dict(project_id=self.pid, mode='selected', source_conversation_ids=[cid])
        with patch.object(project_groups, 'recording_lock', lock), \
                patch.object(project_groups, 'source_snapshot', side_effect=check_lock):
            group = self.groups.create('g', [member])
            self.groups.update(group['group_id'], group['revision'], members=[member])
            self.groups.add_member(group['group_id'], self.pid, 'selected', group['revision'], [cid])

    def test_corrupt_config_fails_closed_on_read_and_write(self):
        group = self.groups.create('g', [self.whole])
        data = read_json(self.path)
        data['groups'][0]['members'][0]['mode'] = 'unknown'
        damaged = encoded(data)
        self.path.write_bytes(damaged)
        with self.assertRaises(ValueError):
            self.groups.get(group['group_id'])
        with self.assertRaises(ValueError):
            self.groups.create('another')
        self.assertEqual(self.path.read_bytes(), damaged)

    def test_settings_reject_extra_payload_invalid_ids_and_malformed_references(self):
        from obsidian_agent.project_groups import _revision, _validate
        cid = self.chat('one')
        self.groups.create('g', [dict(project_id=self.pid, mode='selected', source_conversation_ids=[cid])])
        for field, value in [('root', 'text'), ('group_id', '../path'), ('version', -1),
                             ('name', ' name '), ('project_id', 'not-an-id'),
                             ('anchor_record_id', 'short'), ('session_hash', 'f' * 63),
                             ('extra', 'private text')]:
            data = read_json(self.path)
            group = data['groups'][0]
            member = group['members'][0]
            target = {'root': data, 'project_id': member, 'version': group, 'group_id': group,
                      'name': group}.get(field, member['chat_refs'][0])
            target[field] = value
            group['revision'] = _revision(group)
            with self.subTest(field=field), self.assertRaises(ValueError):
                _validate(data)

    def test_batch_commit_checks_registry_and_membership_before_writing(self):
        from obsidian_agent.project_groups import commit_settings
        group = self.groups.create('g', [self.whole])
        original = read_json(self.path)
        empty = dict(schema=1, groups=[], defaults={})
        registrations = self.registry.list()
        self.groups.set_default(self.pid, group['group_id'])
        with self.assertRaises(ValueError):
            commit_settings(self.groups, original, empty, registrations)
        current = read_json(self.path)
        self.registry.set_enabled(self.pid, False, self.reg['revision'])
        with self.assertRaises(ValueError):
            commit_settings(self.groups, current, empty, registrations)
        self.assertEqual(read_json(self.path), current)
