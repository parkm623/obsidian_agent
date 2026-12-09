import json
import os
import subprocess
import sys
from pathlib import Path
from tests.record_helpers import RecordCase


class EndToEndTests(RecordCase):
    def run_hook(self, event, session, **fields):
        root = Path(__file__).resolve().parents[1]
        payload = dict(cwd=str(self.repo), session_id=session, hook_event_name=event, **fields)
        process = subprocess.run([sys.executable, '-B', str(root / 'pilot_hook.py'), '--vault', str(self.vault), '--client', 'codex'],
                                 input=json.dumps(payload), text=True, encoding='utf-8', capture_output=True, timeout=15)
        self.assertEqual(process.returncode, 0)
        result = json.loads(process.stdout)
        self.assertNotIn('unavailable', result.get('systemMessage', ''))
        return result

    def test_one_registration_multiple_processes(self):
        self.run_hook('UserPromptSubmit', 'first', prompt='사용자 원문 Keep graphs', turn_id='t1')
        self.run_hook('Stop', 'first', last_assistant_message='답변 원문 Graph retained', turn_id='t1')
        result = self.run_hook('SessionStart', 'new-chat', source='startup')
        self.assertIn('Keep graphs', result['hookSpecificOutput']['additionalContext'])
        self.assertIn('Graph retained', result['hookSpecificOutput']['additionalContext'])
        resumed = self.run_hook('SessionStart', 'first', source='resume')
        self.assertIn('사용자 원문', resumed['hookSpecificOutput']['additionalContext'])
        self.registry.set_enabled(self.reg['project_id'], False, self.reg['revision'])
        count = len(self.store.list())
        self.assertEqual(self.run_hook('UserPromptSubmit', 'first', prompt='private'), {})
        self.assertEqual(len(self.store.list()), count)

    def test_cli_uses_same_service_and_errors(self):
        root = Path(__file__).resolve().parents[1]
        arguments = self.root / 'args.json'
        arguments.write_text(json.dumps({'project_id': self.reg['project_id']}))
        env = dict(os.environ, OBSIDIAN_VAULT_PATH=str(self.vault), PYTHONUTF8='1')
        env.pop('OBSIDIAN_AGENT_CONFIG', None)
        result = subprocess.run([sys.executable, '-B', str(root / 'server.py'), 'record-status', '--input', str(arguments)],
                                env=env, capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['registration']['project_id'], self.reg['project_id'])
