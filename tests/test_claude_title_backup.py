"""Claude Desktop title binding must survive both backup paths without rewriting text."""
import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from obsidian_agent import portable_backup, restore_archive, restore_vault
from obsidian_agent.claude_title_watch import SelectedChats
from obsidian_agent.conversation_access import list_conversations
from obsidian_agent.conversation_titles import observe_claude_title
from obsidian_agent.daily_chat import enqueue, policy_path, select_source
from obsidian_agent.display_numbers import numbered_sources, read_numbers
from obsidian_agent.group_backup import export_group_settings
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.project_session import identify
from obsidian_agent.record_io import atomic, digest, encoded
from obsidian_agent.record_views import locate_message
from tests.test_drive_sync import SyncCase


class ClaudeTitleBackupTests(SyncCase):
    project = '22222222-2222-4222-8222-222222222222'
    url = 'https://claude.ai/chat/11111111-1111-4111-8111-111111111111'
    title = '원래 제목 확인'

    def test_pending_title_keeps_original_links_numbers_and_backups(self):
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))
        self.record(self.a, 'old', '기존 대화 원문 ✓')
        chat = McpChat(self.a, self.pid)
        chat.configure()
        atomic(policy_path(self.a), encoded(dict(schema=1, sources={})))
        select_source(self.a, self.pid, 'claude', self.project)
        SelectedChats(self.a, {self.pid: self.project}).save_list(
            self.project, [dict(url=self.url, title=self.title)])
        question, answer = '제목 연결 질문', '제목 연결 답변'
        result = asyncio.run(identify(SimpleNamespace(vault_path=self.a, config={}), 'claude',
                                      source_project=self.project, new_chat=True, query=question))
        key = result['relay_key']
        user = chat.sync(key, 'turn', question, service='claude')
        reply = chat.reply(key, 'turn', answer)
        pending, = [r for r in list_conversations(self.a, self.pid) if r['link_pending']]
        old = self.a / pending['note_path']
        self.assertEqual(old.parent.name, '연결 대기')
        with old.open('a', encoding='utf8') as f:
            f.write('\n개인 메모 보존\n')
        index = self.a / '목차.md'
        index.write_text(f"[[{pending['note_path'][:-3]}|기존 링크]]", encoding='utf8')
        source, = [c for c in numbered_sources(self.a, self.pid) if c['service'] == 'Claude']
        groups = ProjectGroups(self.a)
        group = groups.create('선택 그룹', [dict(project_id=self.pid, mode='selected',
                                                source_conversation_ids=[source['source_conversation_id']])])
        groups.set_default(self.pid, group['group_id'])
        expected_members = groups.get(group['group_id'])['members']
        numbers, original = read_numbers(self.a), self.raw(self.a)
        self.assertEqual(self.sync(self.a)['uploaded_records'], 3)
        self.assertEqual(self.sync(self.b, project_roots=self.bind)['downloaded_records'], 3)

        config = dict(vault_path=str(self.a), drive_sync=dict(enabled=True, folder_id=self.cloud.folder_id))
        local = SimpleNamespace(vault_source='config', vault_path=self.a, config=config)
        watcher = SelectedChats(self.a, {self.pid: self.project}, local)
        sample = dict(project=self.project, title=self.title, url=self.url,
                      prompt_hash=digest(question.encode()), reply_time='recent')
        enqueue(self.store, self.source(), b'queued')
        self.cloud.offline = True
        with patch('obsidian_agent.sync_drive.connect', return_value=self.cloud) as connect:
            update = watcher.apply(sample, *watcher.candidates())
            self.assertFalse(update['conflicts'])
            self.assertEqual(update['drive_sync']['status'], 'pending')
            self.assertIsNone(watcher.apply(sample, *watcher.candidates()))
            observe_claude_title(self.a, self.pid, user['record_id'], self.url, self.title, settings=local)
            connect.assert_called_once()
        self.cloud.offline = False
        queue = self.a / '.obsidian_agent/daily-chat' / self.pid / 'pending'
        self.assertEqual(len(list(queue.glob('*.json'))), 1)
        self.assertFalse(old.exists())
        self.assertIn(self.title + '|기존 링크]]', index.read_text(encoding='utf8'))
        self.assertTrue(original.items() <= self.raw(self.a).items())
        self.assertEqual(self.sync(self.a)['uploaded_records'], 1)
        self.assertEqual(self.sync(self.b)['downloaded_records'], 1)
        self.assertEqual(self.sync(self.b)['uploaded_records'], 0)

        settings = self.root / 'settings.json'
        exported = export_group_settings(self.a, settings)
        report = portable_backup.rehearse(self.a, self.pid, self.root / 'archive')
        self.assertTrue(report['local_restore_verified'])
        self.assertEqual(report['group_settings_sha256'], exported['sha256'])
        restored = self.root / 'restored'
        part = restore_archive.extract_project(Path(report['archive']), restored)
        restore_vault.restore_registrations(restored, restored, {self.pid: part}, {}, 'nightly')
        self.assertEqual(restore_vault.verify_project(restored, self.pid), (4, 3))
        restore_vault.restore_groups(restored, settings)

        for vault in (self.a, self.b, restored):
            with self.subTest(vault=vault.name):
                self.assertEqual(self.raw(vault), self.raw(self.a))
                self.assertEqual(read_numbers(vault), numbers)
                members = ProjectGroups(vault).get(group['group_id'])['members']
                self.assertEqual(members, expected_members)
                linked, = [r for r in list_conversations(vault, self.pid) if r['service'] == 'Claude']
                self.assertEqual(linked['conversation_id'], pending['conversation_id'])
                self.assertEqual(linked['conversation_url'], self.url)
                self.assertFalse(linked['link_pending'])
                path = vault / linked['note_path']
                self.assertEqual((path.parent.name, path.stem), ('대화', self.title))
                text = path.read_text(encoding='utf8')
                self.assertEqual((text.count(question), text.count(answer)), (1, 1))
                if vault != self.b:  # Local memo text belongs to the ZIP, not the receipt log.
                    self.assertIn('개인 메모 보존', text)
                for saved in (user, reply):
                    link = locate_message(vault, self.pid, saved['record_id'], saved['message_id'])
                    self.assertEqual(link['note_path'], linked['note_path'])
