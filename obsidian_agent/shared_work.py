"""Human-readable, single-document project work with cross-process ownership."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
import uuid


WORK_FILENAME = '작업 현황.md'
_SECTIONS = {'goal': '목표', 'current_status': '현재 상태', 'next_steps': '다음 할 일',
             'completed': '완료한 일', 'blockers': '막힌 점', 'evidence': '확인 근거', 'sources': '참고 자료'}
_META = ('schema', 'work_id', 'status', 'owner_agent', 'session_id', 'lease_expires_at')
_LISTS = ('next_steps', 'completed', 'blockers', 'evidence', 'sources')
_CONTEXT_SECTIONS = {'constraints': '제약', 'confirmed_decisions': '사용자 확인 결정',
                     'verified_facts': '사용자 확인 사실', 'ai_proposals': 'AI 제안 — 미실행',
                     'open_questions': '미해결 질문'}
_CONTEXT_META = ('context_version', 'updated_at')


def _now():
    return datetime.now(timezone.utc)


def _project_name(name):
    if not isinstance(name, str) or not name.strip() or len(name) > 240:
        raise ValueError('project name is required and must be at most 240 characters')
    name = name.strip()
    if '\\' in name or any(c in name for c in ':[]|#^<>"?*') or any(ord(c) < 32 for c in name):
        raise ValueError('invalid project path')
    if any(p in ('', '.', '..') or p.endswith((' ', '.')) for p in name.split('/')):
        raise ValueError('invalid project path')
    return name


def _inside(vault, path):
    resolved = path.resolve()
    if not resolved.is_relative_to(vault.resolve()):
        raise ValueError('path escapes vault')
    return resolved


@contextmanager
def project_lock(vault, project_name):
    """Short OS lock; kernel releases it even if a holder exits unexpectedly."""
    name = _project_name(project_name)
    directory = _inside(Path(vault), Path(vault) / '.obsidian_agent' / 'work_locks')
    directory.mkdir(parents=True, exist_ok=True)
    identity = os.path.normcase(str(_inside(Path(vault), Path(vault) / 'projects' / name / WORK_FILENAME)))
    path = directory / (hashlib.sha256(identity.encode('utf-8')).hexdigest() + '.lock')
    _inside(Path(vault), path)
    with open(path, 'a+b') as handle:
        # A Windows byte-range lock can extend past EOF. Writing a sentinel here
        # races with the first holder when two nightly collectors start together.
        if os.name == 'nt':
            import msvcrt
            deadline = time.monotonic() + 30
            while True:
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise OSError('timed out waiting for project work lock')
                    time.sleep(0.025)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == 'nt':
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _text(value, field, required=True):
    if not isinstance(value, str) or len(value) > 20000 or '\x00' in value:
        raise ValueError(f'{field} must be text of at most 20000 characters')
    value = value.strip()
    if required and not value:
        raise ValueError(f'{field} is required')
    if any(line.startswith('## ') for line in value.splitlines()):
        raise ValueError(f'{field} cannot contain level-two section headings')
    return value


def _items(value, field):
    if not isinstance(value, list) or len(value) > 200:
        raise ValueError(f'{field} must be a list of at most 200 strings')
    return [_text(item, field) for item in value]


def _expiry(value):
    try:
        result = datetime.fromisoformat(value)
        if result.tzinfo is None:
            raise ValueError()
        return result
    except (TypeError, ValueError):
        raise ValueError('invalid lease expiry') from None


def _lease(minutes):
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not 1 <= minutes <= 1440:
        raise ValueError('lease_minutes must be between 1 and 1440')
    return (_now() + timedelta(minutes=minutes)).isoformat()


def _render(state):
    meta = _META + (_CONTEXT_META if state['schema'] == 2 else ())
    sections = {**_SECTIONS, **(_CONTEXT_SECTIONS if state['schema'] == 2 else {})}
    lines = ['---'] + [f'{k}: {json.dumps(state[k], ensure_ascii=False)}' for k in meta]
    lines += ['---', '', '# 공동 작업 현황', '']
    for key, heading in sections.items():
        lines += ['## ' + heading, '']
        if key in _LISTS or key in _CONTEXT_SECTIONS:
            lines += ['- ' + item.replace('\n', '\n  ') for item in state[key]]
        else:
            lines += [state[key]]
        lines += ['']
    return '\n'.join(lines) + '\n## 인수인계 기록\n\n' + state.get('_history', '')


def _parse(raw):
    try:
        content = raw.decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError('work note must be UTF-8') from None
    normalized = content.replace('\r\n', '\n')
    if not normalized.startswith('---\n') or '\n---\n' not in normalized[4:]:
        raise ValueError('malformed work metadata')
    metadata, body = normalized[4:].split('\n---\n', 1)
    state = {}
    for line in metadata.splitlines():
        key, sep, value = line.partition(':')
        if not sep or key not in _META + _CONTEXT_META or key in state:
            raise ValueError('unknown or duplicate work metadata')
        try:
            state[key] = json.loads(value.strip())
        except json.JSONDecodeError:
            state[key] = value.strip()
    schema = state.get('schema')
    meta = _META + (_CONTEXT_META if schema == 2 else ())
    if set(state) != set(meta) or type(schema) is not int or schema not in (1, 2):
        raise ValueError('missing or unsupported work metadata')
    if schema == 2:
        if type(state['context_version']) is not int or state['context_version'] < 1:
            raise ValueError('invalid context version')
        _expiry(state['updated_at'])
    if not isinstance(state['work_id'], str) or not re.fullmatch(r'[0-9a-f]{32}', state['work_id']):
        raise ValueError('invalid work_id')
    if state['status'] not in ('ready', 'in_progress', 'blocked', 'done'):
        raise ValueError('invalid work status')
    if state['status'] == 'in_progress':
        _text(state['owner_agent'], 'owner_agent')
        if not isinstance(state['session_id'], str) or not re.fullmatch(r'[0-9a-f]{32}', state['session_id']):
            raise ValueError('invalid session_id')
        _expiry(state['lease_expires_at'])
    elif any(state[k] is not None for k in ('owner_agent', 'session_id', 'lease_expires_at')):
        raise ValueError('unowned work cannot contain session metadata')
    sections = {**_SECTIONS, **(_CONTEXT_SECTIONS if schema == 2 else {})}
    expected = list(sections.values())
    # History is free Markdown and can contain old snapshots, so split only once.
    history_heading = re.search(r'^## 인수인계 기록\n', body, re.MULTILINE)
    if history_heading is None:
        raise ValueError('missing work history section')
    before, history = body[:history_heading.start()], body[history_heading.end():]
    headings = list(re.finditer(r'^## (.+)\n', before, re.MULTILINE))
    if [h.group(1) for h in headings] != expected or before[:headings[0].start()].strip() != '# 공동 작업 현황':
        raise ValueError('missing, duplicate or unknown work sections')
    for index, (key, _) in enumerate(sections.items()):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(before)
        value = before[headings[index].end():end].strip()
        if key in _LISTS or key in _CONTEXT_SECTIONS:
            items = []
            for line in value.splitlines():
                if line.startswith('- '):
                    items.append(line[2:])
                elif line.startswith('  ') and items:
                    items[-1] += '\n' + line[2:]
                else:
                    raise ValueError(f'malformed {key} list')
            state[key] = _items(items, key)
        else:
            state[key] = _text(value, key)
    if state['status'] == 'done' and (state['next_steps'] or state['blockers'] or not state['evidence']):
        raise ValueError('done requires evidence and no next steps or blockers')
    state['_history'] = history.lstrip('\n')
    state['content'] = content
    state['content_hash'] = hashlib.sha256(raw).hexdigest()
    return state


def _event(state, action):
    if state['schema'] == 2:
        state['context_version'] += 1
        state['updated_at'] = _now().isoformat()
    snapshot = re.split(r'^## 인수인계 기록\n', _render({**state, '_history': ''}), maxsplit=1, flags=re.MULTILINE)[0].strip()
    owner = state.get('owner_agent') or '담당 미지정'
    title = f'> [!note]- {_now().isoformat()} · {action} · {owner}\n>\n'
    state['_history'] = state.get('_history', '') + title + '\n'.join('> ' + line for line in snapshot.splitlines()) + '\n\n'


class WorkStore:
    def __init__(self, vault_path):
        self.vault_path = Path(vault_path).resolve()

    def _path(self, project_name):
        name = _project_name(project_name)
        directory = _inside(self.vault_path, self.vault_path / 'projects' / name)
        from obsidian_agent.project_home import project_note_path
        if not directory.is_dir() or project_note_path(self.vault_path, directory) is None:
            raise ValueError('existing project with 프로젝트.md or legacy brief.md required; create project first')
        return _inside(self.vault_path, directory / WORK_FILENAME)

    def _read(self, project_name):
        path = self._path(project_name)
        if not path.exists():
            return None
        return _parse(path.read_bytes())

    def _result(self, project_name, state):
        if state is None:
            return {'initialized': False, 'project_name': project_name,
                    'path': str(self._path(project_name).relative_to(self.vault_path)).replace('\\', '/'),
                    'guidance': 'Use initialize_shared_work with explicitly sourced goal, current status and next steps.'}
        return {**{k: v for k, v in state.items() if not k.startswith('_') and k != 'schema'},
                'initialized': True, 'project_name': project_name,
                'path': str(self._path(project_name).relative_to(self.vault_path)).replace('\\', '/'),
                'lease_expired': bool(state['lease_expires_at'] and _expiry(state['lease_expires_at']) <= _now())}

    def context(self, project_name):
        self._path(project_name)
        with project_lock(self.vault_path, project_name):
            return self._result(project_name, self._read(project_name))

    def list_work(self):
        projects = self.vault_path / 'projects'
        return {'projects': [self.context(str(path.parent.relative_to(projects)).replace('\\', '/'))
                for path in sorted(projects.rglob(WORK_FILENAME))] if projects.exists() else []}

    def _commit(self, project_name, state, previous):
        path = self._path(project_name)
        raw = _render(state).encode('utf-8')
        _parse(raw)
        # Compare again immediately before replace to catch manual changes during preparation.
        old = path.read_bytes() if path.exists() else None
        if (hashlib.sha256(old).hexdigest() if old is not None else None) != previous:
            raise ValueError('work changed; read fresh context before retrying')
        if old is not None:
            directory = _inside(self.vault_path, self.vault_path / '.obsidian_agent/backups')
            directory.mkdir(parents=True, exist_ok=True)
            backup = directory / (uuid.uuid4().hex + '.md')
            with backup.open('xb') as handle:
                handle.write(old)
                handle.flush()
                os.fsync(handle.fileno())
            metadata = {'backup_id': backup.name, 'title': path.relative_to(self.vault_path).with_suffix('').as_posix(),
                        'path': path.relative_to(self.vault_path).as_posix(), 'reason': '공동 작업 상태 변경 전 원본',
                        'created_at': _now().isoformat(), 'content_hash': hashlib.sha256(old).hexdigest()}
            backup.with_name(backup.name + '.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
        fd, temp = tempfile.mkstemp(prefix='.shared-work-', suffix='.tmp', dir=path.parent)
        try:
            with os.fdopen(fd, 'wb') as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            # Obsidian does not participate in our advisory lock. Check again
            # after backup and temporary-file I/O, as close to replace as possible.
            # This is conflict detection, not a filesystem CAS against external writers.
            latest = path.read_bytes() if path.exists() else None
            if (hashlib.sha256(latest).hexdigest() if latest is not None else None) != previous:
                raise ValueError('work changed during preparation; read fresh context before retrying')
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        return self._result(project_name, _parse(raw))

    def _checked(self, project_name, expected_hash):
        state = self._read(project_name)
        if state is None:
            raise ValueError('shared work is not initialized')
        if not isinstance(expected_hash, str) or state['content_hash'] != expected_hash:
            raise ValueError('work changed; read fresh context and expected_hash before retrying')
        return state

    def initialize(self, project_name, goal, current_status, next_steps, sources=None, expected_hash=None):
        self._path(project_name)
        state = dict(schema=1, work_id=uuid.uuid4().hex, status='ready', owner_agent=None,
                     session_id=None, lease_expires_at=None, goal=_text(goal, 'goal'),
                     current_status=_text(current_status, 'current_status'), next_steps=_items(next_steps, 'next_steps'),
                     sources=_items(sources if sources is not None else [], 'sources'), completed=[], blockers=[], evidence=[], _history='')
        with project_lock(self.vault_path, project_name):
            previous = self._read(project_name)
            if previous is not None:
                previous = self._checked(project_name, expected_hash)
                if previous['status'] != 'done':
                    raise ValueError('cannot replace unfinished shared work')
                _event(previous, '완료 작업 보존 후 새 작업 시작')
                state['_history'] = previous['_history']
            elif expected_hash is not None:
                raise ValueError('expected_hash supplied but no work exists')
            _event(state, '명시된 근거로 작업 초기화')
            return self._commit(project_name, state, previous['content_hash'] if previous else None)

    def begin(self, project_name, agent_id, expected_hash, lease_minutes=30):
        agent_id = _text(agent_id, 'agent_id')
        if len(agent_id) > 200 or '\n' in agent_id or '\r' in agent_id:
            raise ValueError('agent_id must be a single line of at most 200 characters')
        expires = _lease(lease_minutes)
        self._path(project_name)
        with project_lock(self.vault_path, project_name):
            state = self._checked(project_name, expected_hash)
            if state['status'] == 'done':
                raise ValueError('completed work must be initialized as a new task')
            if state['status'] == 'in_progress' and _expiry(state['lease_expires_at']) > _now():
                raise ValueError('work already has an active owner session')
            state.update(status='in_progress', owner_agent=agent_id, session_id=uuid.uuid4().hex, lease_expires_at=expires)
            _event(state, '담당 세션 시작')
            return self._commit(project_name, state, expected_hash)

    def _update(self, project_name, session_id, expected_hash, current_status, next_steps, completed, blockers, evidence, status, lease_minutes):
        current_status = _text(current_status, 'current_status')
        next_steps = _items(next_steps, 'next_steps')
        incoming = {key: _items(value, key) for key, value in [('completed', completed), ('blockers', blockers), ('evidence', evidence)] if value is not None}
        if status not in ('in_progress', 'ready', 'blocked', 'done'):
            raise ValueError('handoff status must be ready, blocked or done')
        expires = _lease(lease_minutes) if status == 'in_progress' else None
        self._path(project_name)
        with project_lock(self.vault_path, project_name):
            state = self._checked(project_name, expected_hash)
            if state['status'] != 'in_progress' or not session_id or session_id != state['session_id']:
                raise ValueError('valid owner session_id required')
            if _expiry(state['lease_expires_at']) <= _now():
                raise ValueError('owner session expired; read context and begin a new session')
            for key in ('completed', 'evidence'):
                state[key] += [item for item in incoming.get(key, []) if item not in state[key]]
            if 'blockers' in incoming:
                state['blockers'] = incoming['blockers']
            state.update(current_status=current_status, next_steps=next_steps, status=status, lease_expires_at=expires)
            if status == 'done' and (next_steps or state['blockers'] or not state['evidence']):
                raise ValueError('done requires evidence and no next steps or blockers')
            _event(state, '진행 상황 기록' if status == 'in_progress' else '인수인계: ' + status)
            if status != 'in_progress':
                state.update(owner_agent=None, session_id=None)
            return self._commit(project_name, state, expected_hash)

    def checkpoint(self, project_name, session_id, expected_hash, current_status, next_steps, completed=None, blockers=None, evidence=None, lease_minutes=30):
        return self._update(project_name, session_id, expected_hash, current_status, next_steps, completed, blockers, evidence, 'in_progress', lease_minutes)

    def update_context(self, project_name, session_id, expected_hash, context):
        """Extend the SAME work note; confirmation is attributed, never inferred from chat."""
        if not isinstance(context, dict) or set(context) != set(_CONTEXT_SECTIONS):
            raise ValueError('context must contain exactly constraints, confirmed_decisions, verified_facts, ai_proposals, open_questions')
        incoming = {}
        for key in _CONTEXT_SECTIONS:
            if key not in ('confirmed_decisions', 'verified_facts'):
                incoming[key] = _items(context[key], key)
                continue
            records = context[key]
            if not isinstance(records, list) or len(records) > 200:
                raise ValueError(f'{key} must contain at most 200 records')
            incoming[key] = []
            for record in records:
                if not isinstance(record, dict) or set(record) != {'text', 'sources', 'confirmed_by'}:
                    raise ValueError('Each confirmed record needs text, sources and confirmed_by')
                sources = _items(record['sources'], 'sources')
                if not sources:
                    raise ValueError('Confirmed records require sources; do not infer facts from AI proposals')
                value = _text(record['text'], 'text') + ' | 출처: ' + '; '.join(sources) + ' | 사용자 확인: ' + _text(record['confirmed_by'], 'confirmed_by')
                incoming[key].append(_text(value, key))
        self._path(project_name)
        with project_lock(self.vault_path, project_name):
            state = self._checked(project_name, expected_hash)
            if state['status'] != 'in_progress' or not session_id or state['session_id'] != session_id:
                raise ValueError('valid owner session_id required')
            if _expiry(state['lease_expires_at']) <= _now():
                raise ValueError('owner session expired; read context and begin a new session')
            state.update(incoming)
            state.update(schema=2, context_version=state.get('context_version', 0), updated_at=_now().isoformat())
            _event(state, '공통 맥락 갱신 — 확인 사실과 AI 제안 분리')
            return self._commit(project_name, state, expected_hash)

    def remap_sources(self, project_name, session_id, expected_hash, mapping):
        """Retarget current source paths during a reviewed layout migration; retain history."""
        with project_lock(self.vault_path, project_name):
            state = self._checked(project_name, expected_hash)
            if (state['status'] != 'in_progress' or not session_id or state['session_id'] != session_id
                    or _expiry(state['lease_expires_at']) <= _now()):
                raise ValueError('Valid owner session required for source relocation')
            for old, new in mapping.items():
                _inside(self.vault_path, self.vault_path / old)
                target = _inside(self.vault_path, self.vault_path / new)
                if not target.is_file():
                    raise ValueError('Relocated source must exist')
            state['sources'] = [mapping.get(item, item) for item in state['sources']]
            _event(state, '노트 구조 전환 — 현재 출처 경로 갱신, 이전 이력 보존')
            return self._commit(project_name, state, expected_hash)

    def handoff(self, project_name, session_id, expected_hash, current_status, next_steps, completed=None, blockers=None, evidence=None, status='ready'):
        if status not in ('ready', 'blocked', 'done'):
            raise ValueError('handoff status must be ready, blocked or done')
        return self._update(project_name, session_id, expected_hash, current_status, next_steps, completed, blockers, evidence, status, None)
