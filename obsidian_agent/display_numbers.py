"""Append-only display numbers. Group membership still uses full project and source IDs."""
import re
from pathlib import Path

from obsidian_agent.conversation_access import list_source_conversations
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import atomic, checked, digest, encoded, read_json, recording_lock


_PROJECT = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
_CHAT = re.compile(r'[a-f0-9]{64}')


def _path(vault):
    return checked(vault, Path(vault) / '.obsidian_agent/display-numbers.json')


def _valid_map(numbers, pattern):
    return (isinstance(numbers, dict)
            and all(pattern.fullmatch(key) and type(value) is int for key, value in numbers.items())
            and set(numbers.values()) == set(range(1, len(numbers) + 1)))


def read_numbers(vault):
    """Read a complete snapshot without assigning numbers, including reserved IDs."""
    try:
        data = read_json(_path(vault))
    except FileNotFoundError:
        return {}, {}
    return validate_numbers(data)


def validate_numbers(data):
    """Validate both local registries and a registry embedded in a settings backup."""
    if (not isinstance(data, dict) or set(data) != {'schema', 'projects', 'chats', 'sha256'}
            or type(data['schema']) is not int or data['schema'] != 1):
        raise ValueError('Invalid display number registry')
    projects, chats = data['projects'], data['chats']
    if (not _valid_map(projects, _PROJECT) or not isinstance(chats, dict) or chats.keys() != projects.keys()
            or not all(_valid_map(mapping, _CHAT) for mapping in chats.values())
            or digest(encoded([projects, chats])) != data['sha256']):
        raise ValueError('Invalid display number mapping')
    return projects, chats


def number_registry(projects, chats):
    data = dict(schema=1, projects=projects, chats=chats, sha256=digest(encoded([projects, chats])))
    validate_numbers(data)
    return data


def _source_order(rows):
    """First assignment follows the original service/recency list, including stable ties."""
    if (not isinstance(rows, list) or any(
            not isinstance(r, dict) or not isinstance(r.get('source_conversation_id'), str)
            or not _CHAT.fullmatch(r['source_conversation_id'])
            or not isinstance(r.get('last_received_at'), str) or not isinstance(r.get('service'), str)
            for r in rows)):
        raise ValueError('Expected original chat summaries')
    ordered = sorted(rows, key=lambda row: row['last_received_at'], reverse=True)
    priority = {'Claude': 0, 'Codex': 1}
    ordered.sort(key=lambda row: (priority.get(row['service'], 2), row['service'].casefold()))
    ids = [r['source_conversation_id'] for r in ordered]
    if len(set(ids)) != len(ids):
        raise ValueError('Duplicate source chat')
    return ids


def assign_numbers(vault, registrations, sources_by_project):
    """Assign project numbers in registry order, and chat numbers only for requested projects.

    Never prune old IDs. Removed or merged chats keep their slots even if they disappear
    from a later catalog. Scanning and sorting chats precedes the short recording lock.
    """
    registry = ProjectRegistry(vault)
    if not isinstance(registrations, list) or not all(isinstance(row, dict) for row in registrations):
        raise ValueError('Expected project registrations')
    pids = [row.get('project_id') for row in registrations]
    if (any(not isinstance(pid, str) or not _PROJECT.fullmatch(pid) for pid in pids)
            or len(set(pids)) != len(pids) or not isinstance(sources_by_project, dict)
            or not sources_by_project.keys() <= set(pids)):
        raise ValueError('Expected unique registered project IDs')
    ordered = {pid: _source_order(rows) for pid, rows in sources_by_project.items()}
    # An atomically published, append-only snapshot already containing every ID
    # can be served in a read-only vault. Only new assignments need a writer.
    projects, chats = read_numbers(registry.vault)
    if all(pid in projects for pid in pids) and all(set(ids) <= chats[pid].keys() for pid, ids in ordered.items()):
        if registry.list() != registrations:
            raise ValueError('Project registrations changed. Refresh the list')
        return projects, chats
    with recording_lock(registry.vault):
        if registry.list() != registrations:
            raise ValueError('Project registrations changed. Refresh the list')
        projects, chats = read_numbers(registry.vault)
        changed = False
        for pid in pids:
            if pid not in projects:
                projects[pid] = len(projects) + 1
                chats[pid] = {}
                changed = True
            for cid in ordered.get(pid, ()):
                if cid not in chats[pid]:
                    chats[pid][cid] = len(chats[pid]) + 1
                    changed = True
        if changed:
            data = number_registry(projects, chats)
            atomic(_path(registry.vault), encoded(data))
        return projects, chats


def numbered_projects(vault):
    rows = ProjectRegistry(vault).list()
    projects, _ = assign_numbers(vault, rows, {})
    return [dict(row, project_number=projects[row['project_id']])
            for row in sorted(rows, key=lambda r: projects[r['project_id']])]


def numbered_sources(vault, project_id):
    registrations = ProjectRegistry(vault).list()
    rows = list_source_conversations(vault, project_id)
    projects, chats = assign_numbers(vault, registrations, {project_id: rows})
    numbers = chats[project_id]
    return [dict(row, project_number=projects[project_id], chat_number=numbers[row['source_conversation_id']])
            for row in sorted(rows, key=lambda r: numbers[r['source_conversation_id']])]
