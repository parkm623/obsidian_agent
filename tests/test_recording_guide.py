from tests.record_helpers import RecordCase
from tests.helpers import load_server
from obsidian_agent.mcp_chat import McpChat


class RecordingGuideTests(RecordCase):
    def test_read_only_guide_respects_configuration_stop_and_capture_mode(self):
        server = load_server(self.vault)
        self.assertTrue(callable(getattr(server, 'get_project_recording_guide', None)))
        pid = self.reg['project_id']
        before = {str(p): p.read_bytes() for p in self.vault.rglob('*') if p.is_file()}
        guide = server.get_project_recording_guide(pid)
        self.assertFalse(guide['recording_ready'])
        self.assertEqual(guide['state'], 'not_configured')
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.vault.rglob('*') if p.is_file()})
        McpChat(self.vault, pid).configure()
        active = server.get_project_recording_guide(pid)
        self.assertTrue(active['recording_ready'])
        self.assertEqual(active['project_id'], pid)
        self.assertIn('sync_project_chat', active['instructions'])
        hooks = server.get_project_recording_guide(pid, capture_mode='code-hooks')
        self.assertEqual(hooks['capture_mode'], 'code-hooks')
        self.assertFalse(hooks['relay_required'])
        self.registry.set_enabled(pid, False, self.reg['revision'])
        stopped = server.get_project_recording_guide(pid)
        self.assertEqual(stopped['state'], 'stopped')
        self.assertFalse(stopped['recording_ready'])
        self.assertFalse(self.registry.get(pid)['enabled'])
        self.assertEqual(self.store.list(), [])
        with self.assertRaises(ValueError): server.get_project_recording_guide('unknown')
        with self.assertRaises(ValueError): server.get_project_recording_guide(pid, capture_mode='guess')

    def test_setup_returns_short_scoped_bootstrap_and_resolvable_full_guide(self):
        chat = McpChat(self.vault, self.reg['project_id'])
        result = chat.configure()
        self.assertIn('get_project_recording_guide', result['instructions'])
        self.assertLess(len(result['instructions']), 500)
        self.assertIn(self.reg['project_id'], result['instructions'])
        self.assertTrue(result['guide']['recording_ready'])
        self.assertIn('save_project_reply', result['guide']['instructions'])
        self.assertFalse(result['project_instructions_applied'])
        self.assertEqual(result, chat.configure())
