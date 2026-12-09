import sqlite3
from tests.record_helpers import RecordCase
from obsidian_agent.record_migration import preview_migration, apply_migration


class MigrationTests(RecordCase):
    def test_preserve_and_idempotent(self):
        from obsidian_agent.hook_pilot import PilotAdapter
        from obsidian_agent.shared_work import WorkStore
        from obsidian_agent.workflows import create_project_workspace
        import json
        create_project_workspace(self.vault, 'demo')
        WorkStore(self.vault).initialize('demo', 'test', 'ready', ['test'])
        settings = dict(schema=1, enabled=True, project_root=str(self.repo), vault_root=str(self.vault),
                        project_name='demo', clients={'codex': True})
        raw = json.dumps(dict(cwd=str(self.repo), session_id='old', hook_event_name='UserPromptSubmit', prompt='old text', turn_id='t1')).encode()
        registry_path = self.vault / '.obsidian_agent/projects.json'
        saved = registry_path.read_bytes()
        registry_path.unlink()
        try:
            PilotAdapter(settings).handle(raw, 'codex')
        finally:
            registry_path.write_bytes(saved)
        plan = preview_migration(self.vault, 'demo', str(self.repo))
        self.registry.set_enabled(self.reg['project_id'], False, self.reg['revision'])
        a = apply_migration(self.vault, plan)
        b = apply_migration(self.vault, plan)
        self.assertEqual(a['record_ids'], b['record_ids'])
        self.assertEqual(self.store.read(a['record_ids'][0])[1], raw)
        self.assertTrue((self.vault / a['snapshot_path']).exists())
        self.assertTrue((self.store.area / '.obsidian_agent/hook-pilot/events.sqlite3').exists())
        self.assertFalse(self.registry.get(self.reg['project_id'])['enabled'])
        plan['source_fingerprint'] = 'changed'
        with self.assertRaises(ValueError):
            apply_migration(self.vault, plan)
