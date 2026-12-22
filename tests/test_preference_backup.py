"""Portable recording preferences and device-specific Drive pauses."""
from copy import deepcopy
from pathlib import Path

from obsidian_agent.drive_sync import sync_once
from obsidian_agent.portable_backup import rehearse
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import digest, encoded
from obsidian_agent.restore_archive import extract_project
from obsidian_agent.restore_vault import restore_registrations
from obsidian_agent.sync_settings import merge_settings, portable_settings, validate_settings
from tests.record_helpers import RecordCase
from tests.test_drive_sync import Cloud


class PreferenceBackupTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']

    def registration(self, **values):
        row = dict(self.reg, **values)
        row.pop('revision')
        row['revision'] = digest(encoded(row))
        return row

    def test_zip_restore_preserves_explicit_preferences_without_device_pause(self):
        self.registry._save([self.registration(auto_save=False, auto_context=True, drive_paused=True)])
        report = rehearse(self.vault, self.pid, self.root / 'export')
        target = self.root / 'new-vault'
        project = extract_project(Path(report['archive']), target)
        self.assertEqual(project['registration'], self.registration(auto_save=False, auto_context=True))
        restore_registrations(target, target, {self.pid: project}, {}, 'folder')
        updated = ProjectRegistry(target).get(self.pid)
        self.assertIs(updated['auto_save'], False)
        self.assertIs(updated['auto_context'], True)
        self.assertNotIn('drive_paused', updated)
        self.assertEqual(updated.pop('revision'), digest(encoded(updated)))

    def test_sync_preserves_legacy_shape_and_merges_independent_toggles(self):
        legacy = portable_settings(self.vault, [self.pid])
        for key in ('auto_save', 'auto_context', 'drive_paused'):
            self.assertNotIn(key, legacy['projects'][self.pid])
        self.registry._save([self.registration(auto_save=False, drive_paused=True)])
        left = portable_settings(self.vault, [self.pid])
        self.assertNotIn('drive_paused', left['projects'][self.pid])
        right = deepcopy(legacy)
        right['projects'][self.pid]['auto_context'] = False
        disabled = merge_settings(legacy, left, right)
        self.assertEqual(disabled['projects'][self.pid],
                         dict(legacy['projects'][self.pid], auto_save=False, auto_context=False))
        for local, remote in ((legacy, disabled), (disabled, legacy), (legacy, legacy)):
            self.assertEqual(merge_settings(disabled, local, remote), disabled)
        resumed = deepcopy(disabled)
        resumed['projects'][self.pid]['auto_save'] = True
        self.assertEqual(merge_settings(disabled, legacy, resumed), resumed)
        with self.assertRaisesRegex(ValueError, 'Concurrent'):
            merge_settings(legacy, disabled, resumed)
        self.assertNotIn('auto_save', legacy['projects'][self.pid])

    def test_existing_second_pc_receives_opt_out_then_explicit_reactivation(self):
        target = self.root / 'second-pc'
        target.mkdir()
        registry = ProjectRegistry(target)
        cloud = Cloud()
        for preferences in ({}, dict(auto_save=False, auto_context=False),
                            dict(auto_save=True, auto_context=False)):
            self.registry._save([self.registration(**preferences)])
            sync_once(self.vault, cloud, project_ids=[self.pid])
            result = sync_once(target, cloud, project_ids=[self.pid])
            self.assertFalse(result['settings_uploaded'])
            row = registry.get(self.pid)
            for key in ('auto_save', 'auto_context'):
                self.assertIs(row.get(key, True), preferences.get(key, True))

    def test_invalid_boolean_values_and_remote_device_settings_are_rejected(self):
        settings = portable_settings(self.vault, [self.pid])
        target = self.root / 'new-vault'
        target.mkdir()
        for key, value in (('auto_save', 0), ('auto_context', 'false'), ('auto_save', None)):
            with self.subTest(key=key, value=value):
                project = dict(registration=self.registration(**{key: value}), daily=None, drive=None)
                with self.assertRaises(ValueError):
                    restore_registrations(target, target, {self.pid: project}, {}, 'folder')
                self.assertFalse(ProjectRegistry(target).path.exists())
                invalid = deepcopy(settings)
                invalid['projects'][self.pid][key] = value
                with self.assertRaises(ValueError):
                    validate_settings(invalid)
        settings['projects'][self.pid]['drive_paused'] = True
        with self.assertRaises(ValueError):
            validate_settings(settings)
