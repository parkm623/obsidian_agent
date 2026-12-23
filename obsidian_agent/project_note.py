"""One local Obsidian control panel. Only the fixed checkboxes are editable."""
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
import re

from obsidian_agent.config import load_settings
from obsidian_agent.daily_chat import policy_path
from obsidian_agent.display_numbers import assign_numbers, read_numbers
from obsidian_agent.drive_backup import _identifier, load_policy
from obsidian_agent.drive_sync import _scope
from obsidian_agent.group_notes import _safe_label
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import checked, digest, encoded, guarded_atomic, now, read_json, recording_lock
from obsidian_agent.shared_work import project_lock


NOTE = '프로젝트 관리.md'
_HEADER = re.compile(r'<!-- obsidian-agent:projects v([12]) ([0-9a-f]{64}) ([0-9a-f]{64}) -->\r?\n')
_END = '<!-- obsidian-agent:projects:end -->'
_SUBMIT = '변경 사항 적용'
_LABELS = {'auto_save': '자동 저장', 'auto_context': '이전 대화 자동 참고', 'drive': 'Google Drive 백업·동기화'}
_CLIENTS = {'codex': 'Codex', 'claude': 'Claude', 'chatgpt': 'ChatGPT', 'gemini': 'Gemini'}


def _read(registry):
    path = checked(registry.vault, registry.vault / NOTE)
    if not path.exists():
        return None, '', '', '', '', '\n\n## 내 메모\n\n'
    raw = path.read_bytes()
    text = raw.decode('utf-8-sig')
    header = _HEADER.match(text)
    front, marker, memo = text.partition(_END)
    if not header or not marker or not front.endswith('\n'):
        raise ValueError('Unrecognized project note. Preserve the existing note before creating a new one')
    return raw, *header.groups(), front[header.end():].replace('\r\n', '\n'), memo


def _environment(registry):
    vault = registry.vault
    path = policy_path(vault)
    daily = read_json(path) if path.is_file() else None
    settings = load_settings(Path(__file__).resolve().parents[1])
    sync = settings.config.get('drive_sync', {}) if settings.vault_path == vault else {}
    if not isinstance(sync, dict):
        sync = {}
    return dict(vault=str(vault), numbers=read_numbers(vault)[0], daily=daily,
                policy=load_policy(vault),
                sync={k: sync.get(k) for k in ('enabled', 'folder_id', 'project_ids', 'token_file')})


def _sync_only(row, env):
    sync = env['sync']
    ids = sync['project_ids']
    return (sync['enabled'] is True and isinstance(ids, list) and row['project_id'] in ids
            and not (row.get('drive_backup') or {}).get('enabled'))


def _drive(row, env):
    policy, sync = env['policy'], env['sync']
    saved = row.get('drive_backup') or {}
    enrolled = saved.get('enabled') is True and saved.get('provider') == 'google_drive'
    valid = policy and policy['enabled']
    if _sync_only(row, env):
        return (False, '꺼짐') if row.get('drive_paused') else (True, '동기화만')
    if saved and (not valid or any(saved.get(k) != policy[k] for k in ('folder_id', 'automation_id', 'provider'))):
        return None, '정책 확인'
    explicit = sync['project_ids']
    selected = enrolled if explicit is None else isinstance(explicit, list) and row['project_id'] in explicit
    if not valid:
        return None, '미설정'
    if row.get('drive_paused'):
        return False, '꺼짐'
    if sync['enabled'] is True and selected:
        return True, '켜짐' if enrolled else '동기화만'
    return enrolled, '백업만' if enrolled else '꺼짐'


def _notes_available(row, env):
    """A backup-only destination cannot accept file sync consent."""
    sync = env['sync']
    if sync['enabled'] is not True:
        return False
    try:
        scope = _scope(sync['project_ids'])
        folder = _identifier(sync['folder_id'])
    except ValueError:
        return False
    return (folder != (env['policy'] or {}).get('folder_id')
            and (scope == 'enrolled' or row['project_id'] in scope)
            and _drive(row, env)[0] is not None)


def _projects(rows, env):
    numbers = env['numbers']
    if any(row['project_id'] not in numbers for row in rows):
        raise ValueError('Refresh the project note to assign missing project numbers')
    for row in sorted(rows, key=lambda r: numbers[r['project_id']]):
        pid = row['project_id']
        services = set(row['clients'])
        if env['daily'] is not None:
            services.update(env['daily']['sources'].get(pid, {}))
        else:
            services.update(row.get('relay_sources', {}))
        clients = ' · '.join(_safe_label(_CLIENTS.get(s, s)) for s in sorted(services))
        drive, state = _drive(row, env)
        flags = dict(auto_save=row.get('auto_save', True), auto_context=row.get('auto_context', True),
                     drive=drive, sync_notes=row.get('sync_notes', False))
        if any(type(flags[k]) is not bool for k in ('auto_save', 'auto_context', 'sync_notes')):
            raise ValueError('Invalid project preferences')
        yield row, numbers[pid], _safe_label(row['project_name']), clients, flags, state


def _layout(rows, env, *, legacy=False):
    """Bind each task position to a real registry ID, never to Markdown labels or links."""
    projects = list(_projects(rows, env))
    lines = ['# 프로젝트 관리', '', '## 적용 중인 설정', '',
             '| 번호 | 프로젝트 | 연결 AI | 자동 저장 | 이전 대화 참고 | Drive |',
             '| ---: | --- | --- | :---: | :---: | :---: |']
    if not legacy:
        lines[-2] += ' 노트 (이 PC) |'
        lines[-1] += ' :---: |'
    controls = {}

    def task(label, value, key):
        controls[len(lines)] = (key, value)
        lines.append(('- [x] ' if value else '- [ ] ') + label)

    for row, num, name, clients, flags, state in projects:
        save, context = ('켜짐' if flags[k] else '꺼짐' for k in ('auto_save', 'auto_context'))
        if not row['enabled']:
            save = context = state = '전체 중지'
        lines.append(f'| {num} | {name} | {clients} | {save} | {context} | {state} |')
        if not legacy:
            notes = '꺼짐'
            if flags['sync_notes']:
                active = row['enabled'] and flags['drive'] and _notes_available(row, env)
                notes = '켜짐' if active else '일시 중지'
            lines[-1] += f' {notes} |'
    lines.extend(['', '## 설정 변경', '',
                  '> [!tip] 체크한 항목을 켭니다',
                  '> 원하는 항목을 바꾼 뒤 맨 아래 **변경 사항 적용**을 체크하세요.',
                  '> 다음 질문이나 동기화 때 반영되면 위 표가 바뀌고 적용 체크가 풀립니다.',
                  '> 프로젝트 이름과 표는 그대로 두고 개인 메모는 맨 아래에 적으세요.'])
    for row, num, name, clients, flags, _ in projects:
        lines.extend(['', f'### {num} · {name}', ''])
        if not row['enabled']:
            lines.append('프로젝트 전체가 중지되어 있습니다. 기록을 재개한 뒤 설정을 변경하세요.')
            continue
        for field, label in _LABELS.items():
            if field == 'drive' and _sync_only(row, env):
                label = 'Google Drive 동기화'
            elif field == 'drive' and (env['sync']['enabled'] is not True or
                                       (isinstance(env['sync']['project_ids'], list)
                                        and row['project_id'] not in env['sync']['project_ids'])):
                label = 'Google Drive 백업'
            if flags[field] is None:
                lines.append('- Google Drive 백업 정책을 먼저 확인하세요.')
            else:
                task(label, flags[field], (row['project_id'], field))
        if not legacy:
            if flags['sync_notes'] or _notes_available(row, env):
                task('일반 노트·내 메모·첨부파일 동기화', flags['sync_notes'], (row['project_id'], 'sync_notes'))
            else:
                lines.append('- 노트를 동기화하려면 이 PC의 Google Drive 설정을 먼저 확인하세요.')
    lines.extend(['', '## 적용', '',
                  '자동 저장을 꺼도 기존 대화와 이미 접수한 기록은 유지됩니다. '
                  '자동 참고를 끄면 새 질문에 이전 대화를 자동으로 불러오지 않습니다. '
                  '두 설정은 동기화 대상인 다른 PC에도 반영됩니다.', '',
                  'Drive를 켜면 이 PC에서 기존 원문과 설정도 등록된 계정으로 전송될 수 있습니다. '
                  '끄면 이 PC의 프로젝트 백업과 동기화가 멈추고 기존 파일은 남습니다. '
                  '공용 그룹·고정 번호 백업은 별도로 유지됩니다.', ''])
    if not legacy:
        lines.extend(['**노트 동기화는 PC마다 따로 켜세요.** Google Drive 동기화도 함께 체크해야 합니다. '
                      '선택한 프로젝트 폴더의 기존 일반 노트, 프로젝트·대화 노트의 ‘내 메모’, 지원하는 첨부파일도 '
                      'Drive로 전송됩니다. 이 관리 노트의 메모는 이 PC에만 남습니다.', ''])
    task(_SUBMIT, False, None)
    lines.extend(['', '적용되지 않으면 AI에게 “프로젝트 관리 노트 변경 사항을 확인해 줘”라고 요청하세요.', ''])
    return lines, controls


def _render(rows, env, memo):
    lines, _ = _layout(rows, env)
    body = '\n'.join(lines)
    stamp = digest(encoded([rows, env]))
    header = f'<!-- obsidian-agent:projects v2 {stamp} {digest(body.encode())} -->\n'
    return (header + body + _END + memo).encode('utf-8')


def _write(registry, raw, rendered):
    if raw == rendered:
        return None
    vault = registry.vault
    return guarded_atomic(checked(vault, vault / NOTE), rendered, raw,
                          checked(vault, vault / '.obsidian_agent/project-note-backups'))


def _normalize_table(body):
    """Obsidian pads table cells and resizes the alignment dashes when editing."""
    lines = body.split('\n')
    for pos in range(4, len(lines)):
        line = lines[pos]
        if not (line.startswith('|') and line.endswith('|')):
            break
        cells = [cell.strip(' ') for cell in line[1:-1].split('|')]
        if pos == 5:
            cells = [re.sub(r'^(:?)-+(:?)$', r'\g<1>---\g<2>', cell) for cell in cells]
        lines[pos] = '| ' + ' | '.join(cells) + ' |'
    return '\n'.join(lines)


def refresh_project_note(vault, preserve_draft_as_copy=False):
    """Publish a fresh snapshot. Never discard unchecked drafts, personal notes or unrelated files."""
    registry = ProjectRegistry(vault)
    raw, _, _, baseline, body, memo = _read(registry)
    draft = raw is not None and digest(_normalize_table(body).encode()) != baseline
    if draft and preserve_draft_as_copy is not True:
        raise ValueError('Project note has unapplied edits. Preview the changes before refreshing')
    rows = registry.list()
    assign_numbers(registry.vault, rows, {})
    with recording_lock(registry.vault):
        if registry.list() != rows:
            raise ValueError('Registrations changed. Refresh the project note again')
        rendered = _render(rows, _environment(registry), memo)
        backup = _write(registry, raw, rendered)
        result = dict(note_path=NOTE, project_count=len(rows), written=raw != rendered)
        if draft and backup:
            result['draft_copy'] = backup.relative_to(registry.vault).as_posix()
        return result


def refresh_if_clean(vault):
    """After a registration or a remote update, keep an existing dashboard current."""
    try:
        registry = ProjectRegistry(vault)
        if checked(registry.vault, registry.vault / NOTE).is_file():
            return refresh_project_note(vault)
    except (ValueError, OSError, KeyError, TypeError):
        # Never invalidate a successful registration or sync on account of an editable note.
        return dict(written=False, status='review_project_note')


def _preview(registry):
    raw, version, stamp, baseline, body, memo = _read(registry)
    rows, env = registry.list(), _environment(registry)
    if raw is None or stamp != digest(encoded([rows, env])):
        raise ValueError('Missing or stale project note. Preserve your edits and refresh the note')
    # Keep previously drafted v1 edits bound to the old checkbox positions.
    expected, controls = _layout(rows, env, legacy=version == '1')
    edits, submitted = {}, False
    actual = _normalize_table(body).split('\n')
    if digest('\n'.join(expected).encode()) != baseline or len(expected) != len(actual):
        raise ValueError('Project note layout changed. Only toggle the original checkboxes')
    for pos, (line, original) in enumerate(zip(actual, expected)):
        if line == original:
            continue
        if pos not in controls or line[:3] != '- [' or line[3:4] not in ('x', 'X', ' ') or line[4:] != original[4:]:
            raise ValueError('Only the original project checkboxes can be edited')
        key, before = controls[pos]
        value = line[3] != ' '
        if key is None:
            submitted = value
        elif value != before:
            edits.setdefault(key[0], {})[key[1]] = value
    changes = []
    for row, num, _, _, flags, _ in _projects(rows, env):
        pid = row['project_id']
        selected = edits.get(pid, {})
        if selected.get('sync_notes') and not selected.get('drive', flags['drive']):
            raise ValueError(f'{num}번 프로젝트의 노트를 동기화하려면 Google Drive 동기화도 체크하세요.')
        for field, value in selected.items():
            changes.append(dict(project_id=pid, project_number=num, project_name=row['project_name'],
                                setting=field, before=flags[field], after=value))
    result = dict(note_path=NOTE, changes=changes, can_apply=bool(changes), submitted=submitted,
                  preview_token=digest(encoded(['project-note-v1', digest(raw), stamp, changes])))
    return result, rows, env, edits, raw, memo


def preview_project_note_changes(vault):
    return _preview(ProjectRegistry(vault))[0]


def _updated(rows, edits, env):
    policy = env['policy']
    updated = deepcopy(rows)
    for row in updated:
        changes = edits.get(row['project_id'])
        if not changes:
            continue
        if not row['enabled']:
            raise ValueError('Stopped projects must be resumed separately')
        for key, value in changes.items():
            if key == 'sync_notes' and not value:
                row.pop(key, None)
            elif key != 'drive':
                row[key] = value
            elif not value:
                # Keep the original enrollment for safe resumption and never issue a remote delete.
                row['drive_paused'] = True
            elif _sync_only(row, env):
                row.pop('drive_paused', None)
            else:
                if not policy or not policy['enabled']:
                    raise ValueError('Configure the Drive backup policy before opting in')
                row.pop('drive_paused', None)
                if not (row.get('drive_backup') or {}).get('enabled'):
                    row['drive_backup'] = dict(provider='google_drive', enabled=True, enrolled_at=now(),
                                               folder_id=policy['folder_id'], automation_id=policy['automation_id'])
        row.pop('revision', None)
        row['revision'] = digest(encoded(row))
    return updated


def apply_project_note_changes(vault, preview_token):
    registry = ProjectRegistry(vault)
    preview, rows, env, edits, raw, memo = _preview(registry)
    if preview['preview_token'] != preview_token or not (edits or preview['submitted']):
        raise ValueError('No submitted changes or stale preview. Preview the project note again')
    updated = _updated(rows, edits, env)
    rendered = _render(updated, env, memo)
    # Serialize both device-local Drive switches with in-flight transfers.
    lock = (project_lock(registry.vault, '_drive_sync')
            if any('drive' in change or 'sync_notes' in change for change in edits.values()) else nullcontext())
    with lock, recording_lock(registry.vault):
        if registry.list() != rows or _environment(registry) != env:
            raise ValueError('Settings changed. Preview the project note again')
        _write(registry, raw, rendered)
        try:
            if updated != rows:
                registry._save(updated)
        except Exception:
            _write(registry, rendered, raw)
            raise
    return dict(note_path=NOTE, applied=True, changes=preview['changes'])


def process_project_note(vault, *, sync_settings=None):
    """Bounded to one user action. A missing or invalid draft must not break capture."""
    submitted = False
    try:
        registry = ProjectRegistry(vault)
        raw, _, _, _, body, _ = _read(registry)
        if raw and sync_settings is not None:
            current = load_settings(Path(__file__).resolve().parents[1])
            if current.vault_path != registry.vault or current.config.get('drive_sync') != sync_settings:
                return dict(applied=False, status='restart_required')
        if raw and any(f'- [{mark}] {_SUBMIT}' in body for mark in ('x', 'X')):
            submitted = True
            preview = preview_project_note_changes(vault)
            if preview['submitted']:
                return apply_project_note_changes(vault, preview['preview_token'])
    except (ValueError, OSError, KeyError, TypeError):
        return dict(applied=False, status='review_project_note', submitted=submitted)
    return dict(applied=False, status='not_submitted')
