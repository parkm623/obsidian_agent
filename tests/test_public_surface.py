import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from tests.helpers import load_server


class SurfaceTests(unittest.TestCase):
    def test_only_supported_surface(self):
        with tempfile.TemporaryDirectory() as directory:
            env = os.environ.copy()
            try:
                server = load_server(Path(directory))
                names = set(server.mcp._tool_manager._tools)
                self.assertTrue({'register_recording_project', 'get_recording_status', 'read_record', 'get_note_graph', 'begin_work'} <= names)
                self.assertFalse({'upsert_entity', 'get_knowledge_graph', 'capture_inbox', 'merge_notes', 'export_context_bundle'} & names)
                self.assertTrue({'configure_project_chat','sync_project_chat','save_project_reply'} <= names)
                import inspect
                self.assertFalse(inspect.signature(server.register_recording_project).parameters['install_hooks'].default)
            finally:
                os.environ.clear()
                os.environ.update(env)

    def test_index_has_no_entity_schema(self):
        import sqlite3
        from obsidian_agent.index import ensure_schema
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        try:
            ensure_schema(db)
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertFalse({'entities', 'relations', 'note_entities'} & names)
        finally:
            db.close()
