"""Experimental decoded-response capture. Never infer complete Chat coverage."""
import argparse
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from obsidian_agent.conversations import MAX_INPUT_BYTES, _object
from obsidian_agent.project_identity import auto_save_enabled, require_auto_save
from obsidian_agent.record_context import build_context
from obsidian_agent.record_io import atomic, digest, encoded, now, read_json
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from obsidian_agent.shared_work import project_lock

UUID = r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
DETAIL = re.compile(rf'/api/organizations/({UUID})/chat_conversations/({UUID})')
COVERAGE = ['observed_snapshots_only', 'decoded_response_body', 'answer_finality_unknown',
            'attachments_not_downloaded', 'history_and_streams_not_collected']


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(UUID, value):
        raise ValueError('Expected canonical UUID')
    return str(uuid.UUID(value))


def response_identity(url):
    parsed = urlsplit(url)
    match = DETAIL.fullmatch(parsed.path)
    if (parsed.scheme != 'https' or parsed.netloc != 'claude.ai'
            or parsed.fragment or not match):
        raise ValueError('Not a Claude conversation detail response')
    return match.groups()


def parse_snapshot(raw, expected_chat, expected_project):
    return _snapshot(raw, expected_chat, expected_project)[1]


def _snapshot(raw, expected_chat, expected_project):
    if not isinstance(raw, bytes) or len(raw) > MAX_INPUT_BYTES:
        raise ValueError('Expected at most 32 MiB of decoded response bytes')
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=_object,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite JSON')))
    except (UnicodeError, RecursionError) as exc:
        raise ValueError('Invalid UTF-8 JSON snapshot') from exc
    if not isinstance(data, dict) or data.get('uuid') != expected_chat:
        raise ValueError('Conversation identity mismatch')
    # Deliberately strict candidate schema. Missing project identity never falls
    # back to the active screen, title, user text, or previously selected project.
    if data.get('project_uuid') != expected_project:
        raise ValueError('Project identity missing or not selected')
    if not isinstance(data.get('chat_messages'), list):
        raise ValueError('Unsupported conversation schema')
    result, seen = [], set()
    for position, item in enumerate(data['chat_messages']):
        if not isinstance(item, dict):
            raise ValueError('Invalid message')
        mid = identifier(item.get('uuid'))
        if mid in seen:
            raise ValueError('Duplicate message UUID')
        seen.add(mid)
        role = {'human': 'user', 'assistant': 'assistant'}.get(item.get('sender'))
        if role is None:
            raise ValueError('Unsupported message role')
        content = item.get('content', [])
        if not isinstance(content, list) or any(not isinstance(c, dict) for c in content):
            raise ValueError('Unsupported message content')
        blocks = [c for c in content if c.get('type') == 'text']
        if any(not isinstance(c.get('text'), str) for c in blocks):
            raise ValueError('Invalid text block')
        text = item.get('text')
        if text is None:
            if not content:
                raise ValueError('Message has neither text nor content')
            text = ''.join(c['text'] for c in blocks)
        if not isinstance(text, str):
            raise ValueError('Invalid message text')
        result.append(dict(message_id=mid, role=role, text=text,
                           pointer=f'/chat_messages/{position}',
                           source_time=item.get('created_at'), parent_id=item.get('parent_message_uuid'),
                           message_revision=digest(encoded(item))))
    title = data.get('name')
    return title.strip() if isinstance(title, str) and 0 < len(title.strip()) <= 500 else None, result


class DesktopChat:
    client = 'claude-desktop-chat'
    kind = 'desktop_snapshot'
    coverage = COVERAGE

    def __init__(self, vault, project_id):
        self.store = RecordStore(vault, project_id)

    def binding(self):
        path = self.store._path('desktop-chat-binding.json')
        value = read_json(path) if path.exists() else None
        if value:
            if value.get('schema') != 1:
                raise ValueError('Unsupported Desktop Chat binding')
            identifier(value.get('organization_id'))
            identifier(value.get('claude_project_id'))
        return value

    def bind(self, organization_id, claude_project_id):
        organization_id, claude_project_id = identifier(organization_id), identifier(claude_project_id)
        with project_lock(self.store.vault, '_desktop_capture'):
            old = self.binding()
            if old:
                if (old['organization_id'], old['claude_project_id']) == (organization_id, claude_project_id):
                    return old
                raise ValueError('Unbind the existing source before changing projects')
            for reg in self.store.registry.list():
                other = DesktopChat(self.store.vault, reg['project_id']).binding()
                if other and (other['organization_id'], other['claude_project_id']) == (organization_id, claude_project_id):
                    raise ValueError('Claude project is already bound to another recording project')
            value = dict(schema=1, organization_id=organization_id,
                         claude_project_id=claude_project_id, bound_at=now())
            atomic(self.store._path('desktop-chat-binding.json'), encoded(value))
            return value

    def unbind(self):
        with project_lock(self.store.vault, '_desktop_capture'):
            self.store._path('desktop-chat-binding.json').unlink(missing_ok=True)
        return {'bound': False, 'existing_records_preserved': True}

    def accepts_url(self, url):
        try:
            binding = self.binding()
            return bool(binding and auto_save_enabled(self.store.registry.get(self.store.project_id))
                        and response_identity(url)[0] == binding['organization_id'])
        except ValueError:
            return False

    def ingest(self, url, raw):
        with project_lock(self.store.vault, '_desktop_capture'):
            binding = self.binding()
            if not binding or not self.accepts_url(url):
                raise ValueError('Response is outside enabled recording scope')
            org, chat = response_identity(url)
            title, messages = _snapshot(raw, chat, binding['claude_project_id'])
            previous = {}
            for row in self.store.list():
                source = row['source']
                if source['client'] == self.client and source['session_id'] == chat:
                    self.store.read(row['record_id'])
                    for message in source['messages']:
                        previous[message['message_id']] = (message, row['record_id'])
            changed = []
            for message in messages:
                old = previous.get(message['message_id'])
                if old and old[0].get('message_revision') == message['message_revision']:
                    continue
                if old:
                    message['supersedes_record_id'] = old[1]
                changed.append(message)
            source = dict(kind=self.kind, client=self.client, session_id=chat,
                          event_name='ConversationSnapshot', event_id=chat,
                          messages=changed, coverage=self.coverage,
                          organization_id=org, claude_project_id=binding['claude_project_id'],
                          source_url=f'https://claude.ai/chat/{chat}', conversation_url=f'https://claude.ai/chat/{chat}',
                          service='claude')
            if title:
                source['conversation_title'] = title
            receipt = self.store.append(raw, source, check_scope=lambda: require_auto_save(self.store))
            try:
                views = project_records(self.store.vault, self.store.project_id)
            except (OSError, ValueError):
                views = {'error': 'view_generation_failed', 'raw_preserved': True}
            return {'record_id': receipt['record_id'], 'views': views,
                    'coverage': self.coverage, 'live_verified': False}

    def context(self):
        if not self.binding():
            return {'text': '', 'warnings': ['desktop_chat_not_bound']}
        return build_context(self.store.vault, self.store.project_id)

    def status(self):
        rows = [r for r in self.store.list() if r['source']['client'] == 'claude-desktop-chat']
        path = self.store._path('desktop-chat-collector.json')
        collector = read_json(path) if path.exists() else {'state': 'not_started'}
        if collector['state'] in ('observing', 'connecting'):
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(collector['heartbeat_at'])).total_seconds()
            if age > 15 or age < 0:
                collector = dict(collector, state='stale')
        return dict(binding=self.binding(), enabled=auto_save_enabled(self.store.registry.get(self.store.project_id)),
                    snapshot_count=len(rows), last_saved_at=rows[-1]['received_at'] if rows else None,
                    collector=collector,
                    coverage=COVERAGE, live_verified=False, automatic_context_restoration=False,
                    separate_backup_verified=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Experimental Claude Desktop snapshot collector')
    parser.add_argument('--vault', required=True)
    parser.add_argument('--project-id', required=True)
    sub = parser.add_subparsers(dest='command', required=True)
    bind = sub.add_parser('bind')
    bind.add_argument('--organization-id', required=True)
    bind.add_argument('--claude-project-id', required=True)
    for name in ('unbind', 'status', 'context'):
        sub.add_parser(name)
    ingest = sub.add_parser('ingest', help='Explicitly selected decoded response JSON; not an export array')
    ingest.add_argument('--response-url', required=True)
    ingest.add_argument('--file', required=True)
    watch = sub.add_parser('watch')
    watch.add_argument('--port', type=int, required=True)
    watch.add_argument('--target-id')
    args = parser.parse_args(argv)
    try:
        bridge = DesktopChat(args.vault, args.project_id)
        if args.command == 'bind':
            result = bridge.bind(args.organization_id, args.claude_project_id)
        elif args.command == 'ingest':
            with Path(args.file).open('rb') as handle:
                result = bridge.ingest(args.response_url, handle.read(MAX_INPUT_BYTES + 1))
        elif args.command == 'watch':
            from obsidian_agent.desktop_cdp import watch
            return watch(bridge, args.port, args.target_id)
        else:
            result = getattr(bridge, args.command)()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        # No source bodies, endpoint query strings or arbitrary CDP errors in logs.
        print(json.dumps({'error': type(exc).__name__, 'saved': False}), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
