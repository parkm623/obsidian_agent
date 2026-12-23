"""Device-local configuration for the workspaces and clients confirmed in the wizard."""
from collections import defaultdict
import errno
from itertools import islice
import json
import os
from pathlib import Path
import stat
import tempfile
import tomllib

from obsidian_agent.client_setup import generate_client_configs
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import checked, encoded, guarded_atomic
from obsidian_agent.record_setup import hook_group, hook_handler


_HOOKS = {'codex': '.codex/hooks.json', 'claude': '.claude/settings.local.json'}


class _Conflict(ValueError):
    """An existing client binding or concurrent edit needs manual review."""


def client_targets(home: Path) -> dict[str, Path]:
    """Prefer an existing configuration, including the newer Windows Store layout."""
    appdata = home / 'AppData'
    locations = (appdata / 'Local/Claude-Data/claude_pzs8sxrjxfjjc',
                 appdata / 'Roaming/Claude',
                 appdata / 'Local/Packages/Claude_pzs8sxrjxfjjc/LocalCache/Roaming/Claude')
    paths = [base / 'claude_desktop_config.json' for base in locations]
    path = next((p for p in paths if p.is_file()), None)
    if path is None:
        path = next((p for p in paths if p.parent.is_dir()), paths[0])
    return {'codex': home / '.codex/config.toml', 'claude': path}


def _local(path):
    if not path.is_absolute() or path.drive.startswith('\\') or '..' in path.parts:
        raise ValueError('A local absolute path is required')
    checked(path.anchor, path)
    # Python 3.11 lacks Path.is_junction().
    for parent in (path, *path.parents):
        if parent.exists() and getattr(parent.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('Do not configure clients through reparse points')
    return path


def _children(path, limit):
    try:
        if _local(path).is_dir():
            with os.scandir(path) as entries:
                for entry in islice(entries, limit):
                    if not entry.name.startswith('.') and entry.is_dir(follow_symlinks=False):
                        yield Path(entry.path)
    except (OSError, ValueError):
        return


def discover_roots(projects: dict, home: Path) -> dict[str, Path]:
    """Suggest only unique matches. Never use a cloud-supplied string as a path."""
    names = defaultdict(set)
    for pid, row in projects.items():
        if row.get('enabled') and row['clients'] and set(row['clients']) <= _HOOKS.keys():
            names[row['project_name'].casefold()].add(pid)
    if not names:
        return {}
    bases = {home, home / 'Desktop', home / 'Documents'}
    # Cover Desktop/<user>/Dev/github without walking arbitrary directory trees.
    bases.update(_children(home / 'Desktop', 32))
    parents = {home, home / 'Desktop', home / 'Documents', home / 'source/repos'}
    parents.update(base / suffix for base in bases for suffix in ('GitHub', 'Dev/github', 'Projects', 'Code'))
    matches = defaultdict(set)
    for parent in parents:
        for candidate in _children(parent, 512):
            name = candidate.name.casefold()
            ids = set(names.get(name, ()))
            alias = name == 'obsidian_agent' and 'obsidian-agent-pilot' in names
            if not (ids or alias):
                continue
            try:
                _local(candidate)
                if not any((candidate / f).exists() for f in ('.git', 'pyproject.toml', 'package.json')):
                    continue
                if alias and all((candidate / f).is_file() for f in
                                 ('server.py', 'pilot_hook.py', 'obsidian_agent/project_registry.py')):
                    ids.update(names['obsidian-agent-pilot'])
            except (OSError, ValueError):
                continue
            for pid in ids:
                matches[pid].add(candidate)
    return {pid: path for pid, paths in matches.items() if len(paths) == 1 for path in paths
            if not any(path in other for p, other in matches.items() if p != pid)}


def _json(raw):
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError('Duplicate client setting')
        return data

    data = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique) if raw is not None else {}
    if not isinstance(data, dict):
        raise ValueError('Expected a settings object')
    return data


def _server(raw, client, snippets, vault):
    codex = client == 'codex'
    data = tomllib.loads((raw or b'').decode('utf-8-sig')) if codex else _json(raw)
    key = 'mcp_servers' if codex else 'mcpServers'
    servers = data.setdefault(key, {})
    if not isinstance(servers, dict):
        raise ValueError('Invalid MCP configuration')
    desired = json.loads(snippets['claude_desktop'])['mcpServers']['obsidian_agent']
    desired['env']['OBSIDIAN_VAULT_PATH'] = str(vault)
    if 'obsidian_agent' in servers:
        if servers['obsidian_agent'] != desired:
            raise _Conflict('An existing server points elsewhere')
        return raw
    servers['obsidian_agent'] = desired
    if not codex:
        return encoded(data)
    # Append and reparse. Never rewrite unrelated settings or remove TOML comments.
    line = f'OBSIDIAN_VAULT_PATH = {json.dumps(str(vault), ensure_ascii=False)}\n'
    output = (raw + b'\n' if raw else b'') + (snippets['codex'] + line).encode()
    parsed = tomllib.loads(output.decode('utf-8-sig'))
    if parsed[key]['obsidian_agent'] != desired:
        raise ValueError('Unexpected merged TOML')
    return output


def _hooks(raw, client, handler):
    data = _json(raw)
    hooks = data.setdefault('hooks', {})
    if not isinstance(hooks, dict):
        raise ValueError('Invalid hook configuration')
    changed = False
    for event in ('SessionStart', 'UserPromptSubmit', 'Stop'):
        groups = hooks.setdefault(event, [])
        if not isinstance(groups, list):
            raise ValueError('Invalid event list')
        wanted = hook_group(handler, client, event)
        found = False
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get('hooks'), list):
                raise ValueError('Invalid hook group')
            for old in group['hooks']:
                if not isinstance(old, dict):
                    raise ValueError('Invalid hook')
                command = str((old.get('command'), old.get('args'))).casefold()
                if not any(h in command for h in ('pilot_hook.py', 'obsidian_agent.hook_pilot')):
                    continue
                if (found or old != wanted['hooks'][0] or
                        group.get('matcher') != wanted.get('matcher')):
                    raise _Conflict('A prior capture command is already installed')
                found = True
        if not found:
            groups.append(wanted)
            changed = True
    return encoded(data) if changed else raw


def _merge(path, backup_dir, render):
    _local(path)
    if path.exists():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 8 * 1024**2:
            raise ValueError('Invalid settings file')
        original = path.read_bytes()
    else:
        original = None
    updated = render(original)
    if updated == original:
        return None
    _local(backup_dir)
    try:
        return guarded_atomic(_local(path), updated, original, backup_dir, preserve_suffix=True)
    except ValueError as exc:
        if original is None or getattr(exc.__cause__, 'errno', None) != errno.EXDEV:
            raise _Conflict('Client settings changed while installing') from exc
    # The project can be on D: while the device profile is on C:. Keep the
    # displaced file on its own volume, outside version control, for atomic rename.
    local = Path(tempfile.mkdtemp(prefix='.obsidian-agent-backup-', dir=_local(path.parent)))
    (local / '.gitignore').write_bytes(b'*\n')
    try:
        return guarded_atomic(_local(path), updated, original, _local(local), preserve_suffix=True)
    except ValueError as exc:
        raise _Conflict('Client settings changed while installing') from exc


def install_clients(vault: Path, config: Path, targets: dict[str, Path], *,
                    python: Path, app: Path, hooks: bool) -> dict:
    """Report per-file failures without rolling back a successful vault restore."""
    result = dict(installed=[], hooks={}, errors={}, backups={})
    backup_dir = config.parent / 'client-backups'

    def apply(key, path, render):
        try:
            backup = _merge(path, backup_dir, render)
            if backup:
                result['backups'][key] = str(backup)
            return True
        except _Conflict:
            result['errors'][key] = 'conflict'
        except OSError:
            result['errors'][key] = 'io'
        except (ValueError, TypeError, RecursionError, OverflowError):
            result['errors'][key] = 'invalid'
        return False

    if not targets:
        return result
    server = app / 'server.py'
    if not all(p.is_absolute() and p.is_file() for p in (config, python, server)):
        result['errors'].update(dict.fromkeys(targets, 'invalid'))
        return result
    snippets = generate_client_configs(python, server, config)
    for client, path in targets.items():
        if client not in _HOOKS or path.is_relative_to(vault):
            result['errors'][client] = 'invalid'
        elif apply(client, path, lambda raw: _server(raw, client, snippets, vault)):
            result['installed'].append(client)
    if not hooks or not result['installed']:
        return result
    entry = app / 'pilot_hook.py'
    for row in ProjectRegistry(vault).list():
        if not row.get('project_root') or row.get('enabled') is not True:
            continue
        root = Path(row['project_root'])
        pid = row['project_id']
        for client in result['installed']:
            if client not in row['clients']:
                continue
            key = f'hook:{pid}:{client}'
            if (not entry.is_file() or not root.is_absolute() or not root.is_dir()
                    or root.is_relative_to(vault) or vault.is_relative_to(root)):
                result['errors'][key] = 'invalid'
                continue
            handler = hook_handler(client, python, entry, vault, config)
            # On Windows only Codex uses a shell string. Quoting for the C runtime
            # does not prevent expansion of cmd.exe or PowerShell metacharacters.
            if os.name == 'nt' and client == 'codex' and any(c in handler['command'] for c in "&|<>^%;$\x60'"):
                result['errors'][key] = 'invalid'
                continue
            if apply(key, root / _HOOKS[client], lambda raw: _hooks(raw, client, handler)):
                result['hooks'].setdefault(pid, []).append(client)
    return result
