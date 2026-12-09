import json
from unittest.mock import patch
from tests.record_helpers import RecordCase
from obsidian_agent.record_io import guarded_atomic
from obsidian_agent.record_views import project_records
from obsidian_agent.record_context import build_context


class ReviewRegressions(RecordCase):
    def test_read_does_not_rescan_receipts(self):
        row = self.store.append(b'{}', self.source())
        with patch.object(type(self.store), 'list', side_effect=AssertionError('full scan')):
            self.assertEqual(self.store.read(row['record_id'])[1], b'{}')

    def test_projection_and_context_have_bounded_full_scans(self):
        for i in range(6):
            self.store.append(json.dumps(i).encode(), self.source(str(i)))
        original = type(self.store).list
        calls = []
        def counted(store, *args, **kwargs):
            calls.append(True)
            return original(store, *args, **kwargs)
        with patch.object(type(self.store), 'list', counted):
            project_records(self.vault, self.reg['project_id'])
            build_context(self.vault, self.reg['project_id'])
        self.assertEqual(len(calls), 2)

    def test_concurrent_save_preserved(self):
        path = self.store.area / 'manual.md'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'old')
        path.write_bytes(b'new manual annotation')
        backups = self.store._path('manual-backups')
        with self.assertRaises(ValueError):
            guarded_atomic(path, b'generated', b'old', backups)
        self.assertEqual(path.read_bytes(), b'new manual annotation')
        self.assertIn(b'new manual annotation', [p.read_bytes() for p in backups.glob('*.md')])

    def test_replace_only_matching_legacy_hook(self):
        from obsidian_agent.record_setup import install_project_hooks
        import subprocess
        entry = self.repo / 'pilot_hook.py'
        config = self.repo / 'pilot.json'
        config.write_text(json.dumps(dict(project_name='demo', project_root=str(self.repo), vault_root=str(self.vault))))
        command = subprocess.list2cmdline(['python', '-B', str(entry), '--config', str(config), '--client', 'codex'])
        path = self.repo / '.codex/hooks.json'
        path.parent.mkdir()
        path.write_text(json.dumps({'hooks': {'Stop': [{'hooks': [{'command': command}, {'command': 'unrelated'}]}]}}))
        install_project_hooks(self.reg, 'python', entry)
        commands = [item['command'] for g in json.loads(path.read_text())['hooks']['Stop'] for item in g['hooks']]
        self.assertEqual(len(commands), 2)
        self.assertIn('unrelated', commands)
        self.assertNotIn(command, commands)
