"""Daily note reading and deferred capture for explicitly registered projects."""
import base64
import re
import uuid
from datetime import datetime, timezone, timedelta
from itertools import chain, islice, pairwise
from pathlib import Path

from obsidian_agent.record_io import atomic, checked, digest, encoded, now, read_json, recording_lock
from obsidian_agent.record_store import RecordStore, delivery_id
from obsidian_agent.project_identity import auto_context_enabled, relay_sources, require_auto_save, valid_service
from obsidian_agent.shared_work import project_lock

KST = timezone(timedelta(hours=9))
CHAT_URLS = {'claude':'https://claude.ai/chat/', 'chatgpt':'https://chatgpt.com/c/'}
IMAGE_ONLY = re.compile(r'\[User attached [1-9]\d* images?; image contents were not included\]')


class EarlierMessagesNeeded(ValueError):
    def __init__(self, reason, last_saved_id=None):
        super().__init__(reason)
        self.last_saved_id = last_saved_id


def policy_path(vault):
    return checked(vault, Path(vault) / '.obsidian_agent/daily-chat.json')


def daily_enabled(vault):
    return policy_path(vault).is_file()


def select_source(vault, project_id, service, source_project, *, require_daily=True):
    """Add one explicitly selected source; do not replace an existing project's binding."""
    store = RecordStore(vault, project_id)
    if (not valid_service(service)
            or not isinstance(source_project,str) or not source_project.strip() or len(source_project)>512):
        raise ValueError('Provide the source service and its exact project or workspace ID')
    with recording_lock(store.vault):
        daily = daily_enabled(store.vault)
        if not store.registry.get(project_id)['enabled'] or (require_daily and not daily):
            raise ValueError('An active project in the selected recording mode is required')
        path = policy_path(store.vault)
        if daily:
            policy = read_json(path)
            sources = policy['sources']
        else:
            rows = store.registry.list()
            sources = relay_sources(rows)
        scopes = sources.setdefault(project_id,{})
        if service in scopes and scopes[service] != source_project:
            raise ValueError('This service already has a different selected source project')
        if any(pid != project_id and mapping.get(service)==source_project for pid,mapping in sources.items()):
            raise ValueError('This source project is already assigned to a different Obsidian project')
        added = service not in scopes
        if added:
            scopes[service] = source_project
            if daily:
                atomic(path,encoded(policy))
            else:
                store.registry.bind_relay_source(rows, project_id, scopes)
    return dict(project_id=project_id,service=service,source_project=source_project,added=added)


def _state(store, relative):
    return checked(store.vault, store.vault / '.obsidian_agent/daily-chat' / store.project_id / relative)


def enqueue(store, source, raw):
    # Each local delivery is independent. Stable event IDs make repeated deliveries
    # safe to import even if a previous flush stopped after saving a receipt.
    if not source.get('event_id'):
        source = dict(source, event_id='local-' + uuid.uuid4().hex)
    if source['messages'] and not source['messages'][0].get('source_time'):
        source['messages'][0]['source_time'] = now()
    payload = dict(source=source, raw=base64.b64encode(raw).decode('ascii'))
    path = _state(store, 'pending/' + datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f') + '-' + uuid.uuid4().hex + '.json')
    with store.registry.publication_lock():
        require_auto_save(store)
        atomic(path, encoded(payload))
    return delivery_id(source, digest(raw))


def flush(vault, project_id):
    """Commit deliveries captured before a pause. Only the master stop blocks a flush."""
    from obsidian_agent.record_views import project_records
    store = RecordStore(vault, project_id)
    with project_lock(store.vault, '_daily_flush_' + project_id):
        if not store.registry.get(project_id)['enabled']:
            raise ValueError('Project recording is stopped')
        pending = sorted(_state(store, 'pending').glob('*.json'))
        for path in pending:
            event = read_json(checked(store.vault, path))
            store.append(base64.b64decode(event['raw'], validate=True), event['source'])
        result = project_records(store.vault, project_id)
        if not result['conflicts']:
            for path in pending:
                path.unlink()
        return dict(processed=len(pending), written=result['written'], conflicts=result['conflicts'], warnings=result['warnings'])


def _linked_note(store, catalog, client, session, url, conversation_id):
    from obsidian_agent.conversation_view import service_name, conversation_key
    if conversation_id:
        for chat in catalog:
            if conversation_id in [chat['conversation_id'], *chat.get('continuation_ids', [])]:
                return chat
        raise ValueError('Conversation not found in selected project')
    namespace = service_name(dict(kind='hook',client=client))
    key = digest(encoded([namespace, url or session]))
    for chat in catalog:
        if key in chat.get('source_keys', ()) or (url and chat.get('conversation_url') == url and chat['service']==namespace):
            return chat
    # Previously rendered catalogs indexed only the original chat of a linked note.
    legacy = [chat for chat in catalog if 'source_keys' not in chat]
    if legacy:
        sources = {r['record_id']:r['source'] for r in store.list()}
        for chat in legacy:
            for rid in chat['records']:
                src = sources[rid]
                if key in (conversation_key(src), digest(encoded([service_name(src), src['session_id']]))):
                    return chat


def new_context_key():
    """Correlation key for reads only. It carries no source or transcript identity."""
    return 'ctx-' + uuid.uuid4().hex


def read_note_context(vault, project_id, session, client, *, url=None, conversation_id=None,
                      force=False, state_workspace=None, query='', max_chars=8000, exclude_record_id=None,
                      check_scope=None):
    """Read a linked note or recover project context for a new chat once per KST day."""
    if not isinstance(query, str) or type(max_chars) is not int or not 512 <= max_chars <= 8000:
        raise ValueError('Provide a text query and a context limit of 512..8000 characters')
    store = RecordStore(vault, project_id)
    registration = store.registry.get(project_id)
    if not registration['enabled']:
        raise ValueError('Project recording is stopped')
    if not isinstance(session, str) or not session.strip() or len(session)>512:
        raise ValueError('A stable chat key is required')
    if type(force) is not bool:
        raise ValueError('force must be a boolean')
    if not force and not conversation_id and not auto_context_enabled(registration):
        return dict(already_read=False, text='', context_status='auto_context_disabled')
    native_url = url
    if not native_url and client in CHAT_URLS:
        try:
            native_id = str(uuid.UUID(session))
        except ValueError:
            pass
        else:
            native_url = CHAT_URLS[client] + native_id
    key = digest(encoded([client,native_url or session]))
    marker = _state(store, 'context/' + key + '.json')
    lock_root = store.vault
    if state_workspace is not None:
        workspace = Path(state_workspace)
        if not workspace.is_absolute() or not workspace.is_dir():
            raise ValueError('Configured desktop project workspace is unavailable')
        lock_root = checked(workspace,workspace / '.work/obsidian-context')
        marker = checked(workspace,lock_root / project_id / (key + '.json'))
    with project_lock(lock_root, '_daily_read_' + key):
        day = datetime.now(KST).date().isoformat()
        if auto_context_enabled(registration) and not force and marker.exists() and read_json(marker)['day'] == day:
            return dict(already_read=True, text='')
        manifest_path = store._path('views.json')
        manifest = read_json(manifest_path) if manifest_path.exists() else {}
        catalog = manifest.get('conversations', [])
        chat = _linked_note(store,catalog,client,session,native_url,conversation_id)
        if not chat and native_url and not url:
            # Claude Code session IDs can also be UUIDs, without a Desktop chat URL.
            chat = _linked_note(store,catalog,client,session,None,conversation_id)
        from obsidian_agent.project_home import project_note_path
        path = checked(store.area, store.vault / chat['note_path']) if chat else project_note_path(store.vault,store.area)
        available = path and path.is_file()
        body = path.read_text(encoding='utf-8') if available else ''
        automatic = not conversation_id and (not chat or bool(query))
        if chat:
            generated, _, memo = body.partition('<!-- end-record-view -->')
            # The generated part also contains superseded messages, automatic prompts
            # and sometimes this turn if a flush just finished. Use filtered rows.
            excerpt = ''
            if not automatic:
                recent = generated.split('> [!info]- 대조 전 수집 기록')[0].rstrip()
                excerpt = recent[-1700:]
                excerpt_headings = ('\n## 사용자가 전달한 대화 · ', '\n## 원문 대조 전 대화 · ')
                if any(h in recent for h in excerpt_headings) and not any(h in excerpt for h in excerpt_headings):
                    excerpt = '전달받은 대화 포함 · 서비스 원문 대조 전\n' + excerpt
            memo = memo.strip().removeprefix('## 내 메모').strip()
            if memo:
                excerpt += '\n내 메모\n' + memo[-450:]
        else:
            start = body.find('## 대화 목록')
            excerpt = body[max(start,0):].split('### 이전 자료')[0][:1600]
        rel = path.relative_to(store.vault).as_posix() if available else None
        note = excerpt.strip()
        if rel and not (automatic and chat):
            note = 'Obsidian 노트 원문 발췌 (과거 자료) · ' + rel + '\n' + excerpt
        text = note
        if automatic:
            from obsidian_agent.auto_context import automatic_context
            reserve = min(len(note) + 1, max_chars // 3) if chat and note else 0
            result = automatic_context(store, query, max_chars - reserve, pending_session=(client, session),
                                       exclude_record_id=exclude_record_id, manual=force)
            if result['text']:
                text = result['text']
                if note and (chat or len(text) + len(note) + 1 <= max_chars):
                    text += '\n' + note
        if not text:
            return dict(already_read=False, text='', status='note_unavailable')
        text = text[:max_chars]
        if check_scope is not None:
            check_scope()
        if store.registry.get(project_id) != registration:
            raise ValueError('Project changed during the read')
        if auto_context_enabled(registration):
            atomic(marker,encoded(dict(day=day,note_path=rel,read_at=now(),manual=force)))
        return dict(already_read=False, note_path=rel, text=text)


def _clean_messages(messages):
    if not isinstance(messages, list) or not messages:
        raise ValueError('A nonempty page of original messages is required')
    clean = []
    ids = set()
    for m in messages:
        if not isinstance(m, dict):
            raise ValueError('Invalid source message')
        mid = m.get('message_id')
        if (not isinstance(mid,str) or not mid or len(mid)>512 or mid in ids
                or m.get('role') not in ('user','assistant') or not isinstance(m.get('text'),str)
                or not m['text'].strip()):
            raise ValueError('Unverified or repeated message identity/body')
        ids.add(mid)
        clean.append(dict(message_id=mid, role=m['role'], text=m['text'], source_time=m.get('source_time')))
    return clean


def _join_source_pages(chat_id, pages):
    if not isinstance(pages, list) or not pages or any(not isinstance(p, dict) for p in pages):
        raise ValueError('Expected nonempty source pages')
    if pages[0].get('cursor') is not None:
        raise ValueError('Start from the latest source page')
    seen_ids = set()
    used_cursors = set()
    next_cursor = None
    # Keep separate chunks: collecting a long history must not copy its entire tail per page.
    chunks = []
    for page in pages:
        if page.get('chat_id') != chat_id:
            raise ValueError('Page belongs to another chat')
        older = _clean_messages(page.get('messages'))
        ids = [m['message_id'] for m in older]
        cursor = page.get('cursor')
        if cursor is not None:
            if not isinstance(cursor, str) or not cursor or cursor != next_cursor or cursor in used_cursors:
                raise ValueError('Broken or repeated source cursor')
            used_cursors.add(cursor)
        overlap = len(seen_ids.intersection(ids))
        if overlap:
            # Shared IDs must be an integral suffix of the older window and prefix of the newer one.
            # A wider snapshot can span several windows.
            prefix = islice(chain.from_iterable(reversed(chunks)), overlap)
            if (overlap == len(older) or any(
                    (a['message_id'], a['role'], a['text']) != (b['message_id'], b['role'], b['text'])
                    for a, b in zip(older[-overlap:], prefix, strict=True))):
                raise ValueError('Source windows conflict or did not reach older messages')
        elif chunks and cursor is None:
            raise ValueError('Disjoint windows require the actual source continuation cursor')
        chunks.append(older[:-overlap] if overlap else older)
        seen_ids.update(ids)
        next_cursor = page.get('next_cursor')
        if next_cursor is not None and (not isinstance(next_cursor, str) or not next_cursor or next_cursor in used_cursors):
            raise ValueError('Invalid source continuation')
    return [m for chunk in reversed(chunks) for m in chunk], next_cursor


def catch_up_dialogue(vault, project_id, service, source_project, chat_id, title, pages, starts_at_first=False,
                      *, hidden_tab=None, visible_excerpt=None):
    """Use the native source first. A hidden ChatGPT tab may extend an exhausted, unmatched window."""
    if visible_excerpt is not None and (pages != [] or hidden_tab is not None or starts_at_first):
        raise ValueError('Submit visible excerpts separately from contiguous source pages')
    if pages == [] and hidden_tab is None and not starts_at_first:
        store, chat_id, url = _selected_chat(vault, project_id, service, source_project, chat_id, title)
        if visible_excerpt is not None:
            return _save_excerpt(store, service, source_project, chat_id, url, title, visible_excerpt)
        _, stored, _ = _source_history(store, service, chat_id, url, title)
        last = stored[-1][1] if stored else {}
        return dict(status='checkpoint', saved=0, conversation_url=url, saved_message_count=len(stored),
                    last_saved_message_id=last.get('observed_message_id') or last.get('message_id'),
                    last_saved_role=last.get('role'), last_saved_source_time=last.get('source_time'))
    native, cursor = _join_source_pages(chat_id, pages)
    if starts_at_first and cursor is not None:
        raise ValueError('Older source pages remain')
    args = vault, project_id, service, source_project, chat_id, title
    try:
        result = import_dialogue(*args, native, starts_at_first)
    except EarlierMessagesNeeded as exc:
        waiting = dict(status='need_older', saved=0, next_cursor=cursor, last_saved_message_id=exc.last_saved_id,
                       oldest_source_message_id=native[0]['message_id'], latest_source_message_id=native[-1]['message_id'])
        if cursor is not None:
            return waiting
        if hidden_tab is None:
            return _retain_observed_pairs(args,native,waiting)
        if (service != 'chatgpt' or not isinstance(hidden_tab, dict)
                or hidden_tab.get('url') != CHAT_URLS['chatgpt'] + chat_id
                or hidden_tab.get('latest_message_id') != native[-1]['message_id']):
            raise ValueError('Dedicated tab does not show the same chat and latest source message')
        older = hidden_tab.get('pages')
        if (not isinstance(older, list) or not older or any(not isinstance(p, dict)
                or p.get('cursor') is not None or p.get('next_cursor') is not None for p in older)):
            raise ValueError('Dedicated tab requires overlapping visible windows')
        first = hidden_tab.get('starts_at_first', False)
        if type(first) is not bool:
            raise ValueError('Expected a verified first-message flag')
        combined, _ = _join_source_pages(chat_id, [dict(chat_id=chat_id,messages=native), *older])
        try:
            result = import_dialogue(*args, combined, first, includes_hidden_tab=True)
        except EarlierMessagesNeeded as gap:
            return _retain_observed_pairs(args,combined,dict(waiting,last_saved_message_id=gap.last_saved_id))
    return dict(status='matched', **result)


def _selected_chat(vault, project_id, service, source_project, chat_id, title):
    store = RecordStore(vault, project_id)
    require_auto_save(store)
    policy = read_json(policy_path(store.vault))
    if (not valid_service(service) or not source_project
            or policy['sources'].get(project_id, {}).get(service) != source_project):
        raise ValueError('Source project is not selected')
    if isinstance(chat_id, str) and re.fullmatch(r'ctx-[0-9a-f]{32}', chat_id):
        raise ValueError('A context lookup key cannot identify a source chat')
    url = None
    if service in CHAT_URLS:
        chat_id = str(uuid.UUID(chat_id))
        url = CHAT_URLS[service] + chat_id
    elif not isinstance(chat_id,str) or not chat_id.strip() or len(chat_id)>512 or chat_id.strip()!=chat_id:
        raise ValueError('Stable source chat ID required')
    elif chat_id.startswith('https://'):
        from obsidian_agent.mcp_chat import conversation_metadata
        url = conversation_metadata(url=chat_id)['conversation_url']
    if not title.strip() or len(title)>500:
        raise ValueError('Observed title required')
    return store, chat_id, url


def _source_history(store, service, chat_id, url, title):
    from obsidian_agent.conversation_view import group_conversations, current_messages, native_claude_chat, service_name
    rows = store.list()
    def same_chat(src):
        if url and src.get('conversation_url'):
            return src['conversation_url'] == url and service_name(src).lower()==service
        return ((src['client'] == service and src['session_id'] == chat_id)
                or (service == 'claude' and native_claude_chat(src) == chat_id))
    groups = group_conversations(rows, {}).values()
    group = next((g for g in groups if any(same_chat(r['source']) for r in g)), [])
    if url and not group and any(service_name(r['source']).lower()==service and
                         r['source'].get('conversation_title')==title and not r['source'].get('conversation_url')
                         for r in rows):
        raise ValueError('Existing note with unconfirmed source URL; check before importing')
    stored = [(r['source'],m) for _,r,m in current_messages(group) if m['role'] in ('user','assistant')]
    return group, stored, groups


def _save_excerpt(store, service, source_project, chat_id, url, title, excerpt):
    from obsidian_agent.conversation_excerpts import excerpt_state, validate_excerpt
    day, pairs = validate_excerpt(excerpt)
    with project_lock(store.vault, '_mcp_chat_' + store.project_id):
        group, _, groups = _source_history(store, service, chat_id, url, title)
        _, known = excerpt_state(group)
        fresh = [p for p in pairs if known.match(day,p) is None]
        if fresh:
            if service == 'claude':
                from obsidian_agent.desktop_relay import check_unbound_overlap
                check_unbound_overlap(groups, {(p['question'], p['answer']) for p in fresh})
            payload = dict(service=service,source_project=source_project,chat_id=chat_id,date=day,pairs=fresh)
            store.append(encoded(payload),dict(kind='conversation_metadata',client=service,service=service,
                session_id=chat_id,event_name='VisibleChatExcerpt',event_id=digest(encoded(pairs)),
                conversation_url=url,conversation_title=title,messages=[],excerpt_date=day,pairs=fresh,
                coverage=['model_relayed_visible_pairs','continuity_unverified','attachments_not_collected']),
                check_scope=lambda: require_auto_save(store))
        return dict(status='excerpt_checked',new_pairs=len(fresh),conversation_url=url,
                    source_continuity_verified=False)


def _retain_observed_pairs(args, messages, waiting):
    """An exhausted reader can preserve dated, complete pairs while the historic gap stays open."""
    dated = {}
    for q,a in zip(messages,messages[1:]):
        if q['role'] != 'user' or a['role'] != 'assistant' or IMAGE_ONLY.fullmatch(q['text']):
            continue
        value = q.get('source_time')
        try:
            stamp = (datetime.fromtimestamp(value,timezone.utc) if type(value) in (int,float)
                     else datetime.fromisoformat(value))
            if stamp.utcoffset() is None:
                continue
            day = stamp.astimezone(KST).date().isoformat()
        except (ValueError,TypeError,OverflowError,OSError):
            continue
        dated.setdefault(day,[]).append(dict(question=q['text'],answer=a['text'],
                                            question_id=q['message_id'],answer_id=a['message_id']))
    if dated:
        _,_,service,source_project,_,title = args
        store,chat_id,url = _selected_chat(*args)
        waiting['new_pairs'] = 0
        for day,pairs in dated.items():
            result = _save_excerpt(store,service,source_project,chat_id,url,title,dict(date=day,pairs=pairs))
            waiting['new_pairs'] += result['new_pairs']
    return waiting


def import_dialogue(vault, project_id, service, source_project, chat_id, title, messages, starts_at_first=False,
                    *, includes_hidden_tab=False):
    """Import a contiguous window of visible messages from one selected source chat."""
    store, chat_id, url = _selected_chat(vault, project_id, service, source_project, chat_id, title)
    clean = _clean_messages(messages)
    with project_lock(store.vault, '_mcp_chat_' + project_id):
        group, stored, groups = _source_history(store, service, chat_id, url, title)
        old = [m for _,m in stored]
        start = 0
        if old:
            def matches(a,b):
                return (a['role'],a['text']) == (b['role'],b['text'])
            # Prefer actual service identifiers. Older relay keys need an unambiguous
            # boundary supported by the last two visible messages.
            tail_ids = {old[-1]['message_id'], old[-1].get('observed_message_id')}
            anchors = [i for i,m in enumerate(clean) if m['message_id'] in tail_ids and matches(old[-1],m)]
            legacy_boundary = (not old[-1].get('observed_message_id')
                               and stored[-1][0]['event_name'] != 'DailyVisibleDialogue')
            if not anchors and legacy_boundary and len(old)>=2:
                anchors = [i for i in range(1,len(clean)) if matches(old[-2],clean[i-1]) and matches(old[-1],clean[i])]
            # The ChatGPT history reader labels an image-only prompt. The old relay
            # stored an empty question. Require both its exact answer and the
            # preceding question in the same positions to identify this boundary.
            if (not anchors and legacy_boundary and service=='chatgpt' and len(old)>=4
                    and all(source['kind']=='model_relay' for source,_ in stored[-4:])
                    and [m['role'] for m in old[-4:]]==['user','assistant','user','assistant']
                    and not old[-2]['text'] and old[-4]['text'].strip()):
                anchors = [i for i in range(3,len(clean)) if clean[i-1]['role']=='user'
                           and IMAGE_ONLY.fullmatch(clean[i-1]['text']) and clean[i-2]['role']=='assistant'
                           and matches(old[-1],clean[i]) and matches(old[-4],clean[i-3])]
            if len(anchors)!=1:
                raise EarlierMessagesNeeded('No unique overlap with the last stored message; fetch a wider original window',
                                            old[-1].get('observed_message_id') or old[-1]['message_id'])
            start = anchors[0]+1
        elif not starts_at_first or group and any(r['source']['messages'] for r in group):
            raise EarlierMessagesNeeded('First visible source message or a verified overlap required')
        new = clean[start:]
        if service=='chatgpt' and any(m['role']=='user' and IMAGE_ONLY.fullmatch(m['text']) for m in new):
            raise ValueError('Attachment-only question has no captured original text; report the gap')
        if not new:
            return dict(saved=0, conversation_url=url)
        if service == 'claude':
            from obsidian_agent.desktop_relay import check_unbound_overlap
            pairs = {(q['text'], a['text']) for q, a in pairwise(chain(old[-1:], new))
                     if q['role'] == 'user' and a['role'] == 'assistant'}
            check_unbound_overlap(groups, pairs)
        stored_ids = {key for m in old for key in (m['message_id'], m.get('observed_message_id'))}
        if stored_ids.intersection(m['message_id'] for m in new):
            raise ValueError('Conflicting existing message IDs; check selected branch')
        for i,m in enumerate(new):
            m['pointer'] = f'/messages/{i}/text'
        payload = dict(source_project=source_project, conversation_url=url, title=title, messages=new)
        coverage = ['visible_dialogue_only', 'attachments_not_downloaded']
        if includes_hidden_tab:
            coverage.append('includes_dedicated_tab_transcript')
            payload['collection'] = 'native_history_and_dedicated_tab'
        store.append(encoded(payload),dict(kind='import', client=service, service=service, session_id=chat_id,
                     event_name='DailyVisibleDialogue', event_id=new[-1]['message_id'], messages=new,
                     conversation_title=title,conversation_url=url,coverage=coverage),
                     check_scope=lambda: require_auto_save(store))
        return dict(saved=len(new), conversation_url=url)
