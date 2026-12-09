from tests.record_helpers import RecordCase
from obsidian_agent.record_api import RecordingService


class DriveEnrollmentTests(RecordCase):
    def configure(self, existing=()):
        from obsidian_agent.drive_backup import configure_default
        return configure_default(self.vault, 'folder-test', 'job-test', existing)

    def register_new(self, name='new-project'):
        root = self.root / name
        root.mkdir(exist_ok=True)
        return RecordingService(self.vault).register(str(root), name, ['codex'])

    def test_registration_enrolls_once_without_claiming_uploaded_or_restored(self):
        self.configure()
        reg = self.register_new()
        repeated = RecordingService(self.vault).register(reg['project_root'], reg['project_name'], ['codex'])
        self.assertEqual(reg, repeated)
        status = RecordingService(self.vault).status(reg['project_id'])
        self.assertTrue(status['drive_backup']['eligible_for_scheduled_backup'])
        self.assertEqual(status['drive_backup']['folder_id'], 'folder-test')
        self.assertEqual(status['drive_backup']['automation_id'], 'job-test')
        self.assertFalse(status['separate_backup_verified'])
        self.assertFalse(status['restore_test_verified'])

    def test_old_unselected_projects_and_reads_do_not_opt_in(self):
        self.configure()
        before = self.registry.path.read_bytes()
        from obsidian_agent.drive_backup import list_targets
        self.assertEqual(list_targets(self.vault, 'job-test'), [])
        self.assertFalse(RecordingService(self.vault).status(self.reg['project_id'])['drive_backup']['enrolled'])
        self.assertEqual(before, self.registry.path.read_bytes())
        self.configure([self.reg['project_id']])
        self.assertEqual([r['project_id'] for r in list_targets(self.vault, 'job-test')], [self.reg['project_id']])

    def test_stop_and_resume_control_upload_eligibility_without_new_jobs(self):
        self.configure()
        reg = self.register_new()
        from obsidian_agent.drive_backup import list_targets
        self.assertEqual(len(list_targets(self.vault, 'job-test')), 1)
        self.assertEqual(list_targets(self.vault, 'other-job'), [])
        stopped = self.registry.set_enabled(reg['project_id'], False, reg['revision'])
        self.assertEqual(list_targets(self.vault, 'job-test'), [])
        resumed = self.registry.set_enabled(reg['project_id'], True, stopped['revision'])
        self.assertEqual(list_targets(self.vault, 'job-test')[0]['project_id'], resumed['project_id'])

    def test_unconfigured_and_invalid_configuration_never_enroll_silently(self):
        reg = self.register_new()
        self.assertFalse(RecordingService(self.vault).status(reg['project_id'])['drive_backup']['enrolled'])
        self.configure()
        policy = self.vault / '.obsidian_agent/drive-backup.json'
        policy.write_text('{"schema":1,"enabled":"true"}', encoding='utf-8')
        before = self.registry.path.read_bytes()
        with self.assertRaises(ValueError):
            self.register_new('bad-config')
        self.assertEqual(before, self.registry.path.read_bytes())

    def test_invalid_existing_selection_is_atomic_and_names_are_separate(self):
        from obsidian_agent.drive_backup import list_targets
        with self.assertRaises(ValueError):
            self.configure(['unknown-project'])
        self.assertFalse((self.vault / '.obsidian_agent/drive-backup.json').exists())
        self.configure()
        first, second = self.register_new('first'), self.register_new('second')
        targets = list_targets(self.vault, 'job-test')
        self.assertEqual({r['project_id'] for r in targets}, {first['project_id'], second['project_id']})
        self.assertEqual(len({r['archive_prefix'] for r in targets}), 2)

    def test_enrollment_does_not_activate_in_a_vault_without_policy(self):
        self.configure()
        reg = self.register_new()
        (self.vault / '.obsidian_agent/drive-backup.json').unlink()
        from obsidian_agent.drive_backup import list_targets
        self.assertEqual(list_targets(self.vault, 'job-test'), [])
        status = RecordingService(self.vault).status(reg['project_id'])['drive_backup']
        self.assertTrue(status['enrolled'])
        self.assertFalse(status['eligible_for_scheduled_backup'])
