"""Filesystem primitives for durable project records."""
import hashlib
import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from obsidian_agent.shared_work import project_lock


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode('utf-8')


def checked(root, path):
    root, path = Path(root).absolute(), Path(path).absolute()
    if not path.is_relative_to(root):
        raise ValueError('Path outside recording scope')
    current = path
    while True:
        if current.is_symlink() or (hasattr(current, 'is_junction') and current.is_junction()):
            raise ValueError('Recording paths cannot use links or junctions')
        if current == root:
            break
        current = current.parent
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('Path escapes recording scope')
    return path


def atomic(path, raw):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.record-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate JSON key')
            result[key] = value
        return result
    return json.loads(Path(path).read_bytes().decode('utf-8-sig'), object_pairs_hook=unique)


def guarded_atomic(path, raw, expected, backup_dir, *, preserve_suffix=False):
    """Preserve the displaced inode and publish without replacing a concurrent save."""
    path, backup_dir = Path(path), Path(backup_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    backup_dir.mkdir(parents=True, exist_ok=True)
    temporary = path.parent / ('.record-' + uuid.uuid4().hex)
    backup = backup_dir / (uuid.uuid4().hex + (path.suffix if preserve_suffix else '.md'))
    atomic(temporary, raw)
    displaced = False
    try:
        if expected is not None:
            # Keep every version even if an external editor saves during this operation.
            os.replace(path, backup)
            displaced = True
            if backup.read_bytes() != expected:
                raise ValueError('Note changed during generation; preserved in manual-backups')
        if os.name == 'nt':
            os.rename(temporary, path)  # Windows rename never replaces an existing path.
        else:
            os.link(temporary, path)
        return backup if displaced else None
    except (OSError, ValueError) as exc:
        if displaced and not path.exists():
            try:
                if os.name == 'nt':
                    atomic(temporary, backup.read_bytes())
                    os.rename(temporary, path)
                else:
                    os.link(backup, path)
            except FileExistsError:
                pass
        raise ValueError('Note write conflict; existing versions preserved') from exc
    finally:
        temporary.unlink(missing_ok=True)


def matching_generated(text, generated, *, at_start=False):
    """Recognize editor newline conversion without normalizing human text."""
    lf = generated.replace('\r\n', '\n')
    for candidate in dict.fromkeys((generated, lf, lf.replace('\n', '\r\n'))):
        if (text.startswith(candidate) if at_start else text.count(candidate) == 1):
            return candidate
    return None


def compact_generated_backup(path, backup, expected, generated_prefix):
    """Call only after the generated baseline manifest has been committed."""
    if backup is None or backup.read_bytes() != expected:
        return
    text = expected.decode('utf-8')
    baseline = matching_generated(text, generated_prefix)
    if baseline is None:
        return
    before, after = text.split(baseline)
    suffix = before + after
    if suffix.strip() not in ('', '## 내 메모'):
        directory = backup.parent.parent / 'manual-fragments'
        identity = digest(encoded([str(path), suffix]))
        fragment = directory / (identity + '.md')
        if not fragment.exists():
            atomic(fragment, suffix.encode('utf-8'))
        metadata = directory / (identity + '.json')
        if not metadata.exists():
            atomic(metadata, encoded({'note_path': str(path), 'created_at': now()}))
    if backup.read_bytes() == expected:
        backup.unlink()


def recording_lock(vault):
    checked(vault, Path(vault) / '.obsidian_agent' / 'work_locks')
    return project_lock(vault, '_recording')
