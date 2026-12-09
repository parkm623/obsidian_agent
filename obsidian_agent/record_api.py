"""Application service shared by MCP and CLI."""
from pathlib import Path
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from obsidian_agent.record_io import atomic, checked, recording_lock
from obsidian_agent.project_home import has_project_note, initial_project_text
from obsidian_agent.message_origin import classify_messages
from obsidian_agent.history_scope import scope_review_required, withheld_summary


class RecordingService:
    def __init__(self, vault):
        self.registry = ProjectRegistry(vault)
        self.vault = self.registry.vault

    def register(self, project_root, project_name, clients):
        reg = self.registry.register(project_root, project_name, clients)
        area = self.registry.area(reg['project_id'])
        area.mkdir(parents=True, exist_ok=True)
        with recording_lock(self.vault):
            for filename in ('brief.md', '프로젝트.md'):
                checked(self.vault, area / filename)
            if not has_project_note(area, self.vault):
                atomic(area / '프로젝트.md', initial_project_text().encode())
        return reg

    def read(self, project_id, record_id):
        store = RecordStore(self.vault, project_id)
        receipt, raw = store.read(record_id)
        if scope_review_required(receipt):
            return withheld_summary(receipt)
        classification = classify_messages(store.list())
        return {'receipt': receipt, 'raw_text': raw.decode('utf-8-sig'),
                'message_classification': {msg['message_id']: classification[(record_id, msg['message_id'])]
                                           for msg in receipt['source']['messages']}}

    def list(self, project_id, after_sequence=0):
        rows = RecordStore(self.vault, project_id).list()
        classification = classify_messages(rows)
        return [withheld_summary(row) if scope_review_required(row) else dict(row, message_classification={msg['message_id']: classification[(row['record_id'], msg['message_id'])]
                                                  for msg in row['source']['messages']})
                for row in rows if row['sequence'] > after_sequence]

    def status(self, project_id):
        reg = self.registry.get(project_id)
        store = RecordStore(self.vault, project_id)
        rows = store.list()
        errors = []
        try:
            store.verify()
        except (OSError, ValueError):
            errors.append('record_integrity_error')
        setup_path = store._path('client-setup.json')
        from obsidian_agent.record_io import read_json
        setup = read_json(setup_path) if setup_path.exists() else {'installed_clients': [], 'verified_clients': []}
        from obsidian_agent.desktop_chat import DesktopChat
        from obsidian_agent.mcp_chat import McpChat
        from obsidian_agent.backup_status import get_backup_status
        from obsidian_agent.drive_backup import registration_status
        backup = get_backup_status(self.vault, project_id, rows)
        classification = classify_messages(rows)
        return {'registration': reg, 'record_count': len(rows),
                'content_quality': {'missing_user_bodies': sum(m['role']=='user' and not m['text'].strip()
                    for r in rows for m in r['source']['messages']),
                    'complete_transcript_verified': False},
                'last_saved_at': rows[-1]['received_at'] if rows else None,
                'storage_path': str(store.area), 'client_setup': setup, 'errors': errors,
                'desktop_chat': DesktopChat(self.vault, project_id).status(),
                'mcp_chat': McpChat(self.vault, project_id).status(),
                'coverage': 'received events only; no historical transcripts or attachment binaries',
                'message_classification': {'generated_messages': sum(c['excluded_from_context'] for c in classification.values()),
                                           'originals_preserved': True, 'classification_is_inferred': True},
                'backup': backup,
                'drive_backup': registration_status(self.vault, reg),
                'separate_backup_verified': backup['separate_backup_verified'],
                'restore_test_verified': backup['restore_test_verified']}

    def rebuild(self, project_id, history_by_chat=None):
        result = project_records(self.vault, project_id, history_by_chat=history_by_chat)
        result['index'] = RecordStore(self.vault, project_id).rebuild_index()
        return result
