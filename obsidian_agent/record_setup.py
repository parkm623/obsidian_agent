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


def _arguments(client, python_path, entry_path, vault):
    return [str(python_path), '-B', str(entry_path), '--vault', str(vault), '--client', client]


def hook_handler(client, python_path, entry_path, vault, config=None):
    args = _arguments(client, python_path, entry_path, vault)
    if config is not None:
        args.extend(['--agent-config', str(config)])
    # Claude's Windows shell form defaults to Git Bash. Exec form preserves paths literally.
    if client == 'claude':
        return {'type': 'command', 'command': args[0], 'args': args[1:], 'timeout': 15}
    command = subprocess.list2cmdline(args) if os.name == 'nt' else shlex.join(args)
    return {'type': 'command', 'command': command, 'timeout': 15}


def hook_group(handler, client, event):
    item = dict(handler)
    if client == 'codex' and event != 'Stop':
        item['additionalContextLimit'] = 8000
    group = {'hooks': [item]}
    if event == 'SessionStart':
        group['matcher'] = 'startup|resume|clear|compact'
    return group


def _installed(item, handler):
    """An installer-supplied settings path must not create a second capture hook."""
    if item.get('type', 'command') != 'command':
        return False
    command, args = item.get('command'), item.get('args')
    if command == handler['command']:
        return (args == handler.get('args') or
                ('args' in handler and isinstance(args, list) and
                 args[:-1] == handler['args'] + ['--agent-config']))
    return ('args' not in handler and args is None and isinstance(command, str) and
            command.startswith(handler['command'] + ' --agent-config '))


def _configured_hooks(registration, python_path, entry_path, config):
    """Use the installer's conflict checks when adding workspaces after first login."""
    from obsidian_agent.new_pc_clients import _HOOKS, _hooks, _local, _merge

    config = _local(Path(config))
    if not config.is_file():
        raise ValueError('Missing installer profile')
    planned = {}
    for client in registration['clients']:
        path = _local(Path(registration['project_root']) / _HOOKS[client])
        handler = hook_handler(client, python_path, entry_path, registration['vault_root'], config)
        if os.name == 'nt' and client == 'codex' and any(c in handler['command'] for c in "&|<>^%;$\x60'"):
            raise ValueError('Unsupported shell path')
        if path.exists():
            info = path.stat()
            if not path.is_file() or info.st_nlink != 1 or info.st_size > 8 * 1024**2:
                raise ValueError('Invalid settings file')
            # Check both clients before writing either. Recheck during each guarded write.
            _hooks(path.read_bytes(), client, handler)
        planned[client] = (path, handler)
    for client, (path, handler) in planned.items():
        _merge(path, config.parent / 'client-backups', lambda raw: _hooks(raw, client, handler))
    return dict(installed_clients=list(planned), verified_clients=[],
                settings_paths=[str(path) for path, _ in planned.values()])


def install_project_hooks(registration, python_path, entry_path, *, config=None):
    if registration.get('project_root') is None:
        raise ValueError('Chat-only projects use project instructions, not Code hooks')
    if config is not None:
        return _configured_hooks(registration, python_path, entry_path, config)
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
        args = _arguments(client, python_path, entry_path, registration['vault_root'])
        old_shell_commands = {subprocess.list2cmdline(args), shlex.join(args)}
        handler = hook_handler(client, python_path, entry_path, registration['vault_root'])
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
            if any(_installed(item, handler) for group in entries for item in group.get('hooks', [])):
                continue
            entries.append(hook_group(handler, client, event))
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
