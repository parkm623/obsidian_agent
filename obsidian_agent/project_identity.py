"""Opt-in project identity shared by local hooks, MCP clients and the CLI."""
import re
from pathlib import Path

from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import checked, read_json


def auto_save_enabled(registration):
    """Legacy projects inherit both features. A stopped project permits neither."""
    return registration.get('enabled') is True and registration.get('auto_save', True) is True


def auto_context_enabled(registration):
    return registration.get('enabled') is True and registration.get('auto_context', True) is True


def require_auto_save(store):
    """Check again inside the write lock, even for previously authorized sessions."""
    if not auto_save_enabled(store.registry.get(store.project_id)):
        raise ValueError('Project recording is stopped or automatic saving is disabled')


def valid_service(service):
    return isinstance(service, str) and bool(re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', service))


def within_workspace(root, path):
    """Include ordinary subdirectories, but never inherit a parent repository's opt-in."""
    if not path.is_relative_to(root) or not checked(root, path).is_dir():
        return False
    while path != root:
        if (path / '.git').exists():
            return False
        path = path.parent
    return True


def _workspace(rows, cwd, service, *, check_client):
    if not isinstance(cwd, (str, Path)) or not str(cwd).strip():
        return None
    path = Path(cwd)
    # Reject remote paths, lexical escapes and links before trusting a match.
    if (not path.is_absolute() or '..' in path.parts or str(cwd).startswith(('\\\\', '//'))
            or any(ord(c) < 32 for c in str(cwd))):
        return None
    matches = [row for row in rows if row.get('project_root')
               and path.is_relative_to(Path(row['project_root']))]
    if len(matches) != 1 or (check_client and service not in matches[0]['clients']):
        return None
    root = Path(matches[0]['project_root'])
    return matches[0]['project_id'] if within_workspace(root, path) else None


def relay_sources(rows):
    """Per-turn bindings stay separate from opt-in overnight collection."""
    return {row['project_id']: row.get('relay_sources', {}) for row in rows}


def resolve_project(vault, service, *, cwd=None, source_project=None, project_id=None, client_root=None):
    """Require all supplied signals to resolve uniquely to the same active project.

    An Obsidian ID can constrain a lookup but never supplies missing identity.
    Conversation titles, an MCP server working directory, and the last project
    used in another chat are deliberately not evidence.
    """
    if not valid_service(service):
        return None
    registry = ProjectRegistry(vault)
    try:
        rows = registry.list()
        ids = []
        for folder in (cwd, client_root):
            if folder is not None:
                # A native binding can authorize a non-hook client. A directory
                # alone is evidence only for the clients opted into this root.
                match = _workspace(rows, folder, service, check_client=source_project is None)
                if match is None:
                    return None
                ids.append(match)
        if source_project is not None:
            from obsidian_agent.daily_chat import policy_path
            if (not isinstance(source_project, str) or not source_project.strip()
                    or len(source_project) > 512):
                return None
            path = policy_path(registry.vault)
            sources = read_json(path)['sources'] if path.is_file() else relay_sources(rows)
            matches = [pid for pid, services in sources.items() if services.get(service) == source_project]
            if len(matches) != 1:
                return None
            ids.append(matches[0])
        if not ids or len(set(ids)) != 1 or (project_id is not None and project_id != ids[0]):
            return None
        matches = [row for row in rows if row['project_id'] == ids[0]]
        if len(matches) != 1 or matches[0].get('enabled') is not True:
            return None
        return matches[0]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        # Invalid paths, broken settings and inaccessible origins never broaden scope.
        return None
