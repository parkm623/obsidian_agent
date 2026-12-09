"""Explicit, repeatable migration of the selected project's pilot database."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_io import checked, digest, encoded
from obsidian_agent.shared_work import _project_name


def _snapshot(vault, project_name):
    vault = Path(vault).absolute()
    path = checked(vault, vault / 'projects' / _project_name(project_name) / '.obsidian_agent/hook-pilot/events.sqlite3')
    if not path.is_file():
        raise ValueError('Selected project has no pilot database')
    memory = sqlite3.connect(':memory:')
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as source:
            source.backup(memory)
        memory.row_factory = sqlite3.Row
        rows = [dict(r) for r in memory.execute('SELECT * FROM events ORDER BY seq')]
        for row in rows:
            if digest(row['raw_payload']) != row['raw_sha256']:
                raise ValueError('Legacy raw payload checksum mismatch')
        fingerprint = digest(encoded([{k: v for k, v in row.items() if k != 'raw_payload'} for row in rows]))
        return memory, rows, fingerprint
    except BaseException:
        memory.close()
        raise


def preview_migration(vault, project_name, project_root):
    memory, rows, fingerprint = _snapshot(vault, project_name)
    memory.close()
    return dict(schema=1, project_name=project_name, project_root=str(Path(project_root).absolute()),
                source_fingerprint=fingerprint, record_count=len(rows), clients=sorted({r['client'] for r in rows}),
                preserves_legacy=True, separate_backup=False)


def apply_migration(vault, plan):
    memory, rows, fingerprint = _snapshot(vault, plan['project_name'])
    try:
        if fingerprint != plan['source_fingerprint'] or len(rows) != plan['record_count']:
            raise ValueError('Legacy database changed; preview migration again')
        registry = ProjectRegistry(vault)
        matches = [r for r in registry.list() if r['project_name'] == plan['project_name']]
        if matches:
            reg = matches[0]
            if reg.get('project_root') is None or Path(reg['project_root']) != Path(plan['project_root']):
                raise ValueError('Migration project root mismatch')
        else:
            reg = registry.register(plan['project_root'], plan['project_name'], plan['clients'] or ['codex', 'claude'])
        store = RecordStore(vault, reg['project_id'])
        snapshot = store._path('migration-snapshots/' + fingerprint + '.sqlite3')
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        if not snapshot.exists():
            with closing(sqlite3.connect(snapshot)) as backup:
                memory.backup(backup)
        records = []
        for row in rows:
            payload = json.loads(row['raw_payload'].decode('utf-8-sig'))
            field = {'UserPromptSubmit': 'prompt', 'Stop': 'last_assistant_message'}.get(row['event_name'])
            text = payload.get(field) if field else None
            messages = []
            if isinstance(text, str):
                messages.append(dict(message_id=field, role='user' if field == 'prompt' else 'assistant', text=text,
                                     pointer='/' + field, source_time=payload.get('timestamp'), parent_id=None))
            source = dict(kind='migration', client=row['client'], session_id=row['session_id'],
                          event_name=row['event_name'], event_id='legacy-seq:' + str(row['seq']),
                          turn_id=row['turn_id'], messages=messages, coverage=[row['coverage'], 'attachments_not_downloaded',
                                                                              'event_field_verbatim;embedded_context_not_separated'],
                          legacy_ref={'event_seq': row['seq'], 'received_at': row['received_at'], 'raw_sha256': row['raw_sha256']})
            records.append(store.append(row['raw_payload'], source, migration=True)['record_id'])
        store.verify()
        return dict(project_id=reg['project_id'], record_ids=records,
                    snapshot_path=snapshot.relative_to(store.vault).as_posix(), source_fingerprint=fingerprint,
                    legacy_preserved=True, separate_backup=False)
    finally:
        memory.close()
