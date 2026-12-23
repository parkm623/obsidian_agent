"""Project-scoped, immutable note objects in the existing private sync folder.

Upload data before its commit. An interrupted attempt can reuse the unreferenced
chunks, which alone never make an edit visible to another computer.
"""
import base64
import re

from obsidian_agent.project_groups import _valid_id
from obsidian_agent.record_io import digest, encoded
from obsidian_agent.sync_drive import MAX_BATCH_BYTES, _NOTE_BATCH, _NOTE_PREFIX
from obsidian_agent.sync_log import _download


MAX_BYTES = 32 * 1024**2
_CHUNK = 3 * ((MAX_BATCH_BYTES - 128) // 4)  # Leave room for the base64 JSON envelope.
_SHA = re.compile('[a-f0-9]{64}')


def _name(pid, sha, part):
    if not isinstance(sha, str) or not _SHA.fullmatch(sha):
        raise ValueError('Invalid note object reference')
    return _NOTE_PREFIX + ('part-' if part else '') + pid + '-' + sha + '.json'


class Store:
    """One metadata listing per exchange. File paths stay out of Drive object names."""

    def __init__(self, drive, project_ids):
        self._drive = drive
        self._commits = {}
        self._objects = {}
        for pid in project_ids:
            if not _valid_id(pid):
                raise ValueError('Invalid note project ID')
            self._commits[pid] = set()
        if self._commits:
            listing = getattr(drive, 'list_note_files', None) or drive.list_files
            for item in listing():
                name = item.get('name') if isinstance(item, dict) else None
                if not isinstance(name, str):
                    raise ValueError('Invalid note object name')
                if name.startswith(_NOTE_PREFIX):
                    self._remember(name, item)

    def _remember(self, name, item, expected_size=None):
        match = _NOTE_BATCH.fullmatch(name)
        if not match:
            raise ValueError('Invalid note object name')
        if match['pid'] not in self._commits:
            return
        if (not isinstance(item, dict) or item.get('name') != name
                or item.get('parents') != [self._drive.folder_id] or item.get('trashed') is not False
                or item.get('shared', False) is not False or item.get('ownedByMe', True) is not True
                or item.get('mimeType', 'application/json') != 'application/json'
                or item.get('sha256Checksum') != match['sha']
                or not re.fullmatch('[0-9]{1,7}', str(item.get('size')))
                or not 0 < int(item['size']) <= MAX_BATCH_BYTES
                or (expected_size is not None and int(item['size']) != expected_size)):
            raise ValueError('Invalid note file metadata')
        self._objects[name] = item
        if not match['part']:
            self._commits[match['pid']].add(match['sha'])

    def _check(self, pid):
        if not isinstance(pid, str) or pid not in self._commits:
            raise ValueError('Project outside note sync selection')

    def _put(self, pid, data, part):
        raw = encoded(data)
        if len(raw) > MAX_BATCH_BYTES:
            raise ValueError('Note object exceeds Drive batch limit')
        sha = digest(raw)
        name = _name(pid, sha, part)
        if name not in self._objects:
            self._remember(name, self._drive.upload(name, raw), len(raw))
        elif int(self._objects[name]['size']) != len(raw):
            raise ValueError('Note upload size mismatch')
        return sha

    def _get(self, pid, sha, part):
        try:
            data = _download(self._drive, self._objects, _name(pid, sha, part))
        except (RecursionError, KeyError) as exc:
            raise ValueError('Invalid or missing note object') from exc
        if not isinstance(data, dict):
            raise ValueError('Expected a note object')
        return data

    def commits(self, pid) -> set[str]:
        self._check(pid)
        return self._commits[pid].copy()

    def read_commit(self, pid, sha) -> dict:
        self._check(pid)
        return self._get(pid, sha, False)

    def put_commit(self, pid, doc: dict) -> str:
        self._check(pid)
        if not isinstance(doc, dict):
            raise ValueError('Expected a note commit')
        return self._put(pid, doc, False)

    def put_bytes(self, pid, raw: bytes) -> list[str]:
        self._check(pid)
        if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
            raise ValueError('Invalid note payload or size')
        return [self._put(pid, dict(b64=base64.b64encode(raw[i:i + _CHUNK]).decode('ascii')), True)
                for i in range(0, len(raw), _CHUNK)]

    def has_parts(self, pid, parts: list[str]) -> bool:
        self._check(pid)
        return (isinstance(parts, list) and len(parts) <= (MAX_BYTES + _CHUNK - 1) // _CHUNK
                and all(isinstance(ref, str) and _SHA.fullmatch(ref)
                        and _name(pid, ref, True) in self._objects for ref in parts))

    def read_bytes(self, pid, parts: list[str], size: int, sha: str) -> bytes:
        if (type(size) is not int or not 0 <= size <= MAX_BYTES or not self.has_parts(pid, parts)
                or len(parts) != (size + _CHUNK - 1) // _CHUNK
                or not isinstance(sha, str) or not _SHA.fullmatch(sha)):
            raise ValueError('Missing note data or invalid size or hash')
        raw = bytearray()
        for ref in parts:
            part = self._get(pid, ref, True)
            if set(part) != {'b64'} or not isinstance(part['b64'], str):
                raise ValueError('Invalid note chunk')
            chunk = base64.b64decode(part['b64'], validate=True)
            if len(chunk) != min(_CHUNK, size - len(raw)):
                raise ValueError('Unexpected note chunk size')
            raw.extend(chunk)
        if digest(raw) != sha:
            raise ValueError('Note payload checksum mismatch')
        return bytes(raw)
