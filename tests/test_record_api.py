import json
from tests.record_helpers import RecordCase
from obsidian_agent.record_api import RecordingService


class ApiTests(RecordCase):
    def test_api_read_and_status(self):
        service = RecordingService(self.vault)
        row = self.store.append(b'{"hello":true}', self.source())
        status = service.status(self.reg['project_id'])
        self.assertEqual(status['record_count'], 1)
        self.assertFalse(status['separate_backup_verified'])
        self.assertEqual(service.read(self.reg['project_id'], row['record_id'])['raw_text'], '{"hello":true}')

    def test_project_hook_install_merge_and_idempotence(self):
        from obsidian_agent.record_setup import install_project_hooks
        settings = self.repo / '.claude/settings.local.json'
        settings.parent.mkdir()
        settings.write_text(json.dumps({'permissions': {'allow': ['Read']}, 'hooks': {'Stop': [{'hooks': [{'type': 'command', 'command': 'other-command'}]}]}}))
        a = install_project_hooks(self.reg, 'C:/Python/python.exe', 'C:/app/pilot_hook.py')
        data = json.loads(settings.read_text())
        self.assertEqual(data['permissions'], {'allow': ['Read']})
        self.assertEqual(len(data['hooks']['Stop']), 2)
        b = install_project_hooks(self.reg, 'C:/Python/python.exe', 'C:/app/pilot_hook.py')
        self.assertEqual(settings.read_text(), json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2))
        self.assertEqual(a['installed_clients'], b['installed_clients'])
