"""User-selected search scopes. No project registration, capture or backup side effects."""
import re
import uuid

from obsidian_agent.conversation_access import source_snapshot
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import atomic, checked, digest, encoded, read_json, recording_lock


def _name(value):
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 120
            or value.strip() in ('.', '..') or re.search(r'[/\\\x00-\x1f]', value)):
        raise ValueError('Provide a group name of 1 to 120 characters without path separators')
    return value.strip()


def _selection(ids):
    if (not isinstance(ids, list) or not ids
            or not all(isinstance(cid, str) and re.fullmatch('[0-9a-f]{64}', cid) for cid in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError('Select distinct source_conversation_ids from this project')
    return ids


def chat_reference(chat):
    """Pin the source sessions, not the title, note path or the set of messages.

    A late URL can merge two previously separate chats while retaining one ID.
    A new turn in the same session must remain visible, but such a merge must
    require a fresh selection.
    """
    sessions = {(r['source']['client'], r['source']['session_id']) for r in chat.sources}
    return dict(source_conversation_id=chat.entry['conversation_id'],
                anchor_record_id=chat.sources[0]['record_id'],
                session_hash=digest(encoded(sorted(sessions))))


def _revision(group):
    return digest(encoded({k: v for k, v in group.items() if k != 'revision'}))


def _valid_id(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', value)


def _valid_ref(ref):
    return (isinstance(ref, dict) and set(ref) == {'source_conversation_id', 'anchor_record_id', 'session_hash'}
            and isinstance(ref['anchor_record_id'], str) and re.fullmatch(r'(?:[0-9a-f]{32}){1,2}', ref['anchor_record_id'])
            and isinstance(ref['session_hash'], str) and re.fullmatch('[0-9a-f]{64}', ref['session_hash']))


def _validate(data):
    """Reject an invalid saved scope instead of interpreting it as a wider one."""
    if (not isinstance(data, dict) or set(data) != {'schema', 'groups', 'defaults'}
            or type(data['schema']) is not int or data['schema'] != 1
            or not isinstance(data.get('groups'), list) or not isinstance(data.get('defaults'), dict)):
        raise ValueError('Invalid project group registry')
    projects = {}
    names = set()
    for group in data['groups']:
        if (not isinstance(group, dict) or set(group) != {'group_id', 'name', 'version', 'members', 'revision'}
                or group['revision'] != _revision(group) or not _valid_id(group['group_id'])
                or group['group_id'] in projects or not isinstance(group['members'], list)
                or type(group['version']) is not int or group['version'] < 1 or _name(group['name']) != group['name']):
            raise ValueError('Invalid project group or revision')
        name = group['name'].casefold()
        if name in names:
            raise ValueError('Duplicate group name')
        names.add(name)
        pids = projects[group['group_id']] = set()
        for member in group['members']:
            if (not isinstance(member, dict) or not _valid_id(member.get('project_id'))
                    or member['project_id'] in pids or member.get('mode') not in ('all', 'selected')
                    or set(member) - {'project_id', 'mode', 'chat_refs'}):
                raise ValueError('Invalid or duplicate project group member')
            pids.add(member['project_id'])
            if member['mode'] == 'selected':
                refs = member.get('chat_refs')
                if not isinstance(refs, list) or not all(_valid_ref(ref) for ref in refs):
                    raise ValueError('Invalid saved chat selection')
                _selection([ref.get('source_conversation_id') for ref in refs])
            elif 'chat_refs' in member:
                raise ValueError('Whole project cannot have selected chats')
    for pid, gid in data['defaults'].items():
        if not isinstance(gid, str) or pid not in projects.get(gid, ()):
            raise ValueError('Invalid default search group')


def check_settings(groups, expected, registrations):
    """Call under the recording lock after any slow, read-only preparation."""
    if groups._load() != expected or groups.registry.list() != registrations:
        raise ValueError('Settings or project registrations changed. Preview again')


def commit_settings(groups, expected, updated, registrations):
    with recording_lock(groups.vault):
        check_settings(groups, expected, registrations)
        groups._save(updated)
        return updated


def _find(data, group_id):
    for group in data['groups']:
        if group['group_id'] == group_id:
            return group
    raise ValueError('Unknown project group')


def _member(group, project_id):
    return next((m for m in group['members'] if m['project_id'] == project_id), None)


def _check_reused_ids(old, new):
    """A bulk edit may echo a stale ID while changing a different member."""
    existing = {ref['source_conversation_id']: ref for ref in old.get('chat_refs', [])}
    for ref in new.get('chat_refs', []):
        previous = existing.get(ref['source_conversation_id'])
        if previous and previous != ref:
            raise ValueError('Source identity changed. Remove this chat and review it before selecting it again')
    return existing.keys()


class ProjectGroups:
    def __init__(self, vault):
        self.registry = ProjectRegistry(vault)
        self.vault = self.registry.vault
        self.path = self.vault / '.obsidian_agent/project-groups.json'

    def _load(self):
        path = checked(self.vault, self.path)
        if not path.exists():
            return dict(schema=1, groups=[], defaults={})
        data = read_json(path)
        _validate(data)
        return data

    def _save(self, data):
        _validate(data)
        atomic(checked(self.vault, self.path), encoded(data))

    def _active(self, project_id):
        if not self.registry.get(project_id)['enabled']:
            raise ValueError('Project recording is stopped')

    def _prepare(self, item):
        if not isinstance(item, dict) or set(item) - {'project_id', 'mode', 'source_conversation_ids'}:
            raise ValueError('Expected project_id, mode and optional source_conversation_ids')
        pid, mode = item.get('project_id'), item.get('mode')
        self._active(pid)
        if mode == 'all' and 'source_conversation_ids' not in item:
            return dict(project_id=pid, mode=mode)
        if mode != 'selected':
            raise ValueError('Use all without a chat list or selected with explicit source IDs')
        ids = _selection(item.get('source_conversation_ids'))
        _, chats = source_snapshot(self.vault, pid, ids)
        if len(chats) != len(ids):
            raise ValueError('Source chat not found in selected project')
        return dict(project_id=pid, mode=mode, chat_refs=[chat_reference(chats[cid]) for cid in ids])

    def _prepare_members(self, items):
        if not isinstance(items, list):
            raise ValueError('Expected a list of members')
        return [self._prepare(item) for item in items]

    def _confirm_active(self, members):
        # Keep the expensive receipt verification outside the capture lock.
        # Recheck activation under the lock just before committing new members.
        active = {p['project_id'] for p in self.registry.list() if p['enabled']}
        if any(m['project_id'] not in active for m in members):
            raise ValueError('Select an active recording project')

    def _describe(self, data, group):
        registered = {p['project_id']: p for p in self.registry.list()}
        members = []
        for item in group['members']:
            pid = item['project_id']
            project = registered.get(pid, {})
            member = dict(project_id=pid, mode=item['mode'], project_name=project.get('project_name'),
                          enabled=project.get('enabled', False), is_default=data['defaults'].get(pid) == group['group_id'])
            if item['mode'] == 'selected':
                member['source_conversation_ids'] = [ref['source_conversation_id'] for ref in item['chat_refs']]
            members.append(member)
        return dict(group_id=group['group_id'], name=group['name'], revision=group['revision'], members=members)

    def list(self, project_id=None):
        data = self._load()
        if project_id is not None:
            self.registry.get(project_id)
        return [dict(group_id=g['group_id'], name=g['name'], revision=g['revision'],
                     project_count=len(g['members']), is_default=data['defaults'].get(project_id) == g['group_id'])
                for g in data['groups'] if project_id is None or _member(g, project_id)]

    def get(self, group_id):
        data = self._load()
        return self._describe(data, _find(data, group_id))

    def resolve(self, group_id=None, project_id=None):
        """Return internal pins for one explicit group or a project's chosen default."""
        if (group_id is None) == (project_id is None):
            raise ValueError('Specify either group_id or project_id for its default')
        data = self._load()
        if project_id is not None:
            self._active(project_id)
            group_id = data['defaults'].get(project_id)
            if group_id is None:
                raise ValueError('No default search group selected')
        return _find(data, group_id)

    def create(self, name, members=None):
        group = dict(group_id=str(uuid.uuid4()), name=_name(name), version=1,
                     members=self._prepare_members([] if members is None else members))
        with recording_lock(self.vault):
            data = self._load()
            self._confirm_active(group['members'])
            group['revision'] = _revision(group)
            data['groups'].append(group)
            self._save(data)
            return self._describe(data, group)

    def _change(self, group_id, expected_revision, edit):
        with recording_lock(self.vault):
            data = self._load()
            group = _find(data, group_id)
            if group['revision'] != expected_revision:
                raise ValueError('Stale group revision. Read the current group first')
            if edit is None:
                data['groups'].remove(group)
            else:
                edit(group)
                if _revision(group) == expected_revision:
                    return self._describe(data, group)
                group['version'] += 1
                group['revision'] = _revision(group)
            data['defaults'] = {pid: gid for pid, gid in data['defaults'].items()
                                if gid != group_id or (edit is not None and _member(group, pid))}
            self._save(data)
            if edit is None:
                return dict(group_id=group_id, deleted=True)
            return self._describe(data, group)

    def update(self, group_id, expected_revision, name=None, members=None):
        if name is None and members is None:
            raise ValueError('Supply a name or a replacement member list')
        prepared = self._prepare_members(members) if members is not None else None

        def replace(group):
            if name is not None:
                group['name'] = _name(name)
            if prepared is not None:
                self._confirm_active(prepared)
                previous = {m['project_id']: m for m in group['members']}
                for item in prepared:
                    _check_reused_ids(previous.get(item['project_id'], {}), item)
                group['members'] = prepared

        return self._change(group_id, expected_revision, replace)

    def delete(self, group_id, expected_revision):
        return self._change(group_id, expected_revision, None)

    def add_member(self, group_id, project_id, mode, expected_revision, source_conversation_ids=None):
        item = dict(project_id=project_id, mode=mode)
        if source_conversation_ids is not None:
            item['source_conversation_ids'] = source_conversation_ids
        new = self._prepare(item)

        def add(group):
            self._confirm_active([new])
            old = _member(group, project_id)
            if not old:
                group['members'].append(new)
            elif old['mode'] != mode:
                raise ValueError('Changing selection mode requires an explicit replacement member list')
            elif mode == 'selected':
                existing = _check_reused_ids(old, new)
                old['chat_refs'].extend(ref for ref in new['chat_refs'] if ref['source_conversation_id'] not in existing)

        return self._change(group_id, expected_revision, add)

    def remove_member(self, group_id, project_id, expected_revision, source_conversation_ids=None):
        def remove(group):
            member = _member(group, project_id)
            if not member:
                raise ValueError('Project is not a group member')
            if source_conversation_ids is not None:
                ids = set(_selection(source_conversation_ids))
                refs = member.get('chat_refs', [])
                if not ids.issubset(ref['source_conversation_id'] for ref in refs):
                    raise ValueError('Remove only explicitly selected chats')
                member['chat_refs'] = [r for r in refs if r['source_conversation_id'] not in ids]
                if member['chat_refs']:
                    return
            group['members'].remove(member)

        return self._change(group_id, expected_revision, remove)

    def set_default(self, project_id, group_id):
        with recording_lock(self.vault):
            data = self._load()
            self.registry.get(project_id)
            if group_id is None:
                data['defaults'].pop(project_id, None)
            else:
                self._active(project_id)
                if not _member(_find(data, group_id), project_id):
                    raise ValueError('Select a group that contains this project')
                data['defaults'][project_id] = group_id
            self._save(data)
            return dict(project_id=project_id, group_id=group_id)
