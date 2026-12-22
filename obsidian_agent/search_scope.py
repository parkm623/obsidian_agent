"""Resolve a single user-selected scope without following linked-note aliases."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from obsidian_agent.conversation_access import read_source_page, source_snapshot, source_summary
from obsidian_agent.display_numbers import assign_numbers
from obsidian_agent.project_identity import auto_context_enabled
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.project_groups import ProjectGroups, chat_reference
from obsidian_agent.record_io import digest, encoded


def _projects(groups, group):
    ids = {member['project_id'] for member in group['members']}
    return {p['project_id']: p for p in groups.registry.list() if p['project_id'] in ids}


def _check_current(groups, group, projects, group_id, project_id=None):
    # Verification of large raw archives can take time. Don't hold the capture
    # lock during reads, but discard a result if the scope changed meanwhile.
    current = groups.resolve(group_id, project_id)
    if current['revision'] != group['revision'] or _projects(groups, current) != projects:
        raise ValueError('Group or project changed during the read. List the group again')


def _sources(vault, member, source_id=None):
    """Return only eligible sources. A missing selection never means all chats."""
    pid = member['project_id']
    pins = {ref['source_conversation_id']: ref for ref in member.get('chat_refs', [])}
    selected = member['mode'] == 'selected'
    ids = pins.keys() if selected else None
    if source_id is not None:
        if selected and source_id not in pins:
            raise ValueError('Chat is outside the selected scope')
        ids = [source_id]
    classification, chats = source_snapshot(vault, pid, ids)
    warnings = []
    if selected:
        for cid in ids:
            if cid not in chats or chat_reference(chats[cid]) != pins[cid]:
                chats.pop(cid, None)
                warnings.append(dict(project_id=pid, source_conversation_id=cid,
                                     status='source_reselection_required'))
    return classification, chats, warnings


@dataclass
class GroupScope:
    vault: Path
    group: dict
    projects: dict
    warnings: list = field(default_factory=list)

    def sources(self, *, exclude_project_id=None, automatic=False):
        for member in self.group['members']:
            pid = member['project_id']
            if pid == exclude_project_id:
                continue
            project = self.projects.get(pid)
            if not project or not project['enabled']:
                status = 'project_stopped' if project else 'project_missing'
                self.warnings.append(dict(project_id=pid, status=status))
                continue
            if automatic and not auto_context_enabled(project):
                continue
            classification, chats, skipped = _sources(self.vault, member)
            self.warnings.extend(skipped)
            for chat in chats.values():
                yield project, chat, classification

    def source(self, project_id, source_id):
        member = next((m for m in self.group['members'] if m['project_id'] == project_id), None)
        if not member or not self.projects.get(project_id, {}).get('enabled'):
            raise ValueError('Select an active project in this group')
        if not isinstance(source_id, str) or not source_id:
            raise ValueError('Select a source chat from this group')
        classification, chats, _ = _sources(self.vault, member, source_id)
        if source_id not in chats:
            raise ValueError('Chat unavailable in this scope. Review the group selection')
        return chats[source_id], classification

    def source_key(self, project_id, chat):
        # Message corrections can retain their old logical positions.
        return [self.group['group_id'], self.group['revision'], project_id, self.projects[project_id]['revision'],
                chat.entry['conversation_id'], [r['receipt_sha256'] for r in chat.sources]]


@contextmanager
def group_read(vault, group_id=None, project_id=None):
    """Validate the selected group on entry and before releasing any results."""
    groups = ProjectGroups(vault)
    group = groups.resolve(group_id, project_id)
    projects = _projects(groups, group)
    yield GroupScope(groups.vault, group, projects)
    _check_current(groups, group, projects, group_id, project_id)


def list_group_conversations(vault, group_id=None, project_id=None):
    with group_read(vault, group_id, project_id) as scope:
        registrations = ProjectRegistry(vault).list()
        conversations = [dict(project_id=p['project_id'], project_name=p['project_name'], **source_summary(chat))
                         for p, chat, _ in scope.sources()]
        # Allocate from the allowed subset only. Never enumerate other chats to fill number gaps.
        if conversations:
            selected = {}
            for chat in conversations:
                selected.setdefault(chat['project_id'], []).append(chat)
            projects, numbers = assign_numbers(vault, registrations, selected)
            for chat in conversations:
                pid = chat['project_id']
                chat.update(project_number=projects[pid], chat_number=numbers[pid][chat['source_conversation_id']])
        conversations.sort(key=lambda chat: chat['last_received_at'], reverse=True)
        return dict(group_id=scope.group['group_id'], revision=scope.group['revision'],
                    conversations=conversations, warnings=scope.warnings)


def _cursor(scope, position):
    return digest(encoded([scope, position])) + ':' + position


def read_group_conversation(vault, group_id, project_id, source_conversation_id, cursor=None, max_chars=12000):
    with group_read(vault, group_id) as scope:
        chat, classification = scope.source(project_id, source_conversation_id)
        key = scope.source_key(project_id, chat)
        position = None
        if cursor is not None:
            if not isinstance(cursor, str):
                raise ValueError('Invalid group cursor')
            position = cursor.partition(':')[2]
            if cursor != _cursor(key, position):
                raise ValueError('Cursor does not match the current group, project and chat')
        page = read_source_page(chat, classification, position, max_chars)
        if page['next_cursor']:
            page['next_cursor'] = _cursor(key, page['next_cursor'])
        return dict(group_id=group_id, revision=scope.group['revision'], project_id=project_id,
                    source_conversation_id=source_conversation_id, **page)
