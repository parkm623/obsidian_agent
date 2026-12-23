"""Project-scoped local notes. Call while holding the vault's recording lock."""
import os
from pathlib import Path
import re
import stat

from obsidian_agent.record_io import checked, digest, guarded_atomic, matching_generated, read_json
from obsidian_agent.record_store import RecordStore
from obsidian_agent.restore_archive import _parts
from obsidian_agent.shared_work import WORK_FILENAME

MAX_BYTES = 32 * 1024 * 1024
MAX_TOTAL = 128 * 1024 * 1024
UNCHANGED = object()
_EXTENSIONS = frozenset("""
    .md .canvas .base .txt .csv .pdf .png .jpg .jpeg .webp .gif .avif .bmp .mp3 .wav .ogg
    .m4a .flac .mp4 .mov .webm .docx .xlsx .pptx .hwp .hwpx
""".split())
_INTERNAL = {'node_modules', '__pycache__', 'venv'}
_SENSITIVE = re.compile(
    r'(?:^|[ ._-])(?:credentials?|secrets?|tokens?|oauth|passwords?|passwd|id_rsa|id_ed25519|'
    r'(?:api|private|access)[ _-]?keys?|pem|pfx|p12|key|kdbx|env|비밀번호|인증정보|인증서|암호|비밀키|토큰)(?:[ ._-]|$)',
    re.I)
_MAPPING = re.compile(r'memo/(?:home|[0-9a-f]{64})')
_HEADER = re.compile(r'\r?\n## 내 메모\r?\n(?:\r?\n)?')
_HIDDEN = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_REPARSE_POINT
_HOME = {'프로젝트.md', '개요.md'}
_INTERNAL_DOCS = {(WORK_FILENAME,), ('이전 자료', WORK_FILENAME), ('이전 자료', '목록.md')}
_RESERVED = _INTERNAL_DOCS | {(name,) for name in _HOME}


class NoteSizeError(ValueError):
    """A note or snapshot exceeds the transfer limits."""


class NotePathConflict(ValueError):
    """Different note names could address the same local file."""


def _allowed(name):
    if (name.startswith(('.', '~$')) or name.casefold() in _INTERNAL
            or _SENSITIVE.search(name) or re.search(r'~\d+(?:\.|$)', name)):
        return False
    try:
        _parts(name)
        return len(name.encode('utf-8')) <= 255
    except ValueError:
        return False


def _under(parts, roots):
    return any(parts[:len(prefix)] == prefix for prefix in roots)


def _child_projects(store):
    """An independently registered subproject may have entirely different consent."""
    name = store.area.relative_to(store.vault / 'projects').as_posix()
    if not all(_allowed(p) for p in name.split('/')):
        raise ValueError('Ineligible notes project')
    area = _parts(name)
    children = set()
    for other in store.registry.list():
        path = _parts(other['project_name'])
        if path == area and other['project_id'] != store.project_id:
            raise ValueError('Ambiguous notes project')
        if len(path) > len(area) and path[:len(area)] == area:
            children.add(path[len(area):])
    return children


def validate_key(key):
    """Validate both local uploads and untrusted remote paths, including Windows aliases."""
    if isinstance(key, str) and _MAPPING.fullmatch(key):
        return
    if not isinstance(key, str) or not key.startswith('file/'):
        raise ValueError('Invalid note key')
    name = key[5:]
    if (_under(_parts(name), _RESERVED) or not all(_allowed(p) for p in name.split('/'))
            or Path(name).suffix.lower() not in _EXTENSIONS):
        raise ValueError('Ineligible project note')


def _views(store):
    """Resolve memo keys through the local render manifest, never a remote filename."""
    path = store._path('views.json')
    manifest = read_json(path) if path.exists() else {}
    reserved, memos = set(), {}
    keys = {name: 'memo/' + cid for cid, name in manifest.get('conversation_paths', {}).items()}

    def reserve(relative):
        _parts(relative)
        target = (store.vault / relative).relative_to(store.area).as_posix()
        reserved.add(_parts(target))
        return target

    for name, entry in manifest.get('files', {}).items():
        canonical = reserve(name)
        target = reserve(entry['actual_path'])
        key = 'memo/home' if canonical in _HOME else keys.get(name)
        if (not key or not target.lower().endswith('.md') or _under(_parts(target), _INTERNAL_DOCS)
                or not all(_allowed(p) for p in target.split('/'))):
            continue
        validate_key(key)
        baseline = entry['generated']
        marker = '<!-- record-view:' + digest(name.encode()) + ' -->'
        if (key in memos or marker not in baseline.splitlines()
                or not baseline.rstrip().endswith('<!-- end-record-view -->')):
            raise ValueError('Invalid note identity in view manifest')
        memos[key] = (target, baseline)
    return reserved, memos


def _regular(info, directory=False):
    if getattr(info, 'st_file_attributes', 0) & _HIDDEN:
        return False
    return stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _read(path):
    info = path.lstat()
    if not _regular(info):
        raise ValueError('Unsupported project note type')
    if info.st_size > MAX_BYTES:
        raise NoteSizeError('Project file too large')
    with path.open('rb') as stream:
        opened = os.fstat(stream.fileno())
        if not _regular(opened) or not os.path.samestat(info, opened):
            raise ValueError('Project note changed during scan')
        raw = stream.read(info.st_size + 1)
        after = os.fstat(stream.fileno())
    if len(raw) > MAX_BYTES:
        raise NoteSizeError('Project file too large')
    if len(raw) != info.st_size or after.st_mtime_ns != info.st_mtime_ns:
        raise ValueError('Project note changed during scan')
    return raw


def _memo(key, raw, baseline):
    text = raw.decode('utf-8')
    match = matching_generated(text, baseline, at_start=key != 'memo/home')
    if match is None:
        return None
    header = _HEADER.match(text, text.index(match) + len(match))
    if header is None:
        return None
    return text[:header.end()].encode(), text[header.end():].encode()


def _generated(path, raw):
    return path.suffix.lower() == '.md' and (b'<!-- record-view:' in raw or b'<!-- end-record-view -->' in raw)


def _fail(error):
    raise error


def scan(vault, pid, *, stamps=None, titles=None):
    """Skip rereading acknowledged attachments only if their remote heads also stayed put."""
    previous = {} if stamps is None else stamps.copy()
    if stamps is not None:
        stamps.clear()
    store = RecordStore(vault, pid)
    children = _child_projects(store)
    reserved, memos = _views(store)
    by_path = {target: (key, baseline) for key, (target, baseline) in memos.items()}
    result, seen, total = {}, set(), 0
    if not store.area.exists():
        return result
    for root, directories, files in os.walk(store.area, onerror=_fail):
        folder = Path(root)
        directories[:] = [d for d in directories if _allowed(d)
                          and _parts((folder / d).relative_to(store.area).as_posix()) not in children
                          and _regular((folder / d).lstat(), True)]
        for filename in files:
            if not _allowed(filename) or Path(filename).suffix.lower() not in _EXTENSIONS:
                continue
            path = folder / filename
            info = path.lstat()
            if not _regular(info):
                continue
            target = path.relative_to(store.area).as_posix()
            name = _parts(target)
            if name in children:
                continue
            if name in seen:
                raise NotePathConflict('Ambiguous project note paths')
            seen.add(name)
            if target in by_path:
                key, baseline = by_path[target]
                memo = _memo(key, _read(checked(store.area, path)), baseline)
                if memo is None:
                    continue
                if titles is not None:
                    titles[key] = path.stem
                raw = memo[1]
            else:
                if name in reserved or _under(name, _RESERVED):
                    continue
                key = 'file/' + target
                if stamps is not None and path.suffix.lower() not in ('.md', '.canvas', '.base', '.txt', '.csv'):
                    checked(store.area, path)
                    stamp = [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]
                    stamps[key] = stamp
                    if previous.get(key) == stamp:
                        total += info.st_size
                        if total > MAX_TOTAL:
                            raise NoteSizeError('Project notes exceed scan limit')
                        result[key] = UNCHANGED
                        continue
                raw = _read(checked(store.area, path))
                if _generated(path, raw):
                    continue
            total += len(raw)
            if total > MAX_TOTAL:
                raise NoteSizeError('Project notes exceed scan limit')
            result[key] = raw
    return result


def apply(vault, pid, key, raw, expected):
    """Publish the local baseline plus the received memo, or an ordinary file."""
    validate_key(key)
    if not isinstance(raw, bytes):
        raise ValueError('Expected note bytes')
    if len(raw) > MAX_BYTES:
        raise NoteSizeError('Project file too large')
    store = RecordStore(vault, pid)
    children = _child_projects(store)
    reserved, memos = _views(store)
    if key.startswith('memo/'):
        if key not in memos:
            raise ValueError('Memo view unavailable')
        target, baseline = memos[key]
    else:
        target, baseline = key[5:], None
        if _parts(target) in reserved:
            raise ValueError('Generated project note')
    if _under(_parts(target), children):
        raise ValueError('Cannot write into a nested project')
    path = checked(store.area, store.area / target)
    for parent in path.relative_to(store.area).parents:
        folder = store.area / parent
        if folder.exists() and not _regular(folder.lstat(), True):
            raise ValueError('Unsafe project note folder')
    old = _read(path) if path.exists() else None
    if baseline is not None:
        raw.decode('utf-8')
        memo = _memo(key, old, baseline) if old is not None else None
        if memo is None or memo[1] != expected:
            raise ValueError('Memo changed or no longer available')
        prefix = memo[0]
        # Without a spacer, the first newline of the incoming memo would be
        # parsed as part of the header on the following scan.
        if raw.startswith((b'\n', b'\r\n')) and not re.search(rb'\n\r?\n$', prefix):
            prefix += b'\r\n' if prefix.endswith(b'\r\n') else b'\n'
        raw = prefix + raw
        if len(raw) > MAX_BYTES:
            raise NoteSizeError('Project file too large')
    elif old != expected or _generated(path, old or b'') or _generated(path, raw):
        raise ValueError('Note changed or reserved for a generated view')
    if old != raw:
        backups = checked(store.area, store.area / '.obsidian_agent/note-backups' / digest(key.encode()))
        guarded_atomic(path, raw, old, backups, preserve_suffix=True)
