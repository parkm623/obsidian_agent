"""Group search and context retrieval across MCP and CLI in a synthetic vault."""
import asyncio
import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from obsidian_agent.conversation_access import list_source_conversations
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_io import encoded
from tests.record_helpers import RecordCase


class GroupSearchProtocolTests(RecordCase):
    def setUp(self):
        super().setUp()
        config = self.root / 'group-search.toml'
        config.write_text('', encoding='utf-8')
        self.env = dict(os.environ, OBSIDIAN_AGENT_CONFIG=str(config), OBSIDIAN_VAULT_PATH=str(self.vault),
                        CODEX_HOME=str(self.root), PYTHONDONTWRITEBYTECODE='1')
        self.args = ['-B', '-X', 'utf8', str(Path(__file__).resolve().parents[1] / 'server.py')]
        self.pid = self.reg['project_id']
        for i, (session, text) in enumerate([
            ('chosen', '첨부파일 오류'),
            ('chosen', 'DEMOAPI-129의 응답'),
            ('excluded', 'DEMOAPI-129 private'),
            ('chosen', '원문 확인'),
            ('chosen', 'demoapi-129 재확인'),
            ('chosen', '403 {"field": "value"}'),
        ]):
            source = dict(self.source(str(i)), session_id=session, client='claude', conversation_title=session)
            source['messages'][0].update(message_id=str(i), text=text)
            self.store.append(encoded(source), source)
        self.ids = {row['title']: row['source_conversation_id']
                    for row in list_source_conversations(self.vault, self.pid)}
        groups = ProjectGroups(self.vault)
        self.group = groups.create('업무', [dict(project_id=self.pid, mode='selected',
                                               source_conversation_ids=[self.ids['chosen']])])
        self.gid = self.group['group_id']
        groups.set_default(self.pid, self.gid)

    def test_mcp_paginates_only_allowed_hits_and_limits_context(self):
        asyncio.run(self._round_trip())

    async def _round_trip(self):
        server = StdioServerParameters(command=sys.executable, env=self.env, args=self.args)
        async with (
            stdio_client(server, errlog=subprocess.DEVNULL) as streams,
            ClientSession(*streams, read_timeout_seconds=timedelta(seconds=30)) as session,
        ):
            await session.initialize()

            async def call(tool, **args):
                response = await session.call_tool(tool, args)
                self.assertFalse(response.isError, response.content)
                return response.structuredContent or json.loads(response.content[0].text)

            query = dict(query='DemoApi-129', project_id=self.pid, limit=1)
            page = await call('search_group_messages', **query)
            self.assertEqual(page['group_id'], self.gid)
            self.assertEqual(page['revision'], self.group['revision'])
            self.assertTrue(page['next_cursor'])
            second = await call('search_group_messages', **query, cursor=page['next_cursor'])
            self.assertIsNone(second['next_cursor'])
            hits = page['results'] + second['results']
            self.assertCountEqual([hit['message_id'] for hit in hits], ['1', '4'])
            self.assertNotIn('private', str(hits))
            hit = next(h for h in hits if h['message_id'] == '1')
            ref = dict(group_id=self.gid, project_id=hit['project_id'],
                       source_conversation_id=hit['source_conversation_id'], hit_id=hit['hit_id'])
            context = await call('read_group_message_context', **ref, before=1, after=1, max_chars=512)
            self.assertEqual(context['match_index'], 1)
            self.assertEqual([m['text'] for m in context['messages']], ['첨부파일 오류', 'DEMOAPI-129의 응답', '원문 확인'])
            empty = await call('search_group_messages', query='private', group_id=self.gid)
            self.assertEqual(empty['results'], [])
            for literal in ('403', '{"field": "value"}'):
                found = await call('search_group_messages', query=literal, group_id=self.gid)
                hit, = found['results']
                self.assertIn(literal, hit['snippet'])

            for invalid in (dict(query, group_id=self.gid), dict(query, limit=21), dict(query, limit=True),
                            dict(query, query='  '), dict(query, group='typo'), dict(query='DEMOAPI-129')):
                rejected = await session.call_tool('search_group_messages', invalid)
                self.assertTrue(rejected.isError, invalid)
            for invalid in (dict(ref, before=True), dict(ref, after=11), dict(ref, max_chars=511)):
                rejected = await session.call_tool('read_group_message_context', invalid)
                self.assertTrue(rejected.isError, invalid)
            denied = await session.call_tool('read_group_message_context',
                                             dict(ref, source_conversation_id=self.ids['excluded']))
            self.assertTrue(denied.isError)
            self.assertNotIn('private', str(denied))

    def test_cli_context_reuses_hit_across_processes(self):
        def run(command, **args):
            result = subprocess.run([sys.executable, *self.args, command, '--input', '-'], env=self.env,
                                    input=json.dumps(args).encode(), capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            return json.loads(result.stdout)

        page = run('group-search', query='첨부', group_id=self.gid)
        hit, = page['results']
        self.assertIn('첨부', hit['snippet'])
        context = run('group-context', group_id=page['group_id'], project_id=hit['project_id'],
                      source_conversation_id=hit['source_conversation_id'], hit_id=hit['hit_id'],
                      before=0, after=0)
        self.assertEqual([m['text'] for m in context['messages']], ['첨부파일 오류'])
