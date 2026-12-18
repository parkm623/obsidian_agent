"""Exercise both public entry points with a disposable vault."""
import asyncio
import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from obsidian_agent.record_io import encoded
from tests.record_helpers import RecordCase


class CaptureProtocolTests(RecordCase):
    def setUp(self):
        super().setUp()
        config = self.root / 'capture.toml'
        config.write_text('', encoding='utf-8')
        self.env = dict(os.environ, OBSIDIAN_AGENT_CONFIG=str(config), OBSIDIAN_VAULT_PATH=str(self.vault),
                        CODEX_HOME=str(self.root), PYTHONDONTWRITEBYTECODE='1')
        self.args = ['-B', '-X', 'utf8', str(Path(__file__).resolve().parents[1] / 'server.py')]
        self.pid = self.reg['project_id']
        src = self.source()
        self.store.append(encoded(src), src)

    def test_cli_reads_without_rendering_or_assigning_numbers(self):
        args = [sys.executable, *self.args, 'capture-status', '--input', '-']
        result = subprocess.run(args, env=self.env, input=json.dumps(dict(project_id=self.pid)).encode(),
                                capture_output=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(json.loads(result.stdout)['chats'][0]['message_count'], 1)
        self.assertFalse((self.vault/'저장 상태').exists())
        self.assertFalse((self.vault/'.obsidian_agent/display-numbers.json').exists())

    def test_mcp_checks_then_writes_only_requested_note(self):
        asyncio.run(self.round_trip())

    async def round_trip(self):
        server = StdioServerParameters(command=sys.executable, env=self.env, args=self.args)
        async with (
            stdio_client(server, errlog=subprocess.DEVNULL) as streams,
            ClientSession(*streams, read_timeout_seconds=timedelta(seconds=45)) as session,
        ):
            await session.initialize()

            async def call(name, **kwargs):
                r = await session.call_tool(name, dict(project_id=self.pid, **kwargs))
                self.assertFalse(r.isError, r.content)
                return r.structuredContent or json.loads(r.content[0].text)

            result = await call('get_capture_status')
            chat, = result['chats']
            self.assertNotIn('hello', str(chat))
            ref = dict(source_conversation_id=chat['source_conversation_id'], chat_id='s1')
            compared = await call('verify_chat_capture', **ref, messages=[dict(turn_id='t1', role='user', text='hello')])
            self.assertTrue(compared['window_verified'])
            rejected = await session.call_tool('get_capture_status', dict(project_id=self.pid, group_id='typo'))
            self.assertTrue(rejected.isError)
            self.assertFalse((self.vault/'저장 상태').exists())
            note = await call('refresh_capture_note')
            self.assertTrue((self.vault/note['note_path']).is_file())
            self.assertEqual(self.store.verify()['record_count'], 1)
