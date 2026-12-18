"""Optional source-chat checklist for the managed part of an Obsidian group note."""
from datetime import datetime, timedelta, timezone
import re

from obsidian_agent.conversation_access import source_snapshot, source_summary
from obsidian_agent.display_numbers import assign_numbers
from obsidian_agent.project_groups import chat_reference
from obsidian_agent.record_io import digest, encoded


TITLE = '## 채팅 선택'
_HELP = """새 그룹은 위의 ‘새 그룹 이름’ 뒤에 이름을 적으세요. 기존 그룹은 아래에서 하나만 고르세요.
추가할 채팅을 체크한 뒤 ‘그룹 노트 변경 사항을 미리 보여 줘’라고 요청하세요. 확인 후 적용하면 체크가 초기화됩니다.
번호는 프로젝트 번호와 채팅 번호입니다. ‘현재 목록 모두 선택’은 아래에 표시된 채팅만 포함합니다."""
_PROJECT = re.compile(r'### .+ <!-- oa:project ([a-f0-9-]{36}) -->')
_TARGET = re.compile(r'- \[ \] 추가할 그룹 · .+ <!-- oa:target ([a-f0-9-]{36}) -->')
_ALL = '- [ ] 이 프로젝트의 현재 목록 모두 선택'
_CHAT = re.compile(r'- \[ \] (\d+-\d+) · .+ <!-- oa:pick ([a-f0-9]{64}) ([a-f0-9]{64}) -->')
_KST = timezone(timedelta(hours=9))


def project_ids(body):
    """Only preserve the scope of an unchanged, checksum-verified picker on refresh."""
    if not body:
        return []
    return [m[1] for line in body.split('\n') if (m := _PROJECT.fullmatch(line))]


def build(groups, registrations, requested, label):
    """Resolve each original source once. Never render the fallback first user message."""
    active = {p['project_id']: p for p in registrations if p['enabled']}
    if (not isinstance(requested, list) or any(not isinstance(p, str) or p not in active for p in requested)
            or len(requested) != len(set(requested))):
        raise ValueError('Choose distinct active recording projects for the chat picker')
    sources = {pid: source_snapshot(groups.vault, pid)[1] for pid in requested}
    summaries = {pid: [source_summary(chat) for chat in chats.values()] for pid, chats in sources.items()}
    projects, numbers = assign_numbers(groups.vault, registrations, summaries)
    blocks = {}
    for pid in sorted(requested, key=projects.get):
        name = label(active[pid]['project_name'])
        lines = [f'### 프로젝트 {projects[pid]} · {name} <!-- oa:project {pid} -->', '']
        blocks[pid] = lines
        if not sources[pid]:
            lines.append('아직 저장된 채팅이 없습니다.')
            continue
        lines.append(_ALL)
        for cid in sorted(sources[pid], key=numbers[pid].get):
            chat = sources[pid][cid]
            entry = chat.entry
            title = label(entry['title']) if entry['title_origin'] == '원래 제목' else '제목 미수집'
            service = label(entry['service'])
            number = f'{projects[pid]}-{numbers[pid][cid]}'
            date = datetime.fromisoformat(entry['last_received_at']).astimezone(_KST).date()
            pin = digest(encoded(chat_reference(chat)))
            lines.append(f'- [ ] {number} · {service} · {title} · {date} · 메시지 {entry["message_count"]}개'
                         f' <!-- oa:pick {cid} {pin} -->')
    return blocks, sources


def render(settings, blocks, label):
    if not blocks:
        return ''
    lines = ['', TITLE, '', _HELP, '']
    for group in settings['groups']:
        lines.append(f'- [ ] 추가할 그룹 · {label(group["name"])} <!-- oa:target {group["group_id"]} -->')
    for block in blocks.values():
        lines.extend(['', *block])
    return '\n'.join([*lines, ''])


def parse(rows, offset):
    """Undo only check marks for checksum comparison. Treat the list as a frozen snapshot."""
    blocks, targets, picked = {}, [], {}
    pid = None
    select_all = False
    if len(rows) == offset:
        return blocks, targets, picked
    if rows[offset] != TITLE:
        raise ValueError('Unrecognized chat picker')
    for i in range(offset, len(rows)):
        line = rows[i]
        checked = line.startswith(('- [x] ', '- [X] '))
        if checked:
            line = rows[i] = '- [ ] ' + line[6:]
        if target := _TARGET.fullmatch(line):
            if checked:
                targets.append(target[1])
        elif project := _PROJECT.fullmatch(line):
            pid = project[1]
            blocks[pid] = [line]
            select_all = False
        elif pid is not None:
            blocks[pid].append(line)
            if line == _ALL:
                select_all = checked
            elif (match := _CHAT.fullmatch(line)) and (select_all or checked):
                number, cid, pin = match.groups()
                picked.setdefault(pid, {})[cid] = (number, pin)
    # Trim only the blank separators owned by render().
    for block in blocks.values():
        while block and not block[-1]:
            block.pop()
    return blocks, targets, picked


def target_group(edits, targets, picked):
    if not picked:
        if targets:
            raise ValueError('Check the chats to add to the chosen group')
        return None
    if len(targets) + int(('new',) in edits) != 1:
        raise ValueError('Choose one existing group or enter one new group name')
    if not targets:
        return 'new'
    gid, = targets
    if any(key[1:2] == (gid,) and key[0] in ('delete', 'project', 'chat', 'add') for key in edits):
        raise ValueError('Apply removals, deletion or manual additions separately from the picker')
    return gid
