"""Opt-in Obsidian group editor. A Markdown edit alone never changes scope."""
from copy import deepcopy
from html import escape, unescape
import re
import uuid

from obsidian_agent import group_picker
from obsidian_agent.conversation_access import source_snapshot, source_summary
from obsidian_agent.display_numbers import assign_numbers, read_numbers
from obsidian_agent.project_groups import (
    ProjectGroups, _check_reused_ids, _member, _name, _revision, _validate, chat_reference, check_settings,
)
from obsidian_agent.project_home import project_note_path
from obsidian_agent.record_io import checked, digest, encoded, guarded_atomic, matching_generated, read_json, recording_lock
from obsidian_agent.record_store import RecordStore


NOTE = '프로젝트 그룹/그룹 관리.md'
_HEADER = re.compile(r'<!-- obsidian-agent:groups v[12] ([a-f0-9]{64}) ([a-f0-9]{64}) -->\r?\n')
_END = '<!-- obsidian-agent:groups:end -->'
_NEW = '- 새 그룹 이름'
_ADD = '- 추가할 항목'
_HELP = """# 프로젝트 그룹

> [!tip] 그룹 편집
> 그룹 제목을 고치거나 프로젝트·채팅의 체크를 해제해 그룹에서 뺄 수 있습니다.
> 기본 그룹은 프로젝트마다 하나만 선택합니다. 변경할 때는 이전 기본값도 해제하세요.
> ‘추가할 항목’ 뒤에 프로젝트 ID와 ‘전체’ 또는 원본 채팅 ID들을 공백으로 구분해 적습니다.
> 편집 후 ‘그룹 노트 변경 사항을 미리 보여 줘’라고 요청하고 확인한 뒤 적용하세요.
> 링크는 노트를 만들 때 확인합니다. 대화를 이어 붙이거나 이동한 뒤에는 이 노트를 갱신하세요.
> 그룹에서 빼거나 그룹을 삭제해도 대화 원문과 백업은 유지됩니다."""


def _label(text):
    # Do not create links, tags, Markdown images or HTML from user-supplied titles.
    text = re.sub(r'[\x00-\x1f\x7f-\x9f\u2028\u2029]', ' ', text)
    return re.sub(r'[\[\]\x60*_|#~]', lambda m: f'&#{ord(m[0])};', escape(text, quote=False))


def _safe_label(text):
    # Obsidian also treats pairs of percent signs as inline comment delimiters.
    return _label(text).replace('%', '&#37;')


def _link(vault, area, path, label):
    if not path:
        return label
    path = checked(area, path)
    target = path.relative_to(vault).as_posix()
    if (path.suffix != '.md' or not path.is_file() or '.obsidian_agent' in path.parts
            or re.search(r'[|\[\]#^\r\n]', target)):
        return label
    return '[[' + target[:-3] + '|' + label + ']]'


def _chat_link(store, chat, note, files, title):
    if (not note or note.get('continuation_ids') or note.get('title') != chat.entry['title']
            or note.get('records') != [r['record_id'] for r in chat.sources]):
        return title
    relative = note['note_path']
    expected = files.get(relative, {}).get('generated')
    path = checked(store.area, store.vault / relative)
    if not expected or not path.is_file():
        return title
    try:
        body = path.read_bytes().decode('utf-8')
    except (UnicodeError, OSError):
        return title
    if not matching_generated(body, expected, at_start=True):
        return title
    return _link(store.vault, store.area, path, title)


def _labels(groups, settings, registrations, sources):
    """Read a selected project at most once. A linked note may contain excluded chats."""
    sources = dict(sources)
    registry = {p['project_id']: p for p in registrations}
    requests = {}
    whole = set()
    for group in settings['groups']:
        for member in group['members']:
            requests.setdefault(member['project_id'], []).extend(member.get('chat_refs', []))
            if member['mode'] == 'all':
                whole.add(member['project_id'])
    active = {pid for pid in requests if registry.get(pid, {}).get('enabled')}
    for pid in active:
        if requests[pid] and pid not in sources:
            ids = {r['source_conversation_id'] for r in requests[pid]}
            sources[pid] = source_snapshot(groups.vault, pid, ids)[1]
    projects, numbers = read_numbers(groups.vault)
    if any(pid not in projects or sources.get(pid, {}).keys() - numbers[pid].keys() for pid in active):
        summaries = {pid: [source_summary(c) for c in sources.get(pid, {}).values()] for pid in active}
        projects, numbers = assign_numbers(groups.vault, registrations, summaries)
    labels = {}
    for pid, refs in requests.items():
        project = registry.get(pid)
        name = _safe_label(project['project_name']) if project else pid
        if pid in projects:
            labels[pid, 'number'] = f' · 프로젝트 {projects[pid]}'
        if not project or not project['enabled']:
            labels[pid] = name + (' · 기록 중지' if project else ' · 미등록')
            continue
        store = RecordStore(groups.vault, pid)
        labels[pid] = name
        if pid in whole:
            labels[pid, 'all'] = _link(groups.vault, store.area, project_note_path(groups.vault, store.area), name)
        if not refs:
            continue
        chats = sources[pid]
        manifest = store._path('views.json')
        views = read_json(manifest) if manifest.exists() else {}
        notes = {item['conversation_id']: item for item in views.get('conversations', [])}
        files = {v['actual_path']: v for v in views.get('files', {}).values() if v.get('actual_path')}
        for ref in refs:
            cid = ref['source_conversation_id']
            chat = chats.get(cid)
            if not chat or ref != chat_reference(chat):
                continue
            entry = chat.entry
            # A fallback title can be the first line of a private message.
            title = '제목 미수집'
            if entry['title_origin'] == '원래 제목':
                title = _chat_link(store, chat, notes.get(cid), files, _safe_label(entry['title']))
            labels[pid, digest(encoded(ref))] = _safe_label(entry['service']) + ' · ' + title
            if cid in numbers.get(pid, {}):
                labels[pid, cid] = f'{projects[pid]}-{numbers[pid][cid]}'
    return labels


def _layout(settings, labels):
    """A fixed set of controls per saved ID. Labels never determine identity."""
    for line in _HELP.split('\n'):
        yield line, None
    for group in settings['groups']:
        gid = group['group_id']
        yield '', None
        yield '## ' + _label(group['name']), ('name', gid)
        yield '', None
        for member in group['members']:
            pid = member['project_id']
            name = labels.get((pid, member['mode']), labels.get(pid, pid))
            refs = member.get('chat_refs', [])
            mode = f'선택한 채팅 {len(refs)}개' if refs else '전체 채팅'
            number = labels.get((pid, 'number'), '')
            yield f'- [x] {name} · {mode}{number}', ('project', gid, pid)
            mark = 'x' if settings['defaults'].get(pid) == gid else ' '
            yield f'    - [{mark}] 기본 그룹', ('default', gid, pid)
            for ref in refs:
                cid = ref['source_conversation_id']
                label = labels.get((pid, digest(encoded(ref))), '조회 불가 · 상태 또는 선택 확인')
                number = labels.get((pid, cid), cid[:10])
                yield f'    - [x] {label} · {number}', ('chat', gid, pid, cid)
        yield _ADD, ('add', gid)
        yield '- [ ] 그룹 삭제', ('delete', gid)
    yield '', None
    yield '## 새 그룹 만들기', None
    yield '', None
    yield _NEW, ('new',)
    yield '', None


def _read(groups):
    path = checked(groups.vault, groups.vault / NOTE)
    if not path.exists():
        return None, None, None, None, '\n\n## 내 메모\n\n'
    raw = path.read_bytes()
    text = raw.decode('utf-8-sig')
    header = _HEADER.match(text)
    body, marker, memo = text.partition(_END)
    if not header or not marker or not body.endswith('\n'):
        raise ValueError('Unrecognized group note. Preserve or move the existing note first')
    return raw, header[1], header[2], body[header.end():].replace('\r\n', '\n'), memo


def _render(groups, settings, registrations, previous, memo, blocks, sources):
    labels = _labels(groups, settings, registrations, sources)
    body = '\n'.join(line for line, _ in _layout(settings, labels))
    body += group_picker.render(settings, blocks, _safe_label)
    # Older servers must not silently erase an unfamiliar picker on a routine refresh.
    version = 2 if blocks else 1
    header = f'<!-- obsidian-agent:groups v{version} {digest(encoded(settings))} {digest(body.encode())} -->'
    managed = header + '\n' + body + _END
    if previous and previous.partition(b'\n')[0].endswith(b'\r'):
        managed = managed.replace('\n', '\r\n')
    bom = b'\xef\xbb\xbf' if previous and previous.startswith(b'\xef\xbb\xbf') else b''
    return bom + (managed + memo).encode()


def _write(groups, expected, raw):
    path = checked(groups.vault, groups.vault / NOTE)
    if (path.read_bytes() if path.exists() else None) != expected:
        raise ValueError('Group note changed during the operation. Preview again')
    if raw != expected:
        backups = checked(groups.vault, groups.vault / '.obsidian_agent/group-note-backups')
        guarded_atomic(path, raw, expected, backups)


def refresh_group_note(vault, picker_project_ids=None):
    groups = ProjectGroups(vault)
    original, _, checksum, body, memo = _read(groups)
    if original is not None and digest(body.encode()) != checksum:
        raise ValueError('Unapplied group note edits. Preview or preserve them before refreshing')
    settings, registrations = groups._load(), groups.registry.list()
    if picker_project_ids is None:
        active = {p['project_id'] for p in registrations if p['enabled']}
        picker_project_ids = [pid for pid in group_picker.project_ids(body) if pid in active]
    blocks, sources = group_picker.build(groups, registrations, picker_project_ids, _safe_label)
    rendered = _render(groups, settings, registrations, original, memo, blocks, sources)
    with recording_lock(groups.vault):
        check_settings(groups, settings, registrations)
        _write(groups, original, rendered)
    return dict(note_path=NOTE, changed=original != rendered, group_count=len(settings['groups']),
                picker_project_ids=list(blocks), picker_chat_count=sum(map(len, sources.values())))


def _edits(settings, body, checksum):
    """Reconstruct the old managed region by undoing only recognized field edits."""
    rows = body.split('\n')
    template = list(_layout(settings, {}))
    if len(rows) < len(template):
        raise ValueError('Group note structure changed. Only edit controls and the memo')
    blocks, targets, picked = group_picker.parse(rows, len(template))
    edits = {}
    for i, (original, key) in enumerate(template):
        if not key:
            continue
        line = rows[i]
        action = key[0]
        if action in ('name', 'new', 'add'):
            prefix = {'name': '##', 'new': _NEW, 'add': _ADD}[action]
            if not (line == prefix or line.startswith(prefix + ' ')):
                raise ValueError('Invalid group note field')
            value = line[len(prefix):].strip()
            if line != original and (value or action == 'name'):
                edits[key] = value if action == 'add' else _name(unescape(value))
            rows[i] = original
        else:
            pos = original.index('[') + 1
            mark = line[pos:pos + 1]
            if mark not in ('x', 'X', ' '):
                raise ValueError('Invalid group checkbox')
            if mark.lower() != original[pos]:
                edits[key] = mark != ' '
            rows[i] = line[:pos] + original[pos] + line[pos + 1:]
    if digest('\n'.join(rows).encode()) != checksum:
        raise ValueError('Group note labels or instructions were edited. Preserve the note and review the edits')
    return edits, blocks, group_picker.target_group(edits, targets, picked), picked


def _add(groups, group, value):
    parts = value.split()
    if len(parts) < 2:
        raise ValueError('Specify a project ID and either 전체 or individual source chat IDs')
    pid, *ids = parts
    item = dict(project_id=pid, mode='all') if ids == ['전체'] else dict(
        project_id=pid, mode='selected', source_conversation_ids=ids)
    prepared = groups._prepare(item)
    _merge(group, prepared, allow_overlap=False)
    return prepared


def _merge(group, prepared, *, allow_overlap):
    previous = _member(group, prepared['project_id'])
    if previous is None:
        group['members'].append(prepared)
        return prepared.get('chat_refs', [])
    elif prepared['mode'] == previous['mode'] == 'selected':
        existing = _check_reused_ids(previous, prepared)
        additions = [ref for ref in prepared['chat_refs'] if ref['source_conversation_id'] not in existing]
        if not allow_overlap and len(additions) != len(prepared['chat_refs']):
            raise ValueError('Add only new source IDs')
        previous['chat_refs'].extend(additions)
        return additions
    else:
        raise ValueError('Project already included. Use an explicit membership replacement to switch modes')


def _add_checked(groups, group, picked, changes, *, new=False):
    if not picked:
        return
    projects, numbers = read_numbers(groups.vault)
    for pid, rows in picked.items():
        member = groups._prepare(dict(project_id=pid, mode='selected', source_conversation_ids=list(rows)))
        for ref in member['chat_refs']:
            cid = ref['source_conversation_id']
            number, pin = rows[cid]
            if (pin != digest(encoded(ref)) or number != f'{projects.get(pid)}-{numbers.get(pid, {}).get(cid)}'):
                raise ValueError('Chat identity or number changed. Review the refreshed picker before selecting again')
        ids = [r['source_conversation_id'] for r in _merge(group, member, allow_overlap=True)]
        if ids:
            changes.append(dict(action='add', group_id=None if new else group['group_id'], name=group['name'],
                                project_id=pid, mode='selected', source_conversation_ids=ids,
                                numbers=[rows[cid][0] for cid in ids]))


def _change_group(groups, group, edits, changes, picked):
    gid = group['group_id']
    if ('name', gid) in edits:
        old, group['name'] = group['name'], edits['name', gid]
        changes.append(dict(action='rename', group_id=gid, before=old, after=group['name']))
    for member in group['members'][:]:
        pid = member['project_id']
        refs = member.get('chat_refs', [])
        removed = [r for r in refs if ('chat', gid, pid, r['source_conversation_id']) in edits]
        if ('project', gid, pid) in edits or (refs and len(removed) == len(refs)):
            if edits.get(('default', gid, pid)):
                raise ValueError('Cannot set a default for a project being removed')
            group['members'].remove(member)
            changes.append(dict(action='remove_project', group_id=gid, project_id=pid))
        elif removed:
            member['chat_refs'] = [r for r in refs if r not in removed]
            changes.append(dict(action='remove_chats', group_id=gid, project_id=pid,
                                source_conversation_ids=[r['source_conversation_id'] for r in removed]))
    if ('add', gid) in edits:
        value = edits['add', gid]
        pid = value.split()[0]
        if any(key[0] in ('project', 'chat') and key[1:3] == (gid, pid) for key in edits):
            raise ValueError('Review removal before adding the same project or chat again')
        added = _add(groups, group, value)
        changes.append(dict(action='add', group_id=gid, project_id=pid, mode=added['mode'],
                            source_conversation_ids=[r['source_conversation_id'] for r in added.get('chat_refs', [])]))
    _add_checked(groups, group, picked, changes)
    if group['revision'] != _revision(group):
        group['version'] += 1
        group['revision'] = _revision(group)


def _plan(groups, settings, edits, registrations, target, picked):
    updated = deepcopy(settings)
    changes = []
    defaults = {}
    active = {p['project_id'] for p in registrations if p['enabled']}
    for group in updated['groups'][:]:
        gid = group['group_id']
        if ('delete', gid) in edits:
            if any(key[1:2] == (gid,) and key[0] != 'delete' for key in edits):
                raise ValueError('Do not combine deletion with edits to the same group')
            updated['groups'].remove(group)
            changes.append(dict(action='delete', group_id=gid, name=group['name']))
            continue
        _change_group(groups, group, edits, changes, picked if gid == target else {})
        for member in group['members']:
            pid = member['project_id']
            if edits.get(('default', gid, pid), settings['defaults'].get(pid) == gid):
                if pid in defaults:
                    raise ValueError('Select only one default group per project')
                if pid not in active and settings['defaults'].get(pid) != gid:
                    raise ValueError('Cannot assign a default for an inactive project')
                defaults[pid] = gid
    for pid in sorted(defaults.keys() | settings['defaults'].keys()):
        old, new = settings['defaults'].get(pid), defaults.get(pid)
        if old != new:
            changes.append(dict(action='default', project_id=pid, before=old, after=new))
    updated['defaults'] = defaults
    if ('new',) in edits:
        group = dict(group_id=str(uuid.uuid4()), name=edits['new',], members=[], version=1)
        changes.append(dict(action='create', name=group['name']))
        _add_checked(groups, group, picked, changes, new=True)
        group['revision'] = _revision(group)
        updated['groups'].append(group)
    elif target and not any(g['group_id'] == target for g in updated['groups']):
        raise ValueError('Unknown target group')
    _validate(updated)
    return updated, changes


def _preview(groups):
    raw, revision, checksum, body, memo = _read(groups)
    settings, registrations = groups._load(), groups.registry.list()
    if revision != digest(encoded(settings)):
        raise ValueError('Missing or stale management note. Preserve any edits and refresh the group note')
    edits, blocks, target, picked = _edits(settings, body, checksum)
    updated, changes = _plan(groups, settings, edits, registrations, target, picked)
    # Bind all source pins, excluding only a new group's random UUID and its dependent revision.
    proposed = list(updated['groups'])
    if ('new',) in edits:
        proposed[-1] = {k: proposed[-1][k] for k in ('name', 'members')}
    token = digest(encoded(['group-note-v1', digest(raw), settings, registrations, proposed, changes]))
    result = dict(note_path=NOTE, can_apply=bool(changes), changes=changes, preview_token=token)
    active = {p['project_id'] for p in registrations if p['enabled']}
    return result, settings, updated, registrations, raw, memo, {p: b for p, b in blocks.items() if p in active}


def preview_group_note_changes(vault):
    return _preview(ProjectGroups(vault))[0]


def apply_group_note_changes(vault, preview_token):
    groups = ProjectGroups(vault)
    result, settings, updated, registrations, raw, memo, blocks = _preview(groups)
    if not result['can_apply'] or preview_token != result['preview_token']:
        raise ValueError('No changes or stale preview. Preview the group note again')
    rendered = _render(groups, updated, registrations, raw, memo, blocks, {})
    with recording_lock(groups.vault):
        check_settings(groups, settings, registrations)
        _write(groups, raw, rendered)
        try:
            groups._save(updated)
        except Exception:
            # Put the editable draft back unless the user has already changed it.
            _write(groups, rendered, raw)
            raise
    return dict(note_path=NOTE, applied=True, changes=result['changes'], group_count=len(updated['groups']))
