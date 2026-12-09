import json
import tempfile
import tomllib
import unittest
from pathlib import Path


class ClientSetupTests(unittest.TestCase):
    def test_windows_paths_roundtrip_without_shell_quoting(self):
        from obsidian_agent.client_setup import generate_client_configs

        python = r'C:\Program Files\Python\python.exe'
        server = r'C:\My Work\한글\server.py'
        config = r'C:\My Work\shared config.json'
        snippets = generate_client_configs(python, server, config)
        self.assertEqual(set(snippets), {"codex", "claude_desktop", "claude_code", "gemini_cli", "generic"})
        codex = tomllib.loads(snippets["codex"])["mcp_servers"]["obsidian_agent"]
        self.assertEqual(codex["command"], python)
        self.assertEqual(codex["args"], [server])
        self.assertEqual(codex["env"], {"OBSIDIAN_AGENT_CONFIG": config})
        for client in ("claude_desktop", "claude_code", "gemini_cli", "generic"):
            with self.subTest(client=client):
                entry = json.loads(snippets[client])["mcpServers"]["obsidian_agent"]
                self.assertEqual(entry["command"], python)
                self.assertEqual(entry["args"], [server])
                self.assertEqual(entry["env"], {"OBSIDIAN_AGENT_CONFIG": config})

    def test_quotes_unicode_and_backslashes_roundtrip(self):
        from obsidian_agent.client_setup import generate_client_configs

        paths = ['/opt/Python space/python', '/srv/a"b/서버.py', '/srv/a\\b/설정.json']
        snippets = generate_client_configs(*paths)
        parsed = tomllib.loads(snippets["codex"])["mcp_servers"]["obsidian_agent"]
        self.assertEqual([parsed["command"], parsed["args"][0], parsed["env"]["OBSIDIAN_AGENT_CONFIG"]], paths)
        parsed = json.loads(snippets["generic"])["mcpServers"]["obsidian_agent"]
        self.assertEqual([parsed["command"], parsed["args"][0], parsed["env"]["OBSIDIAN_AGENT_CONFIG"]], paths)

    def test_requires_absolute_paths_and_rejects_controls(self):
        from obsidian_agent.client_setup import generate_client_configs

        for bad in ('relative.json', '', 'C:relative.json', ' /tmp/config.json', '/tmp/bad\x00.json', '/tmp/bad\n.json'):
            for position in range(3):
                paths = ['/opt/python', '/srv/server.py', '/srv/config.json']
                paths[position] = bad
                with self.subTest(bad=repr(bad), position=position), self.assertRaises(ValueError):
                    generate_client_configs(*paths)

    def test_generation_does_not_read_or_modify_config(self):
        from obsidian_agent.client_setup import generate_client_configs

        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'private config.json'
            original = '{"unrelated": "preserve", "secret": "not-in-snippets"}'
            config.write_text(original, encoding='utf-8')
            snippets = generate_client_configs('/opt/python', '/srv/server.py', config)
            self.assertEqual(config.read_text(encoding='utf-8'), original)
            self.assertEqual(list(Path(directory).iterdir()), [config])
            self.assertTrue(all('not-in-snippets' not in value for value in snippets.values()))
