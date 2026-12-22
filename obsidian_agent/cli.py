"""JSON CLI for the same minimal recording services exposed by MCP."""
import argparse
import asyncio
import json
import sys
from pathlib import Path

ALIASES = {
    'project-resolve': 'resolve_recording_project',
    'project-bind': 'select_recording_source',
    'daily-flush': 'flush_daily_chat_notes', 'daily-context': 'read_daily_chat_context',
    'daily-import': 'import_daily_chat_messages',
    'daily-catch-up': 'catch_up_daily_chat',
    'daily-select-source': 'select_daily_chat_source',
    'status': 'get_system_status', 'graph': 'get_note_graph', 'search': 'search_notes',
    'missing-links': 'find_missing_links', 'orphans': 'find_orphan_notes',
    'record-register': 'register_recording_project', 'record-enable': 'set_project_recording',
    'chat-register': 'register_chat_project',
    'chat-history-import': 'import_chat_history', 'chat-history-list': 'list_imported_chat_history',
    'record-status': 'get_recording_status', 'record-projects': 'list_recording_projects',
    'capture-status': 'get_capture_status', 'capture-verify': 'verify_chat_capture',
    'capture-note': 'refresh_capture_note', 'capture-review': 'record_capture_review',
    'drive-backup-targets': 'list_drive_backup_targets',
    'project-note': 'refresh_project_note', 'project-note-preview': 'preview_project_note_changes',
    'project-note-apply': 'apply_project_note_changes',
    'record-list': 'list_records', 'record-read': 'read_record', 'record-import': 'import_project_records',
    'conversation-list': 'list_project_conversations', 'conversation-read': 'read_project_conversation',
    'conversation-sources': 'list_source_conversations',
    'conversation-export': 'export_project_conversations',
    'group-create': 'create_project_group', 'group-list': 'list_project_groups',
    'group-get': 'get_project_group', 'group-update': 'update_project_group',
    'group-delete': 'delete_project_group', 'group-add': 'add_group_member',
    'group-remove': 'remove_group_member', 'group-default': 'set_default_search_group',
    'group-conversations': 'list_group_conversations', 'group-read': 'read_group_conversation',
    'group-search': 'search_group_messages', 'group-context': 'read_group_message_context',
    'group-note': 'refresh_group_note', 'group-note-preview': 'preview_group_note_changes',
    'group-note-apply': 'apply_group_note_changes', 'group-export': 'export_group_settings',
    'group-restore-preview': 'preview_group_restore', 'group-restore': 'restore_group_settings',
    'claude-export-preview': 'preview_claude_export', 'claude-export-import': 'import_selected_claude_records',
    'record-rebuild': 'rebuild_record_views', 'record-context': 'get_recording_context',
    'context-mark': 'mark_project_context', 'topic-create': 'create_project_topic',
    'decision-record': 'record_project_decision', 'links-update': 'update_project_links',
    'migration-preview': 'preview_record_migration', 'migration-apply': 'apply_record_migration',
    'work-list': 'list_shared_work', 'work-context': 'get_work_context', 'work-init': 'initialize_shared_work',
    'work-begin': 'begin_work', 'work-checkpoint': 'checkpoint_work', 'work-handoff': 'handoff_work',
    'context-update': 'update_work_context',
}


def recording_cli(operations, argv=None):
    parser = argparse.ArgumentParser(description='Opt-in Obsidian project recording and native graph')
    parser.add_argument('command', choices=sorted(ALIASES))
    parser.add_argument('--input', help='UTF-8 JSON argument file, or - for standard input')
    args = parser.parse_args(argv)
    try:
        if args.input == '-':
            payload = json.load(sys.stdin)
        else:
            payload = json.loads(Path(args.input).read_text(encoding='utf-8-sig')) if args.input else {}
        if not isinstance(payload, dict):
            raise ValueError('Expected JSON argument object')
        result = operations[ALIASES[args.command]](**payload)
        if asyncio.iscoroutine(result):
            result = asyncio.run(result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print('ERROR: ' + str(exc), file=sys.stderr)
        return 1
