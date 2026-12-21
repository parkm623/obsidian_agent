"""Immutable received bytes and receipts; SQLite is disposable."""
import re
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import atomic, checked, digest, encoded, now, read_json, recording_lock


def delivery_id(source, raw_hash):
    """The stable receipt key, if this delivery has an event ID."""
    if source.get('event_id'):
        return digest(encoded([source['client'], source['session_id'], source['event_name'],
                               source['event_id'], raw_hash]))


class RecordStore:
    def __init__(self, vault, project_id):
        self.registry = ProjectRegistry(vault)
        self.vault = self.registry.vault
        self.project_id = project_id
        self.area = self.registry.area(project_id)
        self.root = checked(self.vault, self.area / '.obsidian_agent/records')

    def _path(self, relative):
        return checked(self.vault, checked(self.root, self.root / relative))

    def list(self, after_sequence=0):
        folder = self._path('receipts')
        rows = []
        for path in sorted(folder.glob('*.json')) if folder.exists() else []:
            row = self._receipt(path)
            if row['sequence'] > after_sequence:
                rows.append(row)
        rows.sort(key=lambda r: r['sequence'])
        if len({r['sequence'] for r in rows}) != len(rows):
            raise ValueError('Duplicate receipt sequence')
        return rows

    def _receipt(self, path):
        row = read_json(checked(self.root, path))
        checksum = row.pop('receipt_sha256', None)
        if checksum != digest(encoded(row)) or row.get('project_id') != self.project_id or row.get('schema') != 1:
            raise ValueError('Receipt integrity mismatch')
        row['receipt_sha256'] = checksum
        if path.stem != row['record_id']:
            raise ValueError('Receipt identity mismatch')
        return row

    @staticmethod
    def _validate_record_id(record_id):
        if not isinstance(record_id, str) or not re.fullmatch(r'[a-f0-9]{32,64}', record_id):
            raise ValueError('Invalid record ID')

    def read(self, record_id):
        self._validate_record_id(record_id)
        receipt = self._path('receipts/' + record_id + '.json')
        if not receipt.exists():
            raise ValueError('Record not found')
        row = self._receipt(receipt)
        return row, self._read_raw(row)

    def _read_raw(self, row):
        raw_path = self._path('raw/' + row['raw_sha256'] + '.json')
        if raw_path.relative_to(self.vault).as_posix() != row['raw_path']:
            raise ValueError('Raw path mismatch')
        raw = raw_path.read_bytes()
        if digest(raw) != row['raw_sha256']:
            raise ValueError('Raw integrity mismatch')
        return raw

    def verified_rows(self):
        """Validate every immutable receipt and its raw bytes once per lookup."""
        rows = self.list()
        for row in rows:
            self._validate_record_id(row['record_id'])
            self._read_raw(row)
        return rows

    def _publish_receipt(self, receipt):
        atomic(self._path('receipts/' + receipt['record_id'] + '.json'), encoded(receipt))

    @staticmethod
    def validate_source(source):
        source = dict(source)
        for name in ('kind', 'client', 'session_id', 'event_name'):
            if not isinstance(source.get(name), str) or not source[name] or len(source[name]) > 512:
                raise ValueError('Invalid source metadata')
        if not isinstance(source.get('messages'), list) or not isinstance(source.get('coverage'), list):
            raise ValueError('Invalid message or coverage list')
        for message in source['messages']:
            if not all(isinstance(message.get(key), str) for key in ('message_id', 'role', 'text', 'pointer')):
                raise ValueError('Invalid message')
        encoded(source)  # Reject non-JSON values before writing anything.
        return source

    def append(self, raw, source, *, migration=False, check_scope=None):
        if not isinstance(raw, bytes) or len(raw) > 32 * 1024 * 1024:
            raise ValueError('Expected at most 32 MiB of source bytes')
        source = self.validate_source(source)
        with recording_lock(self.vault):
            if check_scope is not None:
                check_scope()
            if migration and source['kind'] != 'migration':
                raise ValueError('Migration requires legacy provenance')
            if not migration and not self.registry.get(self.project_id)['enabled']:
                raise ValueError('Project recording is stopped')
            raw_hash = digest(raw)
            key = delivery_id(source, raw_hash) or uuid.uuid4().hex
            # Retrying an interrupted queue may revisit many committed events.
            # Verify each receipt and its exact bytes without scanning the full
            # project again until an actually new sequence is needed.
            if self._path('receipts/' + key + '.json').exists():
                existing, stored = self.read(key)
                if stored != raw:
                    raise ValueError('Conflicting bytes for an existing delivery')
                return existing
            rows = self.list()
            path = self._path('raw/' + raw_hash + '.json')
            if path.exists():
                if path.read_bytes() != raw:
                    raise ValueError('Raw integrity mismatch; refusing overwrite')
            else:
                atomic(path, raw)
            row = dict(schema=1, record_id=key, project_id=self.project_id,
                       sequence=max((r['sequence'] for r in rows), default=0) + 1,
                       received_at=now(), raw_sha256=raw_hash,
                       raw_path=path.relative_to(self.vault).as_posix(), source=source)
            row['receipt_sha256'] = digest(encoded(row))
            self._publish_receipt(row)
            return row

    def verify(self):
        rows = self.list()
        for row in rows:
            self.read(row['record_id'])
        referenced = {r['raw_sha256'] for r in rows}
        return {'record_count': len(rows), 'orphan_blobs': sorted(p.name for p in self._path('raw').glob('*.json') if p.stem not in referenced)}

    def rebuild_index(self):
        with recording_lock(self.vault):
            rows = [self.read(r['record_id'])[0] for r in self.list()]
            path = self._path('index.sqlite3')
            for suffix in ('', '-journal', '-wal', '-shm'):
                checked(self.root, Path(str(path) + suffix))
            path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(path)) as db:
                db.execute('CREATE TABLE IF NOT EXISTS records (id TEXT PRIMARY KEY, sequence INTEGER, receipt TEXT)')
                db.execute('DELETE FROM records')
                db.executemany('INSERT INTO records VALUES (?,?,?)', [(r['record_id'], r['sequence'], encoded(r).decode()) for r in rows])
                db.commit()
            return {'indexed': len(rows)}
