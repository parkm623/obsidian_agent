"""Exercise group membership and bounded reads through real MCP and CLI clients."""
import asyncio
import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from obsidian_agent.record_store import RecordStore
from tests.record_helpers import RecordCase


class GroupProtocolTests(RecordCase):
    def test_group_membership_and_source_bound_reads(self):
        config = self.root / 'protocol.toml'
        config.write_text('', encoding='utf-8')
        env = dict(os.environ, OBSIDIAN_VAULT_PATH=str(self.vault), OBSIDIAN_AGENT_CONFIG=str(config),
                   CODEX_HOME=str(self.root), PYTHONDONTWRITEBYTECODE='1')
        server = StdioServerParameters(command=sys.executable, env=env,
                                       args=['-B', '-X', 'utf8', str(Path(__file__).resolve().parents[1] / 'server.py')])
        other = self.registry.register(None, '회사 업무', ['claude'])['project_id']
        store = RecordStore(self.vault, other)
        for title, text in [('private', 'excluded text'), ('shared', '공유' * 300)]:
            source = dict(self.source(), client='claude', session_id=title, conversation_title=title)
            source['messages'][0]['text'] = text
            store.append(json.dumps({'prompt': text}).encode(), source)
        asyncio.run(self._round_trip(server, other))

    async def _round_trip(self, server, other):
        pid = self.reg['project_id']
        async with (
            stdio_client(server, errlog=subprocess.DEVNULL) as streams,
            ClientSession(*streams, read_timeout_seconds=timedelta(seconds=30)) as session,
        ):
            await session.initialize()

            async def call(tool, **args):
                result = await session.call_tool(tool, args)
                self.assertFalse(result.isError, result.content)
                data = result.structuredContent
                if data is None:
                    return json.loads(result.content[0].text)
                return data['result'] if set(data) == {'result'} else data

            async def cli(command, **args):
                result = await asyncio.to_thread(
                    subprocess.run, [server.command, *server.args, command, '--input', '-'],
                    input=json.dumps(args).encode(), capture_output=True, env=server.env, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr.decode())
                return json.loads(result.stdout)

            sources = await call('list_source_conversations', project_id=other)
            ids = {chat['title']: chat['source_conversation_id'] for chat in sources}
            await call('link_project_conversation', project_id=other, original_id=ids['private'],
                       continuation_id=ids['shared'])
            group = await call('create_project_group', name='업무', members=[{'project_id': pid, 'mode': 'all'}])
            gid = group['group_id']
            group = await call('add_group_member', group_id=gid, expected_revision=group['revision'],
                               project_id=other, mode='selected', source_conversation_ids=[ids['shared']])
            self.assertEqual(len(group['members']), 2)
            group = await call('update_project_group', group_id=gid, name='연동', expected_revision=group['revision'])
            self.assertEqual((await call('get_project_group', group_id=gid))['name'], '연동')
            self.assertEqual([g['group_id'] for g in await call('list_project_groups', project_id=other)], [gid])

            await call('set_default_search_group', project_id=pid, group_id=gid)
            omitted = await session.call_tool('set_default_search_group', {'project_id': pid})
            self.assertTrue(omitted.isError)
            catalog = await call('list_group_conversations', project_id=pid)
            self.assertEqual(catalog['group_id'], gid)
            self.assertEqual([(c['project_id'], c['source_conversation_id']) for c in catalog['conversations']],
                             [(other, ids['shared'])])
            visible = next(c for c in sources if c['title'] == 'shared')
            self.assertEqual(catalog['conversations'][0]['project_number'], visible['project_number'])
            self.assertEqual(catalog['conversations'][0]['chat_number'], visible['chat_number'])
            by_id = await cli('group-conversations', group_id=gid)
            self.assertEqual(by_id['conversations'], catalog['conversations'])

            ref = dict(group_id=gid, project_id=other, source_conversation_id=ids['shared'])
            page = await call('read_group_conversation', **ref, max_chars=512)
            self.assertEqual([m['text'] for m in page['messages']], ['공유' * 256])
            self.assertTrue(page['next_cursor'])
            remaining = await call('read_group_conversation', **ref, cursor=page['next_cursor'])
            self.assertEqual([m['text'] for m in remaining['messages']], ['공유' * 44])
            self.assertEqual(await cli('group-read', **ref, cursor=page['next_cursor']), remaining)
            denied = await session.call_tool('read_group_conversation', dict(ref, source_conversation_id=ids['private']))
            self.assertTrue(denied.isError)
            self.assertNotIn('excluded text', str(denied))

            # Misspelling source_conversation_ids must never become a whole-project removal.
            current = await call('get_project_group', group_id=gid)
            typo = dict(ref, expected_revision=current['revision'])
            self.assertTrue((await session.call_tool('remove_group_member', typo)).isError)
            self.assertEqual(await call('get_project_group', group_id=gid), current)

            await call('set_default_search_group', project_id=pid, group_id=None)
            cleared = await session.call_tool('list_group_conversations', {'project_id': pid})
            self.assertTrue(cleared.isError)
            current = await call('get_project_group', group_id=gid)
            await call('remove_group_member', group_id=gid, project_id=other, expected_revision=current['revision'])
            revoked = await session.call_tool('read_group_conversation', dict(ref, cursor=page['next_cursor']))
            self.assertTrue(revoked.isError)
            current = await call('get_project_group', group_id=gid)
            await call('delete_project_group', group_id=gid, expected_revision=current['revision'])
            self.assertEqual(await call('list_project_groups'), [])
