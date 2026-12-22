"""Append-only Drive batches. A commit is visible only after all its parts have uploaded."""
import base64
import json
from pathlib import Path
import re
import tempfile
import zlib

from obsidian_agent.record_io import digest, encoded
from obsidian_agent.restore_archive import _finite, _unique
from obsidian_agent.sync_drive import MAX_BATCH_BYTES
from obsidian_agent.sync_settings import empty_settings, merge_settings, validate_settings

_PREFIX = 'obsidian-sync-v1-'
_FILE = re.compile(_PREFIX + r'(part-)?([0-9a-f]{64})\.json')
_CHUNK = 3 * (MAX_BATCH_BYTES - 512) // 4
_MAX_EXPANDED = 128 * 1024**2


def _decode(raw):
    return json.loads(raw.decode('utf-8'), object_pairs_hook=_unique,
                      parse_float=_finite, parse_constant=_finite)


def _catalog(drive):
    objects = {}
    for item in drive.list_files():
        name = item['name']
        if not name.startswith(_PREFIX):
            continue
        match = _FILE.fullmatch(name)
        if (not match or item.get('sha256Checksum') != match[2]
                or item.get('parents') != [drive.folder_id] or item.get('trashed') is not False
                or not 0 < int(item['size']) <= MAX_BATCH_BYTES):
            raise ValueError('Invalid sync file metadata')
        # Identical writes during a lost acknowledgement or a race are interchangeable.
        objects[name] = item
    return objects


def _name(sha, part=False):
    if not isinstance(sha, str) or not re.fullmatch(r'[a-f0-9]{64}', sha):
        raise ValueError('Invalid sync file reference')
    return _PREFIX + ('part-' if part else '') + sha + '.json'


def _download(drive, objects, name):
    if name not in objects:
        raise ValueError('Missing sync data on Drive')
    item = objects[name]
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'data.json'
        drive.download(item, path)
        raw = path.read_bytes()
    if len(raw) != int(item['size']) or digest(raw) != item['sha256Checksum']:
        raise ValueError('Invalid sync download')
    return _decode(raw)


def _unpack(drive, objects, parts):
    if not isinstance(parts, list) or not 1 <= len(parts) <= 64:
        raise ValueError('Invalid sync part list')
    inflater = zlib.decompressobj()
    out = bytearray()
    for ref in parts:
        part = _download(drive, objects, _name(ref, True))
        if not isinstance(part, dict) or set(part) != {'zlib_b64'}:
            raise ValueError('Invalid sync part')
        compressed = base64.b64decode(part['zlib_b64'], validate=True)
        out.extend(inflater.decompress(compressed, _MAX_EXPANDED + 1 - len(out)))
        if len(out) > _MAX_EXPANDED or inflater.unconsumed_tail or inflater.unused_data:
            raise ValueError('Excess or trailing sync data')
    if not inflater.eof:
        raise ValueError('Incomplete sync data')
    rows = _decode(out)
    if not isinstance(rows, list) or not rows:
        raise ValueError('Invalid record packet')
    return rows


def _validate(commit, scope):
    if (not isinstance(commit, dict) or set(commit) != {'schema','scope','settings','parents','packets'}
            or commit['schema'] != 1 or commit['scope'] != scope
            or not isinstance(commit['parents'], list) or not isinstance(commit['packets'], list)
            or commit['parents'] != sorted(set(commit['parents']))):
        raise ValueError('Mismatched sync scope or format')
    if commit['settings'] is not None:
        validate_settings(commit['settings'])
    elif commit['parents'] or not commit['packets']:
        raise ValueError('Invalid record-only commit')


def pull(drive, commits, scope, *, replay=(), on_packet=None):
    """Read new commits and previously deferred packets. Never trust missing known data."""
    objects = _catalog(drive)
    for sha, commit in commits.items():
        if _name(sha) not in objects or any(_name(ref, True) not in objects
                                           for packet in commit['packets'] for ref in packet):
            raise ValueError('Known sync data missing from Drive')
    records = []
    for name in sorted(objects):
        match = _FILE.fullmatch(name)
        if match[1]:
            continue
        sha = match[2]
        if sha in commits:
            if sha not in replay:
                continue
            commit = commits[sha]
        else:
            commit = _download(drive, objects, name)
            _validate(commit, scope)
            commits[sha] = commit
        for packet in commit['packets']:
            batch = _unpack(drive, objects, packet)
            if on_packet:
                on_packet(sha, batch)
            records.extend(batch)
    return objects, records


def _put(drive, objects, data, *, part=False):
    raw = encoded(data)
    sha = digest(raw)
    name = _name(sha, part)
    if len(raw) > MAX_BATCH_BYTES:
        raise ValueError('Sync data exceeds the file limit')
    if name not in objects:
        item = drive.upload(name, raw)
        if (item['name'] != name or item.get('sha256Checksum') != sha or int(item['size']) != len(raw)
                or item.get('parents') != [drive.folder_id] or item.get('trashed') is not False):
            raise ValueError('Drive upload verification failed')
        objects[name] = item
    return sha


def _packets(records):
    # Bound each independent decompression and avoid splitting a receipt from its blob.
    buf = bytearray(b'[')
    for item in records:
        raw = encoded(item)
        if len(raw) + 2 > _MAX_EXPANDED:
            raise ValueError('Oversized sync record')
        if len(buf) + len(raw) + 2 > _MAX_EXPANDED:
            yield zlib.compress(buf + b']')
            buf = bytearray(b'[')
        if len(buf) > 1:
            buf.extend(b',')
        buf.extend(raw)
    if len(buf) > 1:
        yield zlib.compress(buf + b']')


def push(drive, objects, commits, scope, records, settings, heads):
    packets = []
    for packet in _packets(records):
        refs = []
        for start in range(0, len(packet), _CHUNK):
            content = base64.b64encode(packet[start:start + _CHUNK]).decode('ascii')
            refs.append(_put(drive, objects, dict(zlib_b64=content), part=True))
        packets.append(refs)
    if not packets and settings is None:
        return None
    commit = dict(schema=1, scope=scope, packets=packets, settings=settings,
                  parents=sorted(heads) if settings is not None else [])
    sha = _put(drive, objects, commit)
    commits[sha] = commit
    return sha


def remote_settings(commits):
    """Merge sibling snapshots against their common ancestors, never by a device clock."""
    nodes = {k: v for k, v in commits.items() if v['settings'] is not None}
    if not nodes:
        if commits:
            raise ValueError('No project settings for synchronized records')
        return [], empty_settings()
    parents = {k: set(c['parents']) for k, c in nodes.items()}
    heads = sorted(nodes.keys() - set().union(*parents.values()))
    if not heads or any(not group <= nodes.keys() for group in parents.values()):
        raise ValueError('Incomplete settings history')

    def ancestry(head):
        stack, seen = [head], set()
        while stack:
            key = stack.pop()
            if key not in seen:
                seen.add(key)
                stack.extend(parents[key])
        return seen

    merged = nodes[heads[0]]['settings']
    visited = ancestry(heads[0])
    for head in heads[1:]:
        branch = ancestry(head)
        common = visited & branch
        nearest = common - {p for key in common for p in parents[key]}
        if len(nearest) > 1:
            raise ValueError('Ambiguous concurrent settings history')
        base = nodes[nearest.pop()]['settings'] if nearest else None
        merged = merge_settings(base, merged, nodes[head]['settings'])
        visited.update(branch)
    if len(visited) != len(nodes):
        raise ValueError('Incomplete settings history')
    return heads, merged
