"""Project-scoped model-relayed conversations, not a service transcript reader."""
import re

from obsidian_agent import desktop_relay
from obsidian_agent.record_context import build_context
from obsidian_agent.record_io import atomic, digest, encoded, now, read_json
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from obsidian_agent.project_identity import (
    auto_context_enabled, auto_save_enabled, require_auto_save, resolve_project, valid_service,
)
from obsidian_agent.recording_policy import (
    POLICY_REVISION, daily_bootstrap, daily_instructions, fallback_instructions, guide_instructions, relay_instructions,
)
from obsidian_agent.shared_work import project_lock

CLIENT = 'mcp-chat'
COVERAGE = ['model_relayed_text', 'service_original_unverified',
            'client_supplied_correlation_ids', 'tool_calls_may_be_omitted',
            'attachments_not_collected']


def _key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', value):
        raise ValueError('Use a stable 1..128 character alphanumeric correlation key')
    return value


def _text(value):
    if not isinstance(value, str) or len(value) > 1_000_000:
        raise ValueError('Expected unabridged text of at most 1000000 characters')
    return value


def conversation_metadata(title=None, url=None, service=None):
    from urllib.parse import urlsplit
    result = {}
    if title is not None:
        if not isinstance(title,str) or not title.strip() or len(title)>500:
            raise ValueError('Nonempty observed conversation title required')
        result['conversation_title'] = title.strip()
    if url is not None:
        if not isinstance(url,str) or len(url)>2000 or any(c.isspace() or c in '<>[]()' for c in url):
            raise ValueError('Observed conversation URL required')
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or not parsed.netloc or parsed.username:
            raise ValueError('Observed HTTPS conversation URL required')
        result['conversation_url'] = url
    if service is not None:
        if not valid_service(service):
            raise ValueError('Unsupported service label')
        result['service'] = service
    return result


class McpChat:
    def __init__(self, vault, project_id):
        self.store = RecordStore(vault, project_id)
        self.config_path = self.store._path('mcp-chat.json')

    def instructions(self):
        registration = self.store.registry.get(self.store.project_id)
        if not auto_save_enabled(registration) or not auto_context_enabled(registration):
            return self.guide()['instructions']
        return relay_instructions(self.store.project_id)

    def bootstrap_instructions(self):
        return fallback_instructions(self.store.project_id)

    def daily_instructions(self):
        registration = self.store.registry.get(self.store.project_id)
        if auto_save_enabled(registration) and auto_context_enabled(registration):
            return daily_instructions(self.store.project_id)
        return self.guide()['instructions']

    def guide(self, capture_mode='mcp-chat'):
        if capture_mode not in ('mcp-chat', 'code-hooks'):
            raise ValueError('capture_mode must be mcp-chat or code-hooks')
        registration = self.store.registry.get(self.store.project_id)
        save = auto_save_enabled(registration)
        restore = auto_context_enabled(registration)
        configured = save and self.config_path.exists() and read_json(self.config_path).get('schema') == 1
        enabled = registration['enabled']
        from obsidian_agent.daily_chat import daily_enabled, policy_path
        daily = daily_enabled(self.store.vault)
        if not enabled:
            state = 'stopped'
        elif not save:
            state = 'auto_save_disabled'
        else:
            state = 'active' if configured or capture_mode == 'code-hooks' else 'not_configured'
        instructions = guide_instructions(self.store.project_id, state, capture_mode, daily, auto_context=restore)
        sources = {}
        if enabled:
            sources = (read_json(policy_path(self.store.vault))['sources'].get(self.store.project_id, {})
                       if daily else registration.get('relay_sources', {}))
        bootstraps = {}
        if daily and capture_mode == 'mcp-chat' and (save or restore):
            for service, source in sources.items():
                if not restore and (service != 'claude' or state != 'active'):
                    continue
                if resolve_project(self.store.vault, service, source_project=source, project_id=self.store.project_id):
                    line = daily_bootstrap(service, source)
                    if line:
                        bootstraps[service] = line
        return dict(project_id=self.store.project_id, project_name=registration['project_name'], selected_sources=sources,
                    project_bootstraps=bootstraps, auto_save=save, auto_context=restore,
                    per_turn_services=['claude'] if state == 'active' and 'claude' in bootstraps else [],
                    capture_mode=capture_mode, state=state, recording_ready=state == 'active',
                    relay_required=state == 'active' and capture_mode == 'mcp-chat' and not daily,
                    instructions=instructions, guide_revision=digest(instructions.encode('utf-8')),
                    daily_mode=daily, policy_revision=POLICY_REVISION,
                    automatic_invocation_guaranteed=False, complete_transcript_verified=False)

    def configure(self):
        with project_lock(self.store.vault, '_mcp_chat_' + self.store.project_id):
            if not self.store.registry.get(self.store.project_id)['enabled']:
                raise ValueError('Resume the project before configuring chat')
            if not self.config_path.exists():
                atomic(self.config_path, encoded(dict(schema=1, configured_at=now())))
            config = read_json(self.config_path)
            if config.get('schema') != 1:
                raise ValueError('Unsupported MCP chat configuration')
        return dict(config, project_id=self.store.project_id, instructions=self.bootstrap_instructions(), guide=self.guide(),
                    instructions_optional=True,
                    project_instructions_applied=False, complete_transcript_verified=False)

    def _ready(self):
        require_auto_save(self.store)
        if not self.config_path.exists() or read_json(self.config_path).get('schema') != 1:
            raise ValueError('MCP chat is not configured')

    def _previous(self, conversation, message_id, rows=None):
        for row in reversed(self.store.list() if rows is None else rows):
            source = row['source']
            if source['client'] == CLIENT and source['session_id'] == conversation:
                if any(m['message_id'] == message_id for m in source['messages']):
                    self.store.read(row['record_id'])
                    return row
        return None

    def _append(self, conversation, turn, role, text, phase, metadata=None, *, rows=None):
        mid = role + ':' + turn
        payload = dict(schema=1, conversation_key=conversation, turn_key=turn,
                       role=role, text=text, phase=phase)
        inherited = {}
        if rows is None:
            rows = self.store.list()
        for row in rows:
            src = row['source']
            if src['client']==CLIENT and src['session_id']==conversation:
                inherited.update({k:src[k] for k in ('conversation_title','conversation_url','service') if src.get(k)})
        inherited.update(metadata or {})
        if 'service' not in inherited:
            registration = self.store.registry.get(self.store.project_id)
            if not registration.get('project_root') and registration['clients'] != ['claude']:
                inherited['service'] = registration['clients'][0]
        if inherited:
            payload['conversation'] = inherited
        revision = digest(encoded(payload))
        old = self._previous(conversation, mid, rows)
        desktop = desktop_relay.is_desktop(conversation)
        if old and desktop:
            old_source = old['source']
            # A title observation or delayed draft retry must never create a duplicate
            # or revert a later visible answer relayed with the next input.
            if old_source['messages'][0]['text'] == text:
                return dict(record_id=old['record_id'], message_id=mid)
            if role == 'user':
                raise ValueError('Use a new turn key for a different question')
            if phase == 'PreparedReply':
                later_question = any(r['sequence'] > old['sequence'] and r['source']['client'] == CLIENT
                                     and r['source']['session_id'] == conversation
                                     and r['source']['event_name'] == 'UserMessage' for r in rows)
                if old_source['event_name'] == 'PreviousReply' or later_question:
                    return dict(record_id=old['record_id'], message_id=mid, retained_previous_reply=True)
        if old and old['source']['messages'][0].get('message_revision') == revision:
            return dict(record_id=old['record_id'], message_id=mid)
        if old:
            payload['supersedes_record_id'] = old['record_id']
        raw = encoded(payload)
        message = dict(message_id=mid, role=role, text=text, pointer='/text',
                       source_time=None, parent_id=None, message_revision=revision)
        if old:
            message['supersedes_record_id'] = old['record_id']
        coverage = COVERAGE + (['prepared_reply_not_observed_output'] if phase == 'PreparedReply' else [])
        def check():
            if desktop:
                desktop_relay.require_session(self.store, conversation)
            else:
                require_auto_save(self.store)
        row = self.store.append(raw, dict(kind='model_relay', client=CLIENT, session_id=conversation,
            event_name=phase, event_id=mid + ':' + phase, messages=[message], coverage=coverage, **inherited),
            check_scope=check)
        rows.append(row)
        return dict(record_id=row['record_id'], message_id=mid)

    def _views(self):
        try:
            result = project_records(self.store.vault, self.store.project_id)
            return not bool(result.get('conflicts'))
        except (OSError, ValueError):
            return False

    def sync(self, conversation_key, turn_key, user_text,
             previous_turn_key=None, previous_assistant_text=None,
             conversation_title=None, conversation_url=None, service=None):
        from obsidian_agent.daily_chat import daily_enabled
        desktop = desktop_relay.is_desktop(conversation_key)
        if not desktop and daily_enabled(self.store.vault):
            self._ready()
            return dict(saved=False, skipped='daily_mode', instructions=self.daily_instructions())
        conversation, turn, user_text = _key(conversation_key), _key(turn_key), _text(user_text)
        metadata = conversation_metadata(conversation_title,conversation_url,service)
        if desktop:
            from obsidian_agent.claude_title_watch import CHAT_URL
            if service != 'claude' or not user_text.strip():
                raise ValueError('Claude Desktop requires service=claude and the visible question')
            if conversation_url is not None and not CHAT_URL.fullmatch(conversation_url):
                raise ValueError('Expected an observed Claude chat URL')
        if (previous_turn_key is None) != (previous_assistant_text is None):
            raise ValueError('Previous reply needs both its turn key and visible text')
        if previous_turn_key is not None:
            _key(previous_turn_key); _text(previous_assistant_text)
            if previous_turn_key == turn:
                raise ValueError('Previous turn cannot be the current turn')
            if desktop and not previous_assistant_text.strip():
                raise ValueError('Expected a visible previous answer')
        with project_lock(self.store.vault, '_mcp_chat_' + self.store.project_id):
            self._ready()
            if desktop:
                desktop_relay.require_session(self.store, conversation)
            rows = self.store.list()
            if conversation_url is not None:
                known_urls = {r['source']['conversation_url'] for r in rows
                    if r['source']['client'] == CLIENT and r['source']['session_id'] == conversation
                    and r['source'].get('conversation_url')}
                if known_urls - {conversation_url}:
                    raise ValueError('Conversation key already belongs to another URL')
            if service is not None:
                previous_services = {r['source'].get('service', 'claude') for r in rows
                    if r['source']['client']==CLIENT and r['source']['session_id']==conversation}
                if previous_services - {service}:
                    raise ValueError('Conversation key already belongs to another service; use a new conversation key')
            previous = None
            if previous_turn_key is not None:
                if not self._previous(conversation, 'user:' + previous_turn_key, rows):
                    raise ValueError('Unknown previous turn; do not guess correlation keys')
                if desktop:
                    current = self._previous(conversation, 'user:' + turn, rows)
                    if current and current['source']['messages'][0]['text'] != user_text:
                        raise ValueError('Use a new turn key for a different question')
                previous = self._append(conversation, previous_turn_key, 'assistant',
                                        previous_assistant_text, 'PreviousReply', rows=rows)
            receipt = self._append(conversation, turn, 'user', user_text, 'UserMessage', metadata, rows=rows)
            notes = self._views()
        if desktop:
            # Context was already read with the scoped daily lookup. Never widen it here.
            return dict(receipt, saved=True, notes_updated=notes, previous_reply=previous,
                        coverage=COVERAGE, content_status='present', warnings=[], desktop_relay=True)
        try:
            if auto_context_enabled(self.store.registry.get(self.store.project_id)):
                context = build_context(self.store.vault, self.store.project_id, query=user_text,
                                        exclude_record_id=receipt['record_id'])
            else:
                context = dict(text='', warnings=['auto_context_disabled'])
        except (OSError, ValueError):
            context = dict(text='', warnings=['context_read_failed'])
        return dict(receipt, saved=True, notes_updated=notes, previous_reply=previous,
                    context=context, coverage=COVERAGE,
                    content_status='present' if user_text.strip() else 'missing_or_unknown',
                    warnings=[] if user_text.strip() else ['user_body_not_captured'])

    def reply(self, conversation_key, turn_key, assistant_text):
        from obsidian_agent.daily_chat import daily_enabled
        desktop = desktop_relay.is_desktop(conversation_key)
        if not desktop and daily_enabled(self.store.vault):
            self._ready()
            return dict(saved=False, skipped='daily_mode', instructions=self.daily_instructions())
        conversation, turn, text = _key(conversation_key), _key(turn_key), _text(assistant_text)
        with project_lock(self.store.vault, '_mcp_chat_' + self.store.project_id):
            self._ready()
            if desktop:
                desktop_relay.require_session(self.store, conversation)
                if not text.strip():
                    raise ValueError('Expected the complete prepared answer')
            rows = self.store.list()
            if not self._previous(conversation, 'user:' + turn, rows):
                raise ValueError('Save the current user input before its reply')
            receipt = self._append(conversation, turn, 'assistant', text, 'PreparedReply', rows=rows)
            notes = self._views()
        if desktop:
            receipt['desktop_relay'] = True
        return dict(receipt, saved=True, notes_updated=notes, coverage=COVERAGE +
                    ['prepared_reply_not_observed_output'],
                    content_status='present' if text.strip() else 'missing_or_unknown',
                    warnings=[] if text.strip() else ['assistant_body_not_captured'])

    def status(self):
        rows = [r for r in self.store.list() if r['source']['client'] == CLIENT]
        return dict(configured=self.config_path.exists(),
                    enabled=self.config_path.exists() and auto_save_enabled(self.store.registry.get(self.store.project_id)),
                    received_records=len(rows), last_received_at=rows[-1]['received_at'] if rows else None,
                    project_instructions_applied=None, automatic_invocation_guaranteed=False,
                    complete_transcript_verified=False, coverage=COVERAGE)
