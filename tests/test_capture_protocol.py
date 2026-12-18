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

    def test_daily_chat_context_accepts_query_on_both_transports(self):
        from obsidian_agent.daily_chat import policy_path
        from obsidian_agent.record_io import atomic
        atomic(policy_path(self.vault), encoded({'sources': {}}))
        src = dict(self.source('long'), session_id='older', client='claude')
        src['messages'][0]['text'] = 'x' * 1200 + 'cobalt decision' + 'y' * 1200
        self.store.append(encoded(src), src)
        args = dict(project_id=self.pid, service='claude', conversation_key='fresh', query='cobalt')

        async def read_context():
            server = StdioServerParameters(command=sys.executable, env=self.env, args=self.args)
            async with stdio_client(server, errlog=subprocess.DEVNULL) as streams, ClientSession(*streams) as session:
                await session.initialize()
                result = await session.call_tool('read_daily_chat_context', args)
                self.assertFalse(result.isError, result.content)
                self.assertIn('cobalt decision', (result.structuredContent or json.loads(result.content[0].text))['text'])

        asyncio.run(read_context())
        for force in (False, True):
            result = subprocess.run([sys.executable, *self.args, 'daily-context', '--input', '-'],
                                    env=self.env, input=encoded(dict(args, force=force)), capture_output=True, timeout=45)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            data = json.loads(result.stdout)
            self.assertEqual(data['already_read'], not force)
            self.assertEqual('cobalt decision' in data['text'], force)
        self.assertEqual(len(self.store.verified_rows()), 2)
        self.assertFalse((self.vault/'.obsidian_agent/display-numbers.json').exists())

    def test_review_through_cli_then_mcp_is_idempotent(self):
        from obsidian_agent.capture_status import get_capture_status
        from obsidian_agent.record_hooks import RecordHookAdapter
        RecordHookAdapter(self.vault).handle(encoded(dict(
            cwd=str(self.repo), session_id='s1', turn_id='t1', hook_event_name='Stop')), 'codex')
        chat, = get_capture_status(self.vault, self.pid)['chats']
        issue, = chat['missing_details']
        args = dict(project_id=self.pid, source_conversation_id=chat['source_conversation_id'],
                    evidence=dict(kind='empty_final', record_id=issue['record_id'], turn_id='t1',
                                  session_id='s1', final_text=''))
        result = subprocess.run([sys.executable, *self.args, 'capture-review', '--input', '-'],
                                env=self.env, input=json.dumps(args).encode(), capture_output=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertTrue(json.loads(result.stdout)['changed'])
        asyncio.run(self.repeat_review(args))

    async def repeat_review(self, args):
        server = StdioServerParameters(command=sys.executable, env=self.env, args=self.args)
        async with stdio_client(server, errlog=subprocess.DEVNULL) as streams, ClientSession(*streams) as session:
            await session.initialize()
            repeat = await session.call_tool('record_capture_review', args)
            self.assertFalse(repeat.isError, repeat.content)
            self.assertFalse((repeat.structuredContent or json.loads(repeat.content[0].text))['changed'])
            rejected = await session.call_tool('record_capture_review', dict(args, ignore=True))
            self.assertTrue(rejected.isError)
            result = await session.call_tool('get_capture_status', dict(project_id=self.pid))
            self.assertFalse(result.isError, result.content)
            status = result.structuredContent or json.loads(result.content[0].text)
            self.assertEqual(status['chats'][0]['reviewed_empty_finals'], 1)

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
