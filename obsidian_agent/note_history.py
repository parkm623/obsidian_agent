"""Content-addressed note batches. Each key has independent parents, even in a shared batch."""
from collections import defaultdict
import re
from unicodedata import normalize

from obsidian_agent import note_files
from obsidian_agent.note_transport import MAX_BYTES
from obsidian_agent.record_io import digest

_HASH = re.compile('[0-9a-f]{64}')
_PACK = 2 * 1024 ** 2
_MAX_KEYS = 500


def _hash(value):
    if not isinstance(value, str) or not _HASH.fullmatch(value):
        raise ValueError('Invalid note checksum')


def ensure_distinct(keys):
    """A second spelling must not target an existing file on case-insensitive PCs."""
    spellings = {}
    files = set()
    for key in keys:
        note_files.validate_key(key)
        norm = normalize('NFC', key).casefold()
        parts = key.split('/')
        for n in range(2, len(parts) + 1):
            original = '/'.join(parts[:n])
            prefix = normalize('NFC', original).casefold()
            if spellings.setdefault(prefix, original) != original:
                raise note_files.NotePathConflict('Ambiguous note path')
        files.add(norm)
    for name in files:
        parts = name.split('/')
        if any('/'.join(parts[:n]) in files for n in range(2, len(parts))):
            raise note_files.NotePathConflict('Overlapping note paths')


def _validate(store, pid, doc):
    if (not isinstance(doc, dict) or set(doc) != {'schema','project_id','entries','parts','size','sha'}
            or type(doc['schema']) is not int or doc['schema'] != 1 or doc['project_id'] != pid
            or not isinstance(doc['entries'], dict) or not 1 <= len(doc['entries']) <= _MAX_KEYS
            or type(doc['size']) is not int or not 0 <= doc['size'] <= MAX_BYTES
            or not store.has_parts(pid, doc['parts']) or bool(doc['size']) != bool(doc['parts'])):
        raise ValueError('Invalid or incomplete note batch')
    _hash(doc['sha'])
    total = 0
    for key, meta in doc['entries'].items():
        note_files.validate_key(key)
        if (not isinstance(meta, dict) or set(meta) != {'sha','size','parents'}
                or type(meta['size']) is not int or meta['size'] < 0
                or not isinstance(meta['parents'], list) or meta['parents'] != sorted(set(meta['parents']))):
            raise ValueError('Invalid note entry')
        _hash(meta['sha'])
        for parent in meta['parents']:
            _hash(parent)
        total += meta['size']
    if total != doc['size']:
        raise ValueError('Note payload length mismatch')


def load_heads(store, pid, commits):
    """Validate the full graph before applying anything. Only unseen metadata needs downloading."""
    available = store.commits(pid)
    if commits.keys() - available:
        raise ValueError('Missing previously acknowledged note batch')
    for ref in sorted(available - commits.keys()):
        commits[ref] = store.read_commit(pid, ref)
    heads, superseded = defaultdict(set), defaultdict(set)
    for ref, doc in commits.items():
        _validate(store, pid, doc)
        for key, meta in doc['entries'].items():
            heads[key].add(ref)
            superseded[key].update(meta['parents'])
    for key, parents in superseded.items():
        if not parents <= heads[key]:
            raise ValueError('Missing parent for this note')
        heads[key] -= parents
        if not heads[key]:
            raise ValueError('Note without live history')
    return heads


def publish(store, pid, commits, heads, changes):
    """Pack small files together. A commit becomes visible only after all its chunks exist."""
    def send(batch):
        entries = {key: dict(sha=digest(data), size=len(data), parents=parents)
                   for key, (data, parents) in batch.items()}
        raw = b''.join(data for data, _ in batch.values())
        doc = dict(schema=1, project_id=pid, entries=entries, parts=store.put_bytes(pid, raw),
                   size=len(raw), sha=digest(raw))
        ref = store.put_commit(pid, doc)
        commits[ref] = doc
        for key, (_, parents) in batch.items():
            heads[key].difference_update(parents)
            heads[key].add(ref)

    batch, size = {}, 0
    for key in sorted(changes):
        data, parents = changes[key]
        if batch and (len(batch) >= _MAX_KEYS or size + len(data) > _PACK):
            send(batch)
            batch, size = {}, 0
        batch[key] = data, parents
        size += len(data)
    if batch:
        send(batch)


def read_versions(store, pid, commits, requested):
    """Verify all requested payloads before replacing the first file. Keep no network locks."""
    result = {}
    total = sum(commits[ref]['entries'][key]['size'] for ref, keys in requested.items() for key in keys)
    if total > note_files.MAX_TOTAL:
        raise note_files.NoteSizeError('Too many note bytes to receive')
    for ref, keys in requested.items():
        doc = commits[ref]
        data = store.read_bytes(pid, doc['parts'], doc['size'], doc['sha'])
        offset = 0
        for key, meta in sorted(doc['entries'].items()):
            end = offset + meta['size']
            if key in keys:
                raw = data[offset:end]
                if digest(raw) != meta['sha']:
                    raise ValueError('Note digest mismatch')
                result[key, meta['sha']] = raw
            offset = end
    return result
