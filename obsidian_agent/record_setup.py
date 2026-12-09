"""Install only project-local lifecycle commands; preserve other settings."""
import os
import shlex
import subprocess
from pathlib import Path
from obsidian_agent.record_io import atomic, checked, encoded, read_json, digest


def _legacy_command(command, registration, entry_path, client):
    try:
        args = [arg.strip('"') for arg in shlex.split(command, posix=False)]
        if len(args) != 7 or args[1] != '-B' or args[3] != '--config' or args[5:] != ['--client', client]:
            return False
        if Path(args[2]).resolve() != Path(entry_path).resolve():
            return False
        config = read_json(Path(args[4]))
        return (config.get('project_name') == registration['project_name']
                and Path(config['project_root']).resolve() == Path(registration['project_root']).resolve()
                and Path(config['vault_root']).resolve() == Path(registration['vault_root']).resolve())
    except (OSError, ValueError, KeyError, TypeError):
        return False


def install_project_hooks(registration, python_path, entry_path):
    if registration.get('project_root') is None:
        raise ValueError('Chat-only projects use project instructions, not Code hooks')
    root = Path(registration['project_root'])
    result = {'installed_clients': [], 'verified_clients': [], 'settings_paths': []}
    for client in registration['clients']:
        relative = '.codex/hooks.json' if client == 'codex' else '.claude/settings.local.json'
        path = checked(root, root / relative)
        original = path.read_bytes() if path.exists() else None
        data = read_json(path) if original is not None else {}
        hooks = data.setdefault('hooks', {})
        if not isinstance(hooks, dict):
            raise ValueError('Existing hooks must be an object')
        args = [str(python_path), '-B', str(entry_path), '--vault', registration['vault_root'], '--client', client]
        command = subprocess.list2cmdline(args) if os.name == 'nt' else shlex.join(args)
        old_shell_commands = {subprocess.list2cmdline(args), shlex.join(args)}
        # Claude's Windows shell form defaults to Git Bash, not CommandLineToArgvW.
        # Exec form preserves paths literally (including backslashes and spaces).
        handler = ({'type': 'command', 'command': args[0], 'args': args[1:], 'timeout': 15}
                   if client == 'claude' else {'type': 'command', 'command': command, 'timeout': 15})
        for event in ('SessionStart', 'UserPromptSubmit', 'Stop'):
            entries = hooks.setdefault(event, [])
            if not isinstance(entries, list):
                raise ValueError('Existing hook entries must be a list')
            for group in entries:
                group['hooks'] = [item for item in group.get('hooks', [])
                                  if not (item.get('type', 'command') == 'command' and 'args' not in item
                                          and (_legacy_command(item.get('command', ''), registration, entry_path, client)
                                               or (client == 'claude' and item.get('command') in old_shell_commands)))]
            entries[:] = [group for group in entries if group.get('hooks')]
            if any(item.get('type', 'command') == 'command' and item.get('command') == handler['command']
                   and item.get('args') == handler.get('args') for group in entries for item in group.get('hooks', [])):
                continue
            item = dict(handler)
            if client == 'codex' and event != 'Stop':
                item['additionalContextLimit'] = 8000
            group = {'hooks': [item]}
            if event == 'SessionStart':
                group['matcher'] = 'startup|resume|clear|compact'
            entries.append(group)
        updated = encoded(data)
        if updated != original:
            if original is not None:
                backup = checked(root, root / '.obsidian-recording-setup' / (digest(original) + '.json'))
                if not backup.exists():
                    atomic(backup, original)
            atomic(path, updated)
        result['installed_clients'].append(client)
        result['settings_paths'].append(str(path))
    return result
