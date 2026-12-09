import json
import os
import subprocess
import sys
from pathlib import Path
from tests.record_helpers import RecordCase
from obsidian_agent.record_setup import install_project_hooks


class HookExecutionTests(RecordCase):
    def test_claude_configured_command_runs_lifecycle_and_preserves_messages(self):
        entry = Path(__file__).resolve().parents[1] / 'pilot_hook.py'
        install_project_hooks(self.reg, sys.executable, entry)
        settings = json.loads((self.repo/'.claude/settings.local.json').read_text(encoding='utf-8'))
        for event, extra in [('SessionStart', {'source':'startup'}),
                             ('UserPromptSubmit', {'prompt':'직접 실행 입력'}),
                             ('Stop', {'last_assistant_message':'직접 실행 답변'})]:
            hook = settings['hooks'][event][-1]['hooks'][0]
            if 'args' in hook:
                command = [hook['command'], *hook['args']]
            elif os.name == 'nt':
                bash = Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'Git/bin/bash.exe'
                if not bash.exists():
                    self.skipTest('Git Bash required to reproduce the old Windows shell command')
                command = [str(bash), '-c', hook['command']]
            else:
                command = ['/bin/sh', '-c', hook['command']]
            payload = json.dumps(dict(cwd=str(self.repo), session_id='synthetic-exec-check',
                                      hook_event_name=event, **extra)).encode()
            result = subprocess.run(command, input=payload, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
            output = json.loads(result.stdout)
            self.assertNotIn('systemMessage', output)
            if event != 'Stop':
                self.assertIn('additionalContext', output['hookSpecificOutput'])
        messages = [m['text'] for row in self.store.list() for m in row['source']['messages']]
        self.assertEqual(messages, ['직접 실행 입력', '직접 실행 답변'])

    def test_upgrades_only_owned_shell_hooks_without_duplicates(self):
        python = r'C:\Python Folder\python.exe'
        entry = r'C:\agent\pilot_hook.py'
        old_args = [python, '-B', entry, '--vault', self.reg['vault_root'], '--client', 'claude']
        old_command = subprocess.list2cmdline(old_args)
        settings = self.repo/'.claude/settings.local.json'
        settings.parent.mkdir()
        unrelated = {'type':'command','command':'other-command','args':['unchanged']}
        settings.write_text(json.dumps({'hooks':{'Stop':[{'hooks':[
            {'type':'command','command':old_command,'timeout':15}, unrelated]}]}}), encoding='utf-8')
        install_project_hooks(self.reg, python, entry)
        data = json.loads(settings.read_text(encoding='utf-8'))
        hooks = [h for g in data['hooks']['Stop'] for h in g['hooks']]
        self.assertNotIn(old_command, [h['command'] for h in hooks])
        self.assertIn(unrelated, hooks)
        self.assertEqual(len(hooks), 2)
        before = settings.read_bytes()
        install_project_hooks(self.reg, python, entry)
        self.assertEqual(settings.read_bytes(), before)
