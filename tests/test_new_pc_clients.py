"""Only explicitly selected settings and bound workspaces may be edited."""
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib
from unittest.mock import patch

from obsidian_agent import record_setup
from tests.record_helpers import RecordCase

APP = Path(__file__).resolve().parents[1]


class NewPcClientTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.config = self.root / 'private settings.toml'
        self.config.write_text('vault_path = ' + json.dumps(str(self.vault)), encoding='utf-8')
        self.targets = {'codex': self.root / 'user/.codex/config.toml',
                        'claude': self.root / 'user/Claude/claude_desktop_config.json'}
        self.pid = self.reg['project_id']
        for target in self.targets.values():
            target.parent.mkdir(parents=True, exist_ok=True)

    def install(self, clients=('codex', 'claude'), hooks=True):
        from obsidian_agent.new_pc_clients import install_clients
        return install_clients(self.vault, self.config, {key: self.targets[key] for key in clients},
                               python=Path(sys.executable), app=APP, hooks=hooks)

    def test_setup_handler_accepts_external_config_without_breaking_legacy(self):
        create = getattr(record_setup, 'hook_handler', None)
        self.assertTrue(callable(create), 'The installer needs the same lifecycle handler as existing setups')
        old = create('claude', sys.executable, APP / 'pilot_hook.py', self.vault)
        new = create('claude', sys.executable, APP / 'pilot_hook.py', self.vault, self.config)
        self.assertEqual(new['args'], old['args'] + ['--agent-config', str(self.config)])
        response = subprocess.run([new['command'], *new['args']], input=b'{}', capture_output=True,
                                  cwd=self.repo, timeout=15)
        self.assertEqual(response.returncode, 0, response.stderr.decode(errors='replace'))

    def test_selected_server_settings_merged_once_and_originals_backed_up(self):
        original = {'codex': b'# keep this comment\r\n[mcp_servers.custom]\r\ncommand = "keep"\r\n',
                    'claude': b'{"mcpServers":{"custom":{"command":"keep"}},"other":[1]}'}
        for name, contents in original.items():
            self.targets[name].write_bytes(contents)
        result = self.install(hooks=False)
        self.assertEqual(result['errors'], {})
        self.assertCountEqual(result['installed'], self.targets)
        self.assertEqual(result['hooks'], {})
        after = {name: path.read_bytes() for name, path in self.targets.items()}
        self.assertTrue(after['codex'].startswith(original['codex']))
        codex = tomllib.loads(after['codex'].decode())['mcp_servers']
        claude = json.loads(after['claude'])
        self.assertEqual(claude['other'], [1])
        self.assertEqual(codex, claude['mcpServers'])
        self.assertEqual(codex['custom']['command'], 'keep')
        entry = codex['obsidian_agent']
        self.assertEqual(entry['command'], sys.executable)
        self.assertEqual(entry['args'], [str(APP / 'server.py')])
        self.assertEqual(entry['env']['OBSIDIAN_AGENT_CONFIG'], str(self.config))
        self.assertEqual(entry['env'].get('OBSIDIAN_VAULT_PATH'), str(self.vault))
        for name, contents in original.items():
            self.assertEqual(Path(result['backups'][name]).read_bytes(), contents)
        self.assertEqual(self.install(hooks=False)['backups'], {})
        self.assertEqual(after, {key: p.read_bytes() for key, p in self.targets.items()})
        self.assertFalse((self.repo / '.codex/hooks.json').exists())

    def test_bad_target_or_changed_binding_is_preserved_without_losing_other_client(self):
        old = b'[mcp_servers.obsidian_agent]\ncommand="another"\n'
        self.targets['codex'].write_bytes(old)
        result = self.install()
        self.assertEqual(result['installed'], ['claude'])
        self.assertEqual(result['errors'], {'codex': 'conflict'})
        self.assertEqual(self.targets['codex'].read_bytes(), old)
        self.assertEqual(result['hooks'], {self.pid: ['claude']})
        self.assertFalse((self.repo / '.codex/hooks.json').exists())
        for bad in [b'{', b'{"mcpServers":null}', b'{"a":1,"a":2}', b'{"a":NaN}']:
            self.targets['claude'].write_bytes(bad)
            self.assertEqual(self.install(['claude'])['errors'], {'claude': 'invalid'})
            self.assertEqual(self.targets['claude'].read_bytes(), bad)

    def test_client_selection_limits_hooks_existing_handlers_survive_repeated_installs(self):
        dot = self.repo / '.codex/hooks.json'
        dot.parent.mkdir()
        keep = {'type': 'command', 'command': 'keep'}
        old = json.dumps({'hooks': {'Stop': [{'hooks': [keep]}]}}).encode()
        dot.write_bytes(old)
        self.registry.register(None, 'chat-only', ['claude'])
        result = self.install(['codex'])
        self.assertEqual(result['hooks'], {self.pid: ['codex']})
        self.assertFalse((self.repo / '.claude/settings.local.json').exists())
        self.assertFalse(self.targets['claude'].exists())
        self.assertEqual(Path(result['backups']['hook:' + self.pid + ':codex']).read_bytes(), old)
        expected = dot.read_bytes()
        hooks = json.loads(expected)['hooks']
        self.assertEqual(hooks['Stop'][0]['hooks'][0], keep)
        self.assertEqual(len(hooks['Stop']), 2)
        self.assertIn('--agent-config', hooks['Stop'][1]['hooks'][0]['command'])
        self.assertEqual(self.install(['codex'])['backups'], {})
        self.assertEqual(dot.read_bytes(), expected)
        record_setup.install_project_hooks(self.reg, sys.executable, APP / 'pilot_hook.py')
        self.assertEqual(json.loads(dot.read_bytes()), json.loads(expected))

    def test_existing_foreign_hook_is_not_duplicated_or_replaced(self):
        dot = self.repo / '.claude/settings.local.json'
        dot.parent.mkdir()
        old = b'{"hooks":{"Stop":[{"hooks":[{"command":"python","args":["other/pilot_hook.py"]}]}]}}'
        dot.write_bytes(old)
        result = self.install()
        self.assertEqual(result['hooks'], {self.pid: ['codex']})
        self.assertEqual(result['errors'], {'hook:' + self.pid + ':claude': 'conflict'})
        self.assertEqual(dot.read_bytes(), old)

    def test_concurrent_user_edit_is_not_overwritten(self):
        from obsidian_agent.record_io import guarded_atomic
        path = self.targets['codex']
        path.write_bytes(b'# initial')
        def edit(*args, **kwargs):
            path.write_bytes(b'# saved elsewhere')
            return guarded_atomic(*args, **kwargs)
        with patch('obsidian_agent.new_pc_clients.guarded_atomic', side_effect=edit):
            result = self.install(['codex'])
        self.assertEqual(path.read_bytes(), b'# saved elsewhere')
        self.assertEqual(result['errors'], {'codex': 'conflict'})

    def test_existing_hook_on_another_drive_uses_an_ignored_local_backup(self):
        dot = self.repo / '.codex/hooks.json'
        dot.parent.mkdir()
        old = b'{"hooks":{"Stop":[]}}'
        dot.write_bytes(old)
        rename = os.replace

        def volumes(source, target):
            if Path(source) == dot and not Path(target).is_relative_to(self.repo):
                raise OSError(errno.EXDEV, 'different volumes')
            return rename(source, target)

        with patch('os.replace', side_effect=volumes):
            result = self.install(['codex'])
        self.assertEqual(result['errors'], {})
        self.assertEqual(result['hooks'], {self.pid: ['codex']})
        backup = Path(result['backups']['hook:' + self.pid + ':codex'])
        self.assertTrue(backup.is_relative_to(self.repo))
        self.assertEqual(backup.read_bytes(), old)
        self.assertEqual((backup.parent / '.gitignore').read_bytes().strip(), b'*')

    def test_never_target_the_restored_vault_with_client_settings(self):
        self.targets['codex'] = self.vault / 'projects/demo/config.toml'
        self.assertEqual(self.install(['codex'])['errors'], {'codex': 'invalid'})
        self.assertFalse(self.targets['codex'].exists())

    def test_windows_shell_sensitive_path_cannot_be_written_as_a_codex_command(self):
        if os.name != 'nt':
            self.skipTest('Windows command parsing only')
        alternate = self.root / 'vault&extra.toml'
        self.config.rename(alternate)
        self.config = alternate
        result = self.install()
        self.assertEqual(result['errors'], {'hook:' + self.pid + ':codex': 'invalid'})
        self.assertEqual(result['hooks'], {self.pid: ['claude']})
        self.assertFalse((self.repo / '.codex/hooks.json').exists())

    def test_hook_runs_against_restored_vault_with_explicit_settings(self):
        self.install(['claude'])
        settings = json.loads((self.repo / '.claude/settings.local.json').read_bytes())
        handler = settings['hooks']['UserPromptSubmit'][0]['hooks'][0]
        event = dict(cwd=str(self.repo), hook_event_name='UserPromptSubmit', session_id='one', prompt='테스트')
        env = dict(os.environ, OBSIDIAN_AGENT_CONFIG=str(self.root / 'does-not-exist.toml'))
        run = subprocess.run([handler['command'], *handler['args']], env=env, cwd=self.repo,
                             input=json.dumps(event).encode(), capture_output=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr.decode(errors='replace'))
        self.assertNotIn('systemMessage', json.loads(run.stdout))
        self.assertEqual(self.store.list()[0]['source']['messages'][0]['text'], '테스트')

    def test_stopped_and_missing_roots_cannot_install_hooks(self):
        self.registry.set_enabled(self.pid, False, self.reg['revision'])
        self.assertEqual(self.install()['hooks'], {})
        self.registry.set_enabled(self.pid, True, self.registry.get(self.pid)['revision'])
        self.repo.rmdir()
        self.assertTrue(self.install()['errors'])
        self.assertFalse(self.repo.exists())

    def test_detect_existing_claude_layout_and_codex(self):
        from obsidian_agent.new_pc_clients import client_targets
        home = self.root / 'home'
        old = home / 'AppData/Roaming/Claude/claude_desktop_config.json'
        modern = home / 'AppData/Local/Claude-Data/claude_pzs8sxrjxfjjc/claude_desktop_config.json'
        old.parent.mkdir(parents=True)
        old.write_bytes(b'{}')
        self.assertEqual(client_targets(home)['claude'], old)
        modern.parent.mkdir(parents=True)
        modern.write_bytes(b'{}')
        self.assertEqual(client_targets(home), {'codex': home / '.codex/config.toml', 'claude': modern})

    def test_root_suggestions_are_local_unique_and_never_matched_from_untrusted_paths(self):
        from obsidian_agent.new_pc_clients import discover_roots
        home = self.root / 'home'
        rows = {name: dict(project_name=name, clients=['codex'], enabled=True)
                for name in ('repo', 'dual', 'obsidian-agent-pilot', 'noproject', '../repo', 'chat')}
        rows['chat']['clients'] = ['chatgpt']
        github = home / 'Desktop/Me/Dev/github'
        for p in [github/'repo', home/'Projects/dual', github/'dual', github/'obsidian_agent', github/'chat']:
            (p / '.git').mkdir(parents=True)
        (github / 'noproject').mkdir()
        self.assertEqual(discover_roots(rows, home), {'repo': github / 'repo'})
        agent = github / 'obsidian_agent'
        (agent / 'obsidian_agent').mkdir()
        for name in ('obsidian_agent/project_registry.py', 'server.py', 'pilot_hook.py'):
            (agent / name).touch()
        self.assertEqual(discover_roots(rows, home),
                         {'repo': github / 'repo', 'obsidian-agent-pilot': agent})
        rows['obsidian_agent'] = dict(project_name='obsidian_agent', clients=['codex'], enabled=True)
        self.assertEqual(discover_roots(rows, home), {'repo': github / 'repo'})
