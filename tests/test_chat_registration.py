from tests.record_helpers import RecordCase
from tests.helpers import load_server
from obsidian_agent.drive_backup import configure_default, list_targets
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_setup import install_project_hooks


class ChatRegistrationTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.server = load_server(self.vault)

    def register_chat(self, name='Example Project'):
        self.assertTrue(callable(getattr(self.server, 'register_chat_project', None)),
                        'Chat registration must not require a local project folder')
        return self.server.register_chat_project(project_name=name)

    def test_name_only_registration_starts_relay_and_enrolls_drive(self):
        configure_default(self.vault, 'test-drive-folder', 'test-backup')
        result = self.register_chat()
        reg = result['registration']
        self.assertIsNone(reg['project_root'])
        self.assertTrue(result['drive_backup']['eligible_for_scheduled_backup'])
        self.assertFalse(result['chat_setup']['project_instructions_applied'])
        self.assertFalse(result['chat_setup']['complete_transcript_verified'])
        chat = McpChat(self.vault, reg['project_id'])
        chat.sync('first', '1', '첫 질문')
        chat.reply('first', '1', '첫 답변')
        context = chat.sync('second', '1', '이어서')['context']['text']
        self.assertIn('첫 질문', context)
        self.assertIn('첫 답변', context)
        self.assertEqual(len(RecordStore(self.vault, reg['project_id']).list()), 3)
        status = self.server.get_recording_status(reg['project_id'])
        self.assertFalse(status['separate_backup_verified'])
        self.assertEqual([r['project_id'] for r in list_targets(self.vault)], [reg['project_id']])

    def test_retry_does_not_duplicate_or_resume_stopped_project(self):
        first = self.register_chat()
        reg = first['registration']
        self.assertEqual(first, self.register_chat())
        self.registry.set_enabled(reg['project_id'], False, reg['revision'])
        with self.assertRaises(ValueError):
            self.register_chat()
        self.assertEqual(len(self.registry.list()), 2)
        self.assertFalse(self.registry.get(reg['project_id'])['enabled'])

    def test_chat_cannot_claim_code_hooks_or_merge_existing_name(self):
        chat = self.register_chat()['registration']
        self.assertEqual(self.registry.resolve(str(self.repo), 'claude')['project_id'], self.reg['project_id'])
        self.assertIsNone(self.registry.resolve(str(self.vault), 'claude'))
        with self.assertRaises(ValueError):
            install_project_hooks(chat, 'python', 'pilot_hook.py')
        with self.assertRaises(ValueError):
            self.register_chat('demo')
        self.assertEqual(self.registry.get(self.reg['project_id']), self.reg)
        code_root = self.root / 'another-repo'
        code_root.mkdir()
        code = self.registry.register(str(code_root), 'another-code', ['claude'])
        self.assertEqual(self.registry.resolve(str(code_root), 'claude')['project_id'], code['project_id'])

    def test_chat_records_survive_local_backup_and_restore_without_code_folder(self):
        from review.prepare_backup_rehearsal import rehearse
        reg = self.register_chat()['registration']
        chat = McpChat(self.vault, reg['project_id'])
        chat.sync('first', '1', '보존할 질문')
        chat.reply('first', '1', '보존할 답변')
        report = rehearse(self.vault, reg['project_id'], self.root / 'backup')
        self.assertTrue(report['local_restore_verified'])
        self.assertEqual(report['verified_message_links'], 2)

    def test_invalid_name_rejected_without_registration(self):
        for name in ('', '../other', 'a/../b'):
            with self.assertRaises(ValueError):
                self.register_chat(name)
        self.assertEqual(self.registry.list(), [self.reg])

    def test_legacy_code_hook_ignores_folderless_registration(self):
        import json
        from obsidian_agent.hook_pilot import PilotAdapter
        self.register_chat()
        # Legacy project is not in the new registry, so the scan visits the Chat row.
        settings = dict(schema=1, enabled=True, project_root=str(self.repo),
                        vault_root=str(self.vault), project_name='legacy-other', clients={'codex': True})
        raw = json.dumps(dict(cwd=str(self.repo), session_id='legacy',
                              hook_event_name='UnsupportedEvent')).encode()
        self.assertEqual(PilotAdapter(settings).handle(raw, 'codex'), {})
