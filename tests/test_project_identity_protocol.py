"""Exercise shared instructions and project identity on live stdio and CLI transports."""
import asyncio
import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client

from obsidian_agent.daily_chat import policy_path, select_source
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.record_io import atomic, encoded
from tests.record_helpers import RecordCase


class IdentityProtocolTests(RecordCase):
    def setUp(self):
        super().setUp()
        config = self.root / 'test.toml'
        config.write_text('', encoding='utf-8')
        self.env = dict(os.environ, OBSIDIAN_AGENT_CONFIG=str(config), OBSIDIAN_VAULT_PATH=str(self.vault),
                        CODEX_HOME=str(self.root), PYTHONDONTWRITEBYTECODE='1')
        self.args = ['-B', '-X', 'utf8', str(Path(__file__).resolve().parents[1] / 'server.py')]
        # Even when the process runs in a registered checkout, it is not evidence of the caller's project.
        self.server = StdioServerParameters(command=sys.executable, args=self.args, env=self.env, cwd=self.repo)
        self.pid = self.reg['project_id']
        atomic(policy_path(self.vault), encoded({'schema': 1, 'sources': {}}))
        select_source(self.vault, self.pid, 'other-ai', 'team-id')
        src = self.source()
        src['messages'][0]['text'] = 'private cobalt decision'
        self.store.append(encoded(src), src)

    async def call(self, client, tool='resolve_recording_project', **args):
        result = await client.call_tool(tool, args)
        self.assertFalse(result.isError, result.content)
        return result.structuredContent or json.loads(result.content[0].text)

    def assert_unresolved(self, data):
        self.assertFalse(data['resolved'])
        self.assertNotIn('project_id', data)
        self.assertFalse(data.get('text'))
        self.assertNotIn(self.pid, str(data))
        self.assertNotIn('private cobalt decision', str(data))
        self.assertFalse((self.vault / '.obsidian_agent/display-numbers.json').exists())
        self.assertFalse(list((self.vault / '.obsidian_agent/daily-chat').glob('*/context/*.json')))

    def test_client_roots_are_checked_for_each_call_and_cannot_widen_access(self):
        asyncio.run(self.root_requests())

    async def root_requests(self):
        child = self.repo / '한 글'
        child.mkdir()
        other = self.root / 'other'
        other.mkdir()
        self.registry.register(str(other), 'other', ['codex'])
        uris = None

        async def list_roots(_context):
            if uris is None:
                return types.ErrorData(code=-32601, message='Unavailable')
            return types.ListRootsResult(roots=[types.Root(uri=u, name='demo') for u in uris])

        async with stdio_client(self.server, errlog=subprocess.DEVNULL) as streams, ClientSession(
            *streams, list_roots_callback=list_roots, read_timeout_seconds=timedelta(seconds=20)
        ) as client:
            init = await client.initialize()
            self.assertIn('resolve_recording_project', init.instructions)
            self.assertNotIn(self.pid, init.instructions)
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            self.assertNotIn('ctx', tools['resolve_recording_project'].inputSchema['properties'])
            args = dict(service='codex', conversation_key='new', query='cobalt')
            for uris in (None, [], [self.root.as_uri()], [self.repo.as_uri() + '?irrelevant'],
                         [self.repo.as_uri(), other.as_uri()], [self.repo.as_uri(), self.root.as_uri()]):
                with self.subTest(uris=uris):
                    self.assert_unresolved(await self.call(client, **args))
            uris = [child.as_uri()]
            self.assert_unresolved(await self.call(client, cwd=str(other), **args))
            first = await self.call(client, **args)
            self.assertTrue(first['resolved'])
            self.assertEqual(first['project_id'], self.pid)
            self.assertIn('private cobalt decision', first['text'])
            repeat = await self.call(client, cwd=str(self.repo), **args)
            self.assertTrue(repeat['already_read'])
            self.assertEqual(repeat['text'], '')
            legacy = await client.call_tool('read_daily_chat_context', dict(args, project_id=self.pid))
            self.assertFalse(legacy.isError, legacy.content)
            self.assertTrue((legacy.structuredContent or json.loads(legacy.content[0].text))['already_read'])

    def test_no_client_roots_requires_explicit_evidence_and_cli_shares_daily_marker(self):
        args = dict(service='other-ai', source_project='team-id', conversation_key='fresh', query='cobalt')
        asyncio.run(self.source_requests(args))
        result = subprocess.run([sys.executable, *self.args, 'project-resolve', '--input', '-'],
                                cwd=self.repo, env=self.env, input=encoded(args), capture_output=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        data = json.loads(result.stdout)
        self.assertEqual(data['project_id'], self.pid)
        self.assertTrue(data['already_read'])
        self.assertEqual(data['text'], '')
        self.assertEqual(len(self.store.verified_rows()), 1)
        self.assertFalse((self.vault / '.obsidian_agent/display-numbers.json').exists())

    def test_bound_chat_can_start_without_a_service_chat_id_over_stdio(self):
        asyncio.run(self.bound_chat())

    async def bound_chat(self):
        async with stdio_client(self.server, errlog=subprocess.DEVNULL) as streams, ClientSession(*streams) as client:
            init = await client.initialize()
            self.assertNotIn('team-id', init.instructions)
            response = await client.call_tool('get_project_recording_guide', {'project_id': self.pid})
            guide = response.structuredContent or json.loads(response.content[0].text)
            self.assertIn('other-ai', guide.get('project_bootstraps', {}))
            args = dict(service='other-ai', source_project='team-id', query='cobalt')
            self.assert_unresolved(await self.call(client, **dict(args, service='claude'), new_chat=True))
            result = await self.call(client, **args, new_chat=True)
            self.assertEqual(result['policy_revision'], guide['policy_revision'])
            self.assertIn('private cobalt decision', result['text'])
            again = await self.call(client, **args, conversation_key=result['conversation_key'])
            self.assertTrue(again['already_read'])
            self.assertEqual(again['text'], '')

    def test_claude_desktop_reads_once_and_records_each_turn_over_stdio(self):
        select_source(self.vault, self.pid, 'claude', 'desktop-project')
        McpChat(self.vault, self.pid).configure()
        original, = self.store.verified_rows()
        turns = [('cobalt 결정은 무엇이었어?', '코발트로 결정했어.'), ('왜 그랬어?', '기록에 이유는 없어.')]
        relay = asyncio.run(self.desktop_turns(turns))
        first, *added = self.store.verified_rows()
        self.assertEqual(first, original)
        self.assertEqual(len(added), 4)
        self.assertEqual({r['source']['session_id'] for r in added}, {relay})
        self.assertEqual([(m['role'], m['text']) for r in added for m in r['source']['messages']],
                         [(role, text) for pair in turns for role, text in zip(('user', 'assistant'), pair)])
        notes = [p.read_text(encoding='utf-8') for p in self.store.area.glob('대화/*.md')]
        self.assertTrue(any(all(text in body for pair in turns for text in pair) for body in notes))

    async def desktop_turns(self, turns):
        async with stdio_client(self.server, errlog=subprocess.DEVNULL) as streams, ClientSession(
            *streams, read_timeout_seconds=timedelta(seconds=20)
        ) as client:
            await client.initialize()
            identity = dict(service='claude', source_project='desktop-project')
            self.assert_unresolved(await self.call(client, service='claude', source_project='unregistered'))
            confirmed = await self.call(client, **identity)
            self.assertTrue(confirmed['resolved'])
            self.assertEqual(confirmed['project_id'], self.pid)
            self.assertFalse(confirmed['relay_required'])
            self.assertFalse({'relay_key', 'conversation_key', 'text'} & confirmed.keys())
            self.assertFalse((self.vault / '.obsidian_agent/daily-chat').exists())
            start = await self.call(client, **identity, project_id=confirmed['project_id'],
                                    new_chat=True, query=turns[0][0])
            self.assertTrue(start['relay_required'])
            self.assertTrue(start['conversation_key'].startswith('ctx-'))
            self.assertNotEqual(start['relay_key'], start['conversation_key'])
            self.assertIn('sync_project_chat', start['instructions'])
            self.assertIn('save_project_reply', start['instructions'])
            self.assertIn('private cobalt decision', start['text'])
            self.assertEqual(len(self.store.list()), 1)
            for n, (question, answer) in enumerate(turns, 1):
                args = dict(project_id=self.pid, conversation_key=start['relay_key'], turn_key=f't{n}')
                for tool, message in [('sync_project_chat', dict(service='claude', user_text=question)),
                                      ('save_project_reply', dict(assistant_text=answer))]:
                    saved = await self.call(client, tool, **args, **message)
                    self.assertTrue(saved['saved'])
                    self.assertTrue(saved['notes_updated'])
                    self.assertNotIn('private cobalt decision', str(saved))
                    retry = await self.call(client, tool, **args, **message)
                    self.assertEqual(retry['record_id'], saved['record_id'])
            return start['relay_key']

    async def source_requests(self, args):
        async with stdio_client(self.server, errlog=subprocess.DEVNULL) as streams, ClientSession(*streams) as client:
            await client.initialize()
            self.assert_unresolved(await self.call(client, service='codex', conversation_key='fresh', query='cobalt'))
            self.assert_unresolved(await self.call(client, **dict(args, source_project='unknown')))
            data = await self.call(client, **args)
            self.assertEqual(data['project_id'], self.pid)
            self.assertFalse(data['already_read'])
            self.assertIn('private cobalt decision', data['text'])
