import tempfile
import unittest
from pathlib import Path
from obsidian_agent.project_registry import ProjectRegistry


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.vault = self.root / 'vault'
        self.repo = self.root / 'repo'
        self.vault.mkdir()
        self.repo.mkdir()
        self.registry = ProjectRegistry(self.vault)

    def tearDown(self):
        self.temp.cleanup()

    def test_default_off_and_restart(self):
        self.assertIsNone(self.registry.resolve(str(self.repo), 'codex'))
        self.assertEqual(list(self.vault.iterdir()), [])
        first = self.registry.register(str(self.repo), 'demo', ['codex', 'claude'])
        self.assertEqual(first, self.registry.register(str(self.repo), 'demo', ['codex', 'claude']))
        self.assertEqual(ProjectRegistry(self.vault).resolve(str(self.repo), 'claude')['project_id'], first['project_id'])

    def test_scope_stop_resume_and_stale_revision(self):
        reg = self.registry.register(str(self.repo), 'demo', ['codex'])
        other = self.root / 'other'
        other.mkdir()
        self.assertIsNone(self.registry.resolve(str(other), 'codex'))
        self.assertIsNone(self.registry.resolve(str(self.repo), 'claude'))
        child = self.repo / 'child'
        child.mkdir()
        self.assertIsNotNone(self.registry.resolve(str(child), 'codex'))
        (child / '.git').mkdir()
        self.assertIsNone(self.registry.resolve(str(child), 'codex'))
        stopped = self.registry.set_enabled(reg['project_id'], False, reg['revision'])
        self.assertIsNone(self.registry.resolve(str(self.repo), 'codex'))
        with self.assertRaises(ValueError):
            self.registry.set_enabled(reg['project_id'], True, reg['revision'])
        resumed = self.registry.set_enabled(reg['project_id'], True, stopped['revision'])
        self.assertEqual(resumed['project_id'], reg['project_id'])
        self.assertEqual(len(resumed['intervals']), 2)

    def test_overlap_and_project_name_collision(self):
        self.registry.register(str(self.repo), 'demo', ['codex'])
        child = self.repo / 'child'
        child.mkdir()
        with self.assertRaises(ValueError):
            self.registry.register(str(child), 'nested', ['codex'])
        other = self.root / 'other'
        other.mkdir()
        with self.assertRaises(ValueError):
            self.registry.register(str(other), 'demo', ['codex'])

    def test_invalid_registration_does_not_write(self):
        for name, clients in [('../escape', ['codex']), ('demo', ['unknown']), ('demo', [])]:
            with self.assertRaises(ValueError):
                self.registry.register(str(self.repo), name, clients)
        self.assertEqual(list(self.vault.iterdir()), [])
