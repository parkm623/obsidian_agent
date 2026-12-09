import tempfile
import unittest
from pathlib import Path
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_store import RecordStore


class RecordCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.vault, self.repo = self.root / 'vault', self.root / 'repo'
        self.vault.mkdir()
        self.repo.mkdir()
        self.registry = ProjectRegistry(self.vault)
        self.reg = self.registry.register(str(self.repo), 'demo', ['codex', 'claude'])
        self.store = RecordStore(self.vault, self.reg['project_id'])

    def tearDown(self):
        self.temp.cleanup()

    def source(self, event_id='t1'):
        return dict(kind='hook', client='codex', session_id='s1', event_name='UserPromptSubmit',
                    event_id=event_id, turn_id=event_id, messages=[dict(message_id='m1', role='user',
                    text='hello', pointer='/prompt', source_time=None, parent_id=None)],
                    coverage=['event_text_only'], legacy_ref=None)
