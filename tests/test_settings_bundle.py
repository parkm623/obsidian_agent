"""Settings travel together. Issued numbers stay reserved across a restore."""
from pathlib import Path
from unittest.mock import patch

from obsidian_agent import group_backup as backup
from obsidian_agent.display_numbers import assign_numbers, numbered_sources, read_numbers
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_io import digest, encoded, read_json
from obsidian_agent.search_scope import list_group_conversations
from tests.record_helpers import RecordCase


def files(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob('*') if p.is_file()}


class SettingsBundleTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.path = self.vault / '.obsidian_agent/display-numbers.json'
        self.groups = ProjectGroups(self.vault)
        self.output = self.root / 'backup.json'
        for i in ('one', 'two'):
            src = dict(self.source(i), session_id='private-key-' + i, conversation_title='private-title-' + i)
            src['messages'][0]['text'] = 'private-text-' + i
            self.store.append(encoded(src), src)
        self.original = numbered_sources(self.vault, self.pid)
        self.cid = self.original[1]['source_conversation_id']
        self.group = self.groups.create('개발', [dict(project_id=self.pid, mode='selected',
                                                    source_conversation_ids=[self.cid])])
        self.gid = self.group['group_id']
        self.groups.set_default(self.pid, self.gid)

    def export(self):
        return backup.export_group_settings(self.vault, self.output)

    def preview(self):
        return backup.preview_group_restore(self.vault, self.output)

    def restore(self, preview=None):
        token = (preview or self.preview())['preview_token']
        return backup.restore_group_settings(self.vault, self.output, token)

    def extra_chat(self, char='a'):
        src = dict(source_conversation_id=char * 64, service='Claude', last_received_at='2026-12-01')
        assign_numbers(self.vault, self.registry.list(), {self.pid: [src]})

    def test_round_trip_preserves_numbers_selection_default_and_project_bytes(self):
        before = files(self.vault)
        info = self.export()
        self.assertEqual(before, files(self.vault))
        payload = read_json(self.output)
        self.assertEqual(payload['version'], 2)
        self.assertEqual(payload['display_numbers'], read_json(self.path))
        self.assertEqual((info['project_number_count'], info['chat_number_count']), (1, 2))
        self.assertTrue(info['numbers_included'])
        self.assertNotIn('private-', self.output.read_text(encoding='utf-8'))
        self.assertNotIn(str(self.repo), str(payload))
        self.path.unlink()
        self.groups.path.unlink()
        snapshot = files(self.vault)
        preview = self.preview()
        self.assertTrue(preview['can_restore'])
        self.assertEqual(preview['number_changes']['added_chat_count'], 2)
        self.assertEqual(files(self.vault), snapshot)
        result = self.restore(preview)
        self.assertTrue(result['numbers_restored'])
        self.assertEqual(read_json(self.path), payload['display_numbers'])
        self.assertEqual(numbered_sources(self.vault, self.pid), self.original)
        listing = list_group_conversations(self.vault, project_id=self.pid)
        self.assertEqual(listing['group_id'], self.gid)
        selected, = listing['conversations']
        self.assertEqual((selected['project_number'], selected['chat_number']), (1, 2))
        self.assertEqual({p: data for p, data in files(self.vault).items() if p in snapshot}, snapshot)

    def test_older_snapshot_preserves_numbers_issued_later_and_undo(self):
        self.export()
        more = self.registry.register(None, 'other', ['claude'])
        self.extra_chat()
        self.groups.set_default(self.pid, None)
        before = self.path.read_bytes()
        report = self.preview()
        self.assertTrue(report['can_restore'])
        self.assertEqual(report['number_changes']['retained_chat_count'], 1)
        self.assertEqual(report['number_changes']['retained_project_count'], 1)
        self.assertEqual(report['number_changes']['added_chat_count'], 0)
        result = self.restore(report)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(read_numbers(self.vault)[0][more['project_id']], 2)
        self.assertEqual(read_numbers(self.vault)[1][self.pid]['a' * 64], 3)
        undo = Path(result['rollback_path'])
        self.assertEqual(read_json(undo)['display_numbers'], read_json(self.path))
        token = backup.preview_group_restore(self.vault, undo)['preview_token']
        backup.restore_group_settings(self.vault, undo, token)
        self.assertEqual(self.groups._load()['defaults'], {})
        self.assertEqual(self.path.read_bytes(), before)
        self.extra_chat('b')
        self.assertEqual(read_numbers(self.vault)[1][self.pid]['b' * 64], 4)

    def test_reserved_numbers_survive_without_registering_missing_projects(self):
        old = self.registry.register(None, 'old', ['claude'])
        self.extra_chat()
        self.registry._save([self.reg])
        saved = read_numbers(self.vault)
        self.export()
        self.path.unlink()
        self.restore()
        self.assertEqual(self.registry.list(), [self.reg])
        self.assertEqual(read_numbers(self.vault), saved)
        self.assertEqual(read_numbers(self.vault)[0][old['project_id']], 2)

    def test_v1_never_changes_or_even_requires_a_valid_number_file(self):
        report = backup.export_group_settings(self.vault, self.output, include_numbers=False)
        self.assertFalse(report['numbers_included'])
        self.assertEqual(read_json(self.output)['version'], 1)
        self.groups.set_default(self.pid, None)
        self.path.write_bytes(b'invalid local file')
        self.assertFalse(self.preview()['numbers_included'])
        self.assertFalse(self.restore()['numbers_restored'])
        self.assertEqual(self.path.read_bytes(), b'invalid local file')
        self.assertEqual(self.groups.resolve(project_id=self.pid)['group_id'], self.gid)

    def test_numbers_only_never_deletes_or_revisions_groups(self):
        self.groups.path.unlink()
        self.export()
        self.assertIsNone(read_json(self.output)['settings'])
        self.groups.create('다른 그룹')
        current = self.groups.path.read_bytes()
        self.path.unlink()
        preview = self.preview()
        self.assertEqual(preview['changes']['removed'], [])
        self.assertFalse(preview['groups_included'])
        self.restore(preview)
        self.assertEqual(self.groups.path.read_bytes(), current)
        self.assertTrue(self.path.exists())

    def test_number_edit_invalidates_preview_even_when_id_list_is_unchanged(self):
        self.export()
        preview = self.preview()
        self.path.write_bytes(self.path.read_bytes() + b'\n')
        before = files(self.vault)
        with self.assertRaises(ValueError):
            self.restore(preview)
        self.assertEqual(files(self.vault), before)

    def test_number_assignment_during_source_check_cannot_be_lost(self):
        self.export()
        preview = self.preview()
        original = backup._check_sources
        def concurrent_edit(*args):
            self.extra_chat()
            return original(*args)
        before = self.groups.path.read_bytes()
        with patch.object(backup, '_check_sources', side_effect=concurrent_edit), self.assertRaises(ValueError):
            self.restore(preview)
        self.assertEqual(before, self.groups.path.read_bytes())
        self.assertEqual(read_numbers(self.vault)[1][self.pid]['a' * 64], 3)

    def test_conflicting_project_or_chat_numbers_block_both_files(self):
        other = self.registry.register(None, 'other', ['claude'])
        self.extra_chat()
        self.export()
        self.groups.set_default(self.pid, None)
        for label in ('project', 'chat', 'reused'):
            current = read_json(self.output)['display_numbers']
            if label == 'project':
                current['projects'] = {other['project_id']: 1, self.pid: 2}
            else:
                chats = current['chats'][self.pid]
                if label == 'chat':
                    chats['a'*64], chats[self.cid] = chats[self.cid], chats['a'*64]
                else:
                    chats['b'*64] = chats.pop('a'*64)
            current['sha256'] = digest(encoded([current['projects'], current['chats']]))
            self.path.write_bytes(encoded(current))
            before = files(self.vault)
            report = self.preview()
            self.assertFalse(report['can_restore'])
            self.assertIn('number_conflict', [item['status'] for item in report['blockers']])
            with self.assertRaises(ValueError):
                self.restore(report)
            self.assertEqual(files(self.vault), before)

    def test_damaged_number_file_is_quarantined_exactly_and_replacement_is_valid(self):
        self.export()
        expected = self.path.read_bytes()
        bad = b'\xffbroken\r\n'
        self.path.write_bytes(bad)
        preview = self.preview()
        self.assertTrue(preview['can_restore'])
        self.assertIn('current_numbers_invalid', [item['status'] for item in preview['warnings']])
        self.assertNotIn('broken', str(preview))
        result = self.restore(preview)
        self.assertEqual(Path(result['damaged_numbers_path']).read_bytes(), bad)
        self.assertEqual(self.path.read_bytes(), expected)

    def test_forged_number_registries_rejected_even_with_new_outer_hash(self):
        self.export()
        valid = self.output.read_bytes()
        before = files(self.vault)
        for issue in ('unexpected', 'checksum', 'duplicate', 'boolean', 'gapped', 'unknown-project'):
            self.output.write_bytes(valid)
            obj = read_json(self.output)
            numbers = obj['display_numbers']
            if issue == 'unexpected':
                numbers['body'] = 'secret'
            elif issue == 'checksum':
                numbers['sha256'] = '0' * 64
            elif issue == 'unknown-project':
                numbers['chats']['unknown'] = {}
            else:
                numbers['chats'][self.pid][self.cid] = {'duplicate': 1, 'boolean': True, 'gapped': 5}[issue]
            if issue != 'checksum':
                numbers['sha256'] = digest(encoded([numbers['projects'], numbers['chats']]))
            obj['sha256'] = digest(encoded({'settings': obj['settings'], 'display_numbers': numbers}))
            self.output.write_bytes(encoded(obj))
            with self.subTest(issue=issue), self.assertRaises(ValueError):
                self.preview()
        self.assertEqual(files(self.vault), before)

    def test_second_write_failure_reverts_first_write_even_if_previously_absent(self):
        original = self.path.read_bytes() + b'\r\n'
        self.extra_chat()
        self.export()
        self.groups.set_default(self.pid, None)
        old_groups = self.groups.path.read_bytes()
        for previous in (None, b'damaged bytes', original):
            if previous is None:
                self.path.unlink()
            else:
                self.path.write_bytes(previous)
            with patch.object(ProjectGroups, '_save', side_effect=OSError('disk full')), self.assertRaises(OSError):
                self.restore()
            self.assertEqual(self.groups.path.read_bytes(), old_groups)
            self.assertEqual(self.path.read_bytes() if self.path.exists() else None, previous)

    def test_numbers_corruption_blocks_new_combined_export(self):
        self.path.write_bytes(b'{"unexpected": true}')
        with self.assertRaises(ValueError):
            self.export()
        self.assertFalse(self.output.exists())

    def test_unresolved_group_source_prevents_even_a_valid_number_restore(self):
        self.export()
        target = self.root / 'empty'
        target.mkdir()
        preview = backup.preview_group_restore(target, self.output)
        self.assertFalse(preview['can_restore'])
        self.assertIn('project_missing', [item['status'] for item in preview['blockers']])
        with self.assertRaises(ValueError):
            backup.restore_group_settings(target, self.output, preview['preview_token'])
        self.assertEqual(list(target.iterdir()), [])

    def test_checksums_cover_both_registries_and_duplicate_keys_are_rejected(self):
        self.export()
        original = self.output.read_bytes()
        before = files(self.vault)
        self.extra_chat()
        changed = read_json(self.output)
        changed['display_numbers'] = read_json(self.path)
        for malformed in (encoded(changed), original.replace(b'"version": 2', b'"version": 2, "version": 2')):
            self.output.write_bytes(malformed)
            with self.assertRaises(ValueError):
                self.preview()
        self.assertEqual(before[self.groups.path.relative_to(self.vault)], self.groups.path.read_bytes())

    def test_failure_to_save_recovery_copy_does_not_apply_either_file(self):
        self.extra_chat()
        self.export()
        self.groups.set_default(self.pid, None)
        self.path.unlink()
        before = files(self.vault)
        with patch.object(backup, 'guarded_atomic', side_effect=OSError('full')), self.assertRaises(OSError):
            self.restore()
        self.assertEqual(files(self.vault), before)

    def test_number_edit_during_recovery_copy_is_not_overwritten(self):
        self.extra_chat()
        self.export()
        self.groups.set_default(self.pid, None)
        self.path.unlink()
        before = self.groups.path.read_bytes()
        original = backup._save_previous
        def save_and_edit(*args):
            result = original(*args)
            self.path.write_bytes(b'separate edit')
            return result
        with patch.object(backup, '_save_previous', side_effect=save_and_edit), self.assertRaises(ValueError):
            self.restore()
        self.assertEqual(self.path.read_bytes(), b'separate edit')
        self.assertEqual(self.groups.path.read_bytes(), before)
