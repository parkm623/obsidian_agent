"""Validate a selected-project backup and unpack its portable data in a private staging vault."""
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import re
import stat
import tempfile
import time
import unicodedata
import zipfile
import zlib

from obsidian_agent.record_io import checked
from obsidian_agent.shared_work import _project_name


_REGISTRY = 'vault/.obsidian_agent/projects.json'
_DAILY = 'vault/.obsidian_agent/daily-chat.json'
_DRIVE = 'vault/.obsidian_agent/drive-backup.json'
_REFERENCE = {
    'setup-reference/obsidian_agent.toml', 'setup-reference/docs/mcp-chat.md',
    'setup-reference/docs/claude-project-instructions.md',
    'vault/.obsidian/graph.json', 'vault/.obsidian/app.json',
    'vault/.obsidian/appearance.json', 'vault/.obsidian/core-plugins.json',
}
_DEVICE = re.compile(r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]', re.I)
_MIB = 1024 * 1024


def _parts(name):
    parts = name.split('/')
    if len(parts) > 128 or len(name) > 4096:
        raise ValueError('Excessive project backup path length or depth')
    for part in parts:
        if (not part or part.endswith((' ', '.')) or _DEVICE.fullmatch(part.split('.')[0].rstrip())
                or any(ord(c) < 32 or c in '<>:"\\|?*' for c in part)):
            raise ValueError('Unsafe project backup path')
    return tuple(unicodedata.normalize('NFC', part).casefold() for part in parts)


def _inspect(z):
    entries = {}
    paths = set()
    folders = {}
    total = 0
    if len(z.infolist()) > 100_000:
        raise ValueError('Too many project backup files')
    for item in z.infolist():
        name = item.filename
        if (name != item.orig_filename or item.flag_bits & 1 or item.external_attr & 0x410
                or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)
                or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
            raise ValueError('Unsupported project backup member')
        key = _parts(name)
        if key in paths or key in folders:
            raise ValueError('Duplicate project backup path')
        original = name.split('/')
        for i in range(1, len(key)):
            parent = key[:i]
            if parent in paths or folders.setdefault(parent, original[i - 1]) != original[i - 1]:
                raise ValueError('Conflicting project backup paths')
        paths.add(key)
        total += item.file_size
        if (item.file_size > 1024 * _MIB or total > 4096 * _MIB
                or item.file_size > max(_MIB, 500 * item.compress_size)):
            raise ValueError('Project backup exceeds extraction limits')
        entries[name] = item
    return entries


def _unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError('Duplicate backup metadata key')
    return values


def _finite(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError('Nonfinite project metadata')
    return value


def _metadata(z, item, expected=None):
    if item is None or item.file_size > 16 * _MIB:
        raise ValueError('Missing or oversized project metadata')
    raw = z.read(item)
    if expected is not None and hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('Project metadata digest mismatch')
    data = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique,
                      parse_float=_finite, parse_constant=_finite)
    if not isinstance(data, dict):
        raise ValueError('Malformed project metadata')
    return data


def _manifest(z, entries):
    manifest = _metadata(z, entries.pop('manifest.json', None))
    files = manifest.get('files')
    if (manifest.get('schema') != 1 or not isinstance(files, dict) or files.keys() != entries.keys()
            or _REGISTRY not in files or not isinstance(manifest.get('created_at'), str)
            or not isinstance(manifest.get('project_id'), str) or not manifest['project_id']):
        raise ValueError('Invalid project backup manifest')
    datetime.fromisoformat(manifest['created_at'])
    for name, info in files.items():
        if (not isinstance(info, dict) or type(info.get('size')) is not int
                or info['size'] != entries[name].file_size or not isinstance(info.get('sha256'), str)
                or not re.fullmatch('[0-9a-f]{64}', info['sha256'])):
            raise ValueError('Invalid project backup file metadata')
    return manifest


def _local_state(relative):
    path = relative.casefold()
    return (path.startswith('.obsidian_agent/hook-pilot/')
            or path in ('.obsidian_agent/records/client-setup.json',
                        '.obsidian_agent/records/desktop-chat-binding.json',
                        '.obsidian_agent/records/desktop-chat-collector.json',
                        '.obsidian_agent/records/pending-title-move.json',
                        '.obsidian_agent/records/live-verification.json')
            or path.split('/')[-1].startswith('index.sqlite3'))


def _copy_verified(z, item, expected, output):
    digest = hashlib.sha256()
    size = 0
    with z.open(item) as source:
        while chunk := source.read(128 * 1024):
            size += len(chunk)
            digest.update(chunk)
            if output is not None:
                output.write(chunk)
    if size != item.file_size or digest.hexdigest() != expected:
        raise ValueError('Project backup file digest or size mismatch')


def rename_new(source, target):
    """Windows can briefly lock a just-written tree. Never replace a concurrent destination."""
    delays = iter((0.05, 0.1, 0.2, 0.4))
    while True:
        if checked(target.anchor, target).exists():
            raise FileExistsError('Restore destination already exists')
        try:
            source.rename(target)
            return
        except PermissionError:
            delay = next(delays, None)
            if delay is None:
                raise
            time.sleep(delay)


def _unpack(z, vault):
    entries = _inspect(z)
    manifest = _manifest(z, entries)
    pointer = {}
    if manifest.get('group_settings_invalid'):
        raise ValueError('Group settings could not be verified at capture time')
    if 'group_settings_sha256' in manifest:
        sha = manifest['group_settings_sha256']
        if sha is not None and (not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha)):
            raise ValueError('Invalid group settings pointer')
        pointer['group_settings_sha256'] = sha
    files = manifest['files']
    metadata = {key: _metadata(z, entries.pop(key), files[key]['sha256'])
                for key in (_REGISTRY, _DAILY, _DRIVE) if key in entries}
    registry = metadata[_REGISTRY]
    rows = registry.get('projects')
    if (registry.get('schema') != 1 or not isinstance(rows, list) or len(rows) != 1
            or not isinstance(rows[0], dict) or rows[0].get('project_id') != manifest['project_id']
            or rows[0].get('project_name') != manifest.get('project_name')):
        raise ValueError('Project backup must contain one matching registration')
    name = _project_name(rows[0].get('project_name'))
    if name != rows[0]['project_name']:
        raise ValueError('Noncanonical project name')
    _parts(name)
    prefix = 'vault/projects/' + name + '/'
    destination = checked(vault, vault / 'projects' / name)
    if destination.exists():
        raise ValueError('Refusing to merge with an existing project')
    vault.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=vault) as tmp:
        project = Path(tmp) / 'project'
        project.mkdir()
        for key, item in entries.items():
            if key not in _REFERENCE and not key.startswith(prefix):
                raise ValueError('Unexpected file outside the selected project')
            relative = key.removeprefix(prefix)
            expected = files[key]['sha256']
            if key in _REFERENCE or _local_state(relative):
                _copy_verified(z, item, expected, None)
            else:
                target = checked(project, project / relative)
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as output:
                    _copy_verified(z, item, expected, output)
        destination.parent.mkdir(parents=True, exist_ok=True)
        rename_new(project, destination)
    return dict(registration=rows[0], daily=metadata.get(_DAILY), drive=metadata.get(_DRIVE),
                created_at=manifest['created_at'], **pointer)


def project_depth(archive: Path) -> int:
    """Read a bounded sort key only. Extraction independently checks the entire manifest."""
    try:
        with zipfile.ZipFile(archive) as z:
            manifest = _metadata(z, z.getinfo('manifest.json'))
            return _project_name(manifest.get('project_name')).count('/')
    except (KeyError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as exc:
        raise ValueError('Invalid project backup ZIP') from exc


def extract_project(archive: Path, vault: Path) -> dict:
    """Caller verifies the outer ZIP digest and owns the isolated vault and registry."""
    try:
        with zipfile.ZipFile(archive) as z:
            return _unpack(z, Path(vault))
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as exc:
        raise ValueError('Invalid project backup ZIP') from exc
