"""Append-only exchange of immutable receipts and their exact received bytes."""
import base64
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby
import os
from pathlib import Path
import re
import stat

from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import checked, digest, encoded, guarded_atomic
from obsidian_agent.record_store import RecordStore, delivery_id
from obsidian_agent.shared_work import _project_name


_MAX_BYTES = 32 * 1024 * 1024  # RecordStore.append limit
_FIELDS = {'schema', 'project_id', 'record_id', 'sequence', 'received_at', 'raw_sha256',
           'raw_path', 'source', 'receipt_sha256'}


def record_key(item):
    row = item.get('receipt') if isinstance(item, dict) else None
    if not isinstance(row, dict) or set(row) != _FIELDS:
        raise ValueError('Invalid sync receipt fields')
    pid = row['project_id']
    if not isinstance(pid, str) or not re.fullmatch('[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', pid):
        raise ValueError('Invalid sync project ID')
    RecordStore._validate_record_id(row['record_id'])
    return pid + '/' + row['record_id']


def fingerprint(item):
    """Identical deliveries on different computers can have different local times and sequences."""
    key = record_key(item)
    row = item['receipt']
    return digest(encoded([key, row['raw_sha256'], row['source']]))


def _validate(row, name):
    sha = row['raw_sha256']
    if (type(row['schema']) is not int or row['schema'] != 1
            or type(row['sequence']) is not int or not 1 <= row['sequence'] < 2**63
            or not isinstance(row['received_at'], str) or datetime.fromisoformat(row['received_at']).tzinfo is None
            or not isinstance(sha, str) or not re.fullmatch('[a-f0-9]{64}', sha)
            or row['raw_path'] != f'projects/{name}/.obsidian_agent/records/raw/{sha}.json'
            or not isinstance(row['source'], dict)):
        raise ValueError('Invalid sync receipt metadata')
    try:
        source = RecordStore.validate_source(row['source'])
    except (AttributeError, TypeError, RecursionError) as exc:
        raise ValueError('Invalid sync source') from exc
    expected = delivery_id(source, sha)
    if (expected and expected != row['record_id']) or (not expected and len(row['record_id']) != 32):
        raise ValueError('Invalid delivery identity')


def _pending(store, known, cache, expected):
    """A local metadata match may suppress reads only for an already verified remote record."""
    folder = store._path('receipts')
    if not folder.exists():
        if expected:
            raise ValueError('Missing previously synchronized receipt')
        return []
    raw_folder = store._path('raw')
    blobs = set()
    if raw_folder.is_dir():
        with os.scandir(raw_folder) as entries:
            blobs = {entry.name for entry in entries if entry.is_file(follow_symlinks=False)}
    name = store.area.relative_to(store.vault / 'projects').as_posix()
    sequences, pending = set(), []
    with os.scandir(folder) as entries:
        for entry in entries:
            if not entry.name.lower().endswith('.json'):
                continue
            info = entry.stat(follow_symlinks=False)
            if (not stat.S_ISREG(info.st_mode)
                    or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError('Invalid sync receipt file')
            key = store.project_id + '/' + entry.name[:-5]
            expected.discard(key)
            stamp = [info.st_mtime_ns, info.st_size, name]
            hit = cache.get(key)
            if (key in known and isinstance(hit, list) and len(hit) == 6 and hit[:3] == stamp
                    and type(hit[3]) is int and hit[3] > 0 and isinstance(hit[4], str)):
                sequence, identity, blob = hit[3:]
            else:
                row = store._receipt(Path(entry.path))
                identity = fingerprint(dict(receipt=row))
                _validate(row, name)
                sequence = row['sequence']
                if key not in known:
                    pending.append(row)
                blob = row['raw_sha256']
                cache[key] = stamp + [sequence, identity, blob]
            if blob + '.json' not in blobs:
                raise ValueError('Missing synchronized raw data')
            if key in known and identity != known[key]:
                raise ValueError('Conflicting sync receipt identity')
            if sequence in sequences:
                raise ValueError('Duplicate receipt sequence')
            sequences.add(sequence)
    if expected:
        raise ValueError('Missing previously synchronized receipt')
    return sorted(pending, key=lambda row: row['sequence'])


def export_records(vault, project_ids, known, *, receipt_cache=None, required=()):
    """Only read blob bytes for previously unseen receipts, even for large vaults."""
    cache = {} if receipt_cache is None else receipt_cache
    by_project = {}
    for key in required:
        by_project.setdefault(key.split('/')[0], set()).add(key)
    for pid in sorted(set(project_ids)):
        store = RecordStore(vault, pid)
        for row in _pending(store, known, cache, by_project.get(pid, set())):
            raw = store._read_raw(row)
            yield dict(receipt=row, raw_b64=base64.b64encode(raw).decode('ascii'))


def _decode(item, names):
    key = record_key(item)
    row = item['receipt']
    pid = row['project_id']
    if pid not in names or set(item) != {'receipt', 'raw_b64'}:
        raise ValueError('Unexpected sync record or project')
    _validate(row, names[pid])
    if row['receipt_sha256'] != digest(encoded({k: v for k, v in row.items() if k != 'receipt_sha256'})):
        raise ValueError('Invalid sync receipt checksum')
    data = item['raw_b64']
    if not isinstance(data, str) or len(data) > 4 * ((_MAX_BYTES + 2) // 3):
        raise ValueError('Invalid sync record size')
    raw = base64.b64decode(data, validate=True)
    if len(raw) > _MAX_BYTES or digest(raw) != row['raw_sha256']:
        raise ValueError('Invalid sync record bytes')
    return key, row, raw


@dataclass(frozen=True)
class _Addition:
    project_id: str
    record_id: str
    project_name: str
    sequence: int
    raw_sha256: str
    raw: bytes
    receipt: bytes


def plan_records(vault, project_ids, incoming, *, registrations=None):
    """Validate the entire batch before writing. New registrations may be staged by the caller."""
    registry = ProjectRegistry(vault)
    local = {r['project_id']: r for r in registry.list()}
    rows = registrations if registrations is not None else local
    scope = set(project_ids)
    names = {r['project_id']: _project_name(r['project_name'])
             for r in (rows.values() if isinstance(rows, dict) else rows) if r['project_id'] in scope}
    incoming_by_id = {}
    for item in incoming:
        key, row, raw = _decode(item, names)
        previous = incoming_by_id.get(key)
        if previous is not None and previous[2] != fingerprint(item):
            raise ValueError('Conflicting sync receipt identity')
        incoming_by_id[key] = row, raw, fingerprint(item)

    additions = []
    ordered = sorted(incoming_by_id.values(),
                     key=lambda x: (x[0]['project_id'], x[0]['sequence'], x[0]['received_at'], x[0]['record_id']))
    for pid, entries in groupby(ordered, key=lambda x: x[0]['project_id']):
        name = names[pid]
        root = checked(registry.vault, registry.vault / 'projects' / name / '.obsidian_agent/records')
        if pid in local:
            store = RecordStore(registry.vault, pid)
            if store.root != root:
                raise ValueError('Project location changed during sync')
            existing = {r['record_id']: r for r in store.list()}
        elif root.exists():
            raise ValueError('Cannot adopt unregistered local records')
        else:
            existing = {}
        last = max((r['sequence'] for r in existing.values()), default=0)
        for row, raw, identity in entries:
            rid = row['record_id']
            if rid in existing:
                if (identity != fingerprint(dict(receipt=existing[rid]))
                        or store._read_raw(existing[rid]) != raw):
                    raise ValueError('Sync conflicts with local recording')
                continue
            blob = checked(registry.vault, registry.vault / row['raw_path'])
            if blob.exists() and blob.read_bytes() != raw:
                raise ValueError('Existing raw blob integrity mismatch')
            last += 1
            if row['sequence'] != last:
                row = dict(row, sequence=last)
                row.pop('receipt_sha256')
                row['receipt_sha256'] = digest(encoded(row))
            additions.append(_Addition(pid, rid, name, last, row['raw_sha256'], raw, encoded(row)))
    return additions


def apply_records(vault, plan):
    """Publish under the caller's recording lock. Replan after any interruption."""
    stores = {}
    for item in plan:
        if item.project_id not in stores:
            store = RecordStore(vault, item.project_id)
            if (store.area != store.vault / 'projects' / item.project_name
                    or max((r['sequence'] for r in store.list()), default=0) + 1 != item.sequence):
                raise ValueError('Local recordings changed during sync')
            stores[item.project_id] = store
    for item in plan:
        store = stores[item.project_id]
        blob = store._path('raw/' + item.raw_sha256 + '.json')
        path = store._path('receipts/' + item.record_id + '.json')
        if blob.exists():
            if blob.read_bytes() != item.raw:
                raise ValueError('Existing raw blob integrity mismatch')
        else:
            guarded_atomic(blob, item.raw, None, blob.parent)
        guarded_atomic(path, item.receipt, None, path.parent)
    return sorted(stores)
