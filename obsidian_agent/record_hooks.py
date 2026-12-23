"""Project-bound lifecycle collection, independent of a particular chat."""
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.project_identity import auto_context_enabled, auto_save_enabled, require_auto_save
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from obsidian_agent.record_context import build_context
from obsidian_agent.message_origin import _prompt_kind


class RecordHookAdapter:
    def __init__(self, vault, max_chars=8000):
        self.registry = ProjectRegistry(vault)
        self.max_chars = max_chars

    def handle(self, raw, client):
        from obsidian_agent.hook_pilot import _load, MAX_EVENT_BYTES
        if len(raw) > MAX_EVENT_BYTES:
            raise ValueError('Hook event exceeds 1 MiB')
        payload = _load(raw)
        event = payload.get('hook_event_name')
        if event not in ('SessionStart', 'UserPromptSubmit', 'Stop') or payload.get('stop_hook_active') is True:
            return {}
        cwd = payload.get('cwd', '')
        bound = self.registry.resolve(cwd, client)
        if bound is None:
            return {}
        # Apply submitted checkboxes before capture, but never redirect this event to a new binding.
        from obsidian_agent.project_note import process_project_note
        process_project_note(self.registry.vault)
        reg = self.registry.resolve(cwd, client)
        if reg is None or reg['project_id'] != bound['project_id']:
            return {}
        save = auto_save_enabled(reg)
        restore = auto_context_enabled(reg)
        sid = payload.get('session_id')
        if not isinstance(sid, str) or not sid:
            raise ValueError('Session ID required')
        turn = payload.get('turn_id')
        if turn is not None and (not isinstance(turn, str) or not turn):
            raise ValueError('Invalid turn ID')
        field = {'UserPromptSubmit': 'prompt', 'Stop': 'last_assistant_message'}.get(event)
        text = payload.get(field) if field else None
        coverage = ['lifecycle_only'] if field is None else ['event_text_only' if isinstance(text, str) else 'missing_' + field]
        messages = []
        if isinstance(text, str):
            messages.append(dict(message_id=field, role='user' if event == 'UserPromptSubmit' else 'assistant',
                                 text=text, pointer='/' + field, source_time=payload.get('timestamp'), parent_id=None))
        if turn is None:
            coverage.append('delivery_order_only;retry_ambiguity_preserved')
        coverage.append('attachments_not_downloaded')
        if field:
            coverage.append('event_field_verbatim;embedded_context_not_separated')
        store = RecordStore(self.registry.vault, reg['project_id'])
        # Stable IDs are scoped to client, session and event kind by RecordStore.
        source = dict(kind='hook', client=client, session_id=sid, event_name=event,
                      event_id=payload.get('event_id') or turn, turn_id=turn, messages=messages,
                      coverage=coverage, legacy_ref=None)
        # Preserve only metadata the client actually supplies; do not read transcripts.
        for key in ('conversation_title', 'conversation_url'):
            if isinstance(payload.get(key), str) and payload[key].strip():
                source[key] = payload[key]
        from obsidian_agent.daily_chat import daily_enabled, enqueue, read_note_context
        prompt = (event == 'UserPromptSubmit' and isinstance(text, str) and text.strip()
                  and (client != 'codex' or _prompt_kind(text) == 'conversation'))
        daily = daily_enabled(store.vault)
        delivery = None
        if save and not daily:
            receipt = store.append(raw, source, check_scope=lambda: require_auto_save(store))
            delivery = receipt['record_id']
        elif save and field:
            delivery = enqueue(store, source, raw)
        # Drive has its own opt-in. A context-only project may still need new records.
        if prompt or event == 'Stop':
            from obsidian_agent.sync_events import hook_event
            hook_event(store, reg, event, client, sid)
        result = {}
        if save and not daily:
            try:
                projection = project_records(self.registry.vault, reg['project_id'])
                if projection['conflicts']:
                    result['systemMessage'] = '원문 저장됨. 수동 편집 충돌로 일부 대화 노트 갱신이 보류됐습니다.'
            except (OSError, ValueError):
                result['systemMessage'] = '원문 저장됨. 노트 생성은 실패했습니다. rebuild_record_views로 재시도하세요.'
        if restore and (prompt or (event == 'SessionStart' and not daily)):
            try:
                if daily:
                    context = read_note_context(store.vault, reg['project_id'], sid, client,
                                                query=text, max_chars=self.max_chars, exclude_record_id=delivery)
                else:
                    context = build_context(store.vault, reg['project_id'], self.max_chars,
                                            query=text, exclude_record_id=delivery)
                if context['text'] and auto_context_enabled(self.registry.get(reg['project_id'])):
                    result['hookSpecificOutput'] = {'hookEventName': event, 'additionalContext': context['text']}
            except (OSError, ValueError):
                if daily:
                    prefix = '입력은 저장 대기 중입니다. ' if save else ''
                    result['systemMessage'] = prefix + '이전 대화 조회를 다음 질문에 다시 시도합니다.'
                else:
                    result.setdefault('systemMessage', ('원문 저장됨. ' if save else '') + '이전 대화 조회에 실패했습니다.')
        if save and not daily and field and (not isinstance(text, str) or not text.strip()):
            result['systemMessage'] = '이벤트 본문 누락: 불완전 기록입니다. 전사 파일은 읽지 않았습니다.'
        return result
