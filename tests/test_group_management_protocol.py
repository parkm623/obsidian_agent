"""Exercise explicit group management through stdio MCP and standalone CLI processes."""
import asyncio
import json
import os
import subprocess
import sys
from datetime import timedelta
from hashlib import sha256
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from obsidian_agent.display_numbers import numbered_sources, read_numbers
from obsidian_agent.project_groups import ProjectGroups
from tests.record_helpers import RecordCase


class GroupManagementProtocolTests(RecordCase):
    def setUp(self):
        super().setUp()
        config = self.root / 'group-management.toml'
        config.write_text('', encoding='utf-8')
        self.env = dict(os.environ, OBSIDIAN_AGENT_CONFIG=str(config), OBSIDIAN_VAULT_PATH=str(self.vault),
                        CODEX_HOME=str(self.root), PYTHONDONTWRITEBYTECODE='1')
        self.args = ['-B', '-X', 'utf8', str(Path(__file__).resolve().parents[1] / 'server.py')]
        self.pid = self.reg['project_id']
        self.groups = ProjectGroups(self.vault)
        group = self.groups.create('업무', [dict(project_id=self.pid, mode='all')])
        self.gid = group['group_id']
        self.groups.set_default(self.pid, self.gid)
        self.backup = self.root / '그룹 설정.json'

    def number_chat(self):
        src = self.source()
        self.store.append(b'{}', src)
        chat, = numbered_sources(self.vault, self.pid)
        return chat['source_conversation_id']

    def rename_in_note(self, result):
        self.assertEqual(result['note_path'], '프로젝트 그룹/그룹 관리.md')
        path = self.vault / result['note_path']
        data = path.read_bytes()
        self.assertIn('## 업무'.encode(), data)
        path.write_bytes(data.replace('## 업무'.encode(), '## 새 이름'.encode(), 1))

    def check_group(self, name, is_default=True):
        group = self.groups.get(self.gid)
        self.assertEqual(group['name'], name)
        self.assertEqual(group['members'][0]['is_default'], is_default)

    def test_mcp_previews_are_read_only_and_writes_require_exact_arguments(self):
        asyncio.run(self._round_trip())

    async def _round_trip(self):
        server = StdioServerParameters(command=sys.executable, env=self.env, args=self.args)
        async with (
            stdio_client(server, errlog=subprocess.DEVNULL) as streams,
            ClientSession(*streams, read_timeout_seconds=timedelta(seconds=30)) as session,
        ):
            await session.initialize()

            async def call(tool, **args):
                result = await session.call_tool(tool, args)
                self.assertFalse(result.isError, result.content)
                return result.structuredContent or json.loads(result.content[0].text)

            exported = await call('export_group_settings', destination=str(self.backup))
            self.assertEqual(Path(exported['path']), self.backup)
            self.assertEqual(exported['sha256'], sha256(self.backup.read_bytes()).hexdigest())
            generated = await call('refresh_group_note', picker_project_ids=[self.pid])
            self.assertEqual(generated['picker_project_ids'], [self.pid])
            self.rename_in_note(generated)
            edit = await call('preview_group_note_changes')
            self.assertTrue(edit['can_apply'], edit)
            for bad in ({}, dict(preview_token=edit['preview_token'], dry_run=True)):
                self.assertTrue((await session.call_tool('apply_group_note_changes', bad)).isError)
            self.check_group('업무')
            applied = await call('apply_group_note_changes', preview_token=edit['preview_token'])
            self.assertTrue(applied['applied'], applied)
            self.groups.set_default(self.pid, None)
            source = dict(source=str(self.backup))
            restore = await call('preview_group_restore', **source)
            self.assertTrue(restore['can_restore'], restore)
            for bad in (source, dict(source, preview_token=restore['preview_token'], merge=True)):
                self.assertTrue((await session.call_tool('restore_group_settings', bad)).isError)
            self.check_group('새 이름', is_default=False)
            result = await call('restore_group_settings', **source, preview_token=restore['preview_token'])
            self.assertTrue(result['restored'], result)
            self.check_group('업무')

            cid = self.number_chat()
            legacy = str(self.root / 'legacy.json')
            rejected = await session.call_tool('export_group_settings',
                                               dict(destination=legacy, include_numbers='false'))
            self.assertTrue(rejected.isError)
            self.assertFalse(Path(legacy).exists())
            self.assertFalse((await call('export_group_settings', destination=legacy,
                                         include_numbers=False))['numbers_included'])
            combined = str(self.root / 'combined.json')
            bundle = await call('export_group_settings', destination=combined)
            self.assertEqual(bundle['chat_number_count'], 1)
            (self.vault / '.obsidian_agent/display-numbers.json').unlink()
            plan = await call('preview_group_restore', source=combined)
            self.assertTrue(plan['numbers_included'])
            self.assertEqual(plan['number_changes']['added_chat_count'], 1)
            restored = await call('restore_group_settings', source=combined, preview_token=plan['preview_token'])
            self.assertTrue(restored['numbers_restored'])
            self.assertEqual(read_numbers(self.vault), ({self.pid: 1}, {self.pid: {cid: 1}}))

    def test_cli_accepts_preview_tokens_across_processes(self):
        def run(command, **args):
            result = subprocess.run([sys.executable, *self.args, command, '--input', '-'], env=self.env,
                                    input=json.dumps(args).encode(), capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            return json.loads(result.stdout)

        cid = self.number_chat()
        exported = run('group-export', destination=str(self.backup))
        self.assertTrue(exported['numbers_included'])
        self.rename_in_note(run('group-note'))
        edit = run('group-note-preview')
        self.assertTrue(edit['can_apply'], edit)
        self.check_group('업무')
        self.assertTrue(run('group-note-apply', preview_token=edit['preview_token'])['applied'])
        (self.vault / '.obsidian_agent/display-numbers.json').unlink()
        restore = run('group-restore-preview', source=exported['path'])
        self.assertTrue(restore['can_restore'], restore)
        self.check_group('새 이름')
        result = run('group-restore', source=exported['path'], preview_token=restore['preview_token'])
        self.assertTrue(result['restored'], result)
        self.assertEqual(read_numbers(self.vault), ({self.pid: 1}, {self.pid: {cid: 1}}))
        self.check_group('업무')
