"""Deterministic conversation views: no interpretation or generated summaries."""
import re
import posixpath
from datetime import datetime, timezone, timedelta
from pathlib import Path
from obsidian_agent.record_io import digest, encoded, checked
from obsidian_agent.history_scope import scope_review_required
from obsidian_agent.message_origin import LABELS
from obsidian_agent.conversation_titles import codex_titles
from obsidian_agent.conversation_excerpts import is_excerpt, excerpt_state, excerpt_lines


def key_for(record_id, message_id):
    return digest(encoded([record_id, message_id]))


def service_name(source):
    service = source.get('service') or source['client']
    if source['kind'] in ('history_import', 'desktop_snapshot') or service == 'mcp-chat':
        service = 'claude'
    return {'codex': 'Codex', 'claude': 'Claude', 'chatgpt': 'ChatGPT', 'gemini': 'Gemini'}.get(service, service)


def conversation_key(source):
    # An explicit URL can connect capture methods; titles and guessed keys cannot.
    identity = source.get('conversation_url') or source['session_id']
    namespace = service_name(source) if source.get('conversation_url') else source['client']
    return digest(encoded([namespace, identity]))


def source_keys(sources):
    keys = set()
    for src in sources:
        keys.add(digest(encoded([service_name(src), src['session_id']])))
        if src.get('conversation_url'):
            keys.add(conversation_key(src))
    return sorted(keys)


def native_claude_chat(source):
    if ((source['client'] == 'claude' and source['kind'] == 'import') or
            (source['client'] == 'claude-desktop-chat' and source['kind'] == 'desktop_snapshot')):
        sid = source['session_id'].lower()
        if re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', sid):
            return sid


def verified_relay_rows(rows):
    """Apply a source comparison to the read view, keeping receipt IDs and original text."""
    rows = list(rows)
    verified = {}
    for row in rows:
        src = row['source']
        if (src['kind'] == 'conversation_metadata' and src['event_name'] == 'VerifiedChatOrigin'
                and src['client'] == 'mcp-chat' and src.get('service') == 'chatgpt'
                and re.fullmatch(r'https://chatgpt\.com/c/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',
                                 src.get('conversation_url') or '')):
            for msg in src.get('verified_messages') or ():
                if (isinstance(msg, dict) and msg.get('role') in ('user', 'assistant')
                        and isinstance(msg.get('relay_id'), str) and isinstance(msg.get('native_id'), str)):
                    verified[src['session_id'], msg['role'], msg['relay_id']] = msg
    if not verified:
        return rows
    for i, row in enumerate(rows):
        src = row['source']
        if src['kind'] != 'model_relay' or src['client'] != 'mcp-chat' or src.get('service') not in (None, 'chatgpt'):
            continue
        messages = []
        for original in src['messages']:
            proof = verified.get((src['session_id'], original['role'], original['message_id']))
            if not proof:
                break
            msg = dict(original, observed_message_id=proof['native_id'])
            if proof.get('attachment_only') and not msg['text'].strip():
                msg['content_status'] = 'attachment_only'
            messages.append(msg)
        if messages and len(messages) == len(src['messages']):
            rows[i] = dict(row, source=dict(src, service='chatgpt', messages=messages))
    return rows


def group_conversations(rows, paths):
    """Join only explicit session/URL identities; later metadata keeps existing paths."""
    rows = verified_relay_rows(rows)
    parents = {}
    def root(key):
        parents.setdefault(key, key)
        if parents[key] != key:
            parents[key] = root(parents[key])
        return parents[key]
    def session(source):
        return digest(encoded([source['client'], source['session_id']]))
    for row in rows:
        source = row['source']
        parents[root(conversation_key(source))] = root(session(source))
        native = native_claude_chat(source)
        if native:
            url_key = digest(encoded(['Claude', 'https://claude.ai/chat/' + native]))
            parents[root(url_key)] = root(session(source))
    groups = {}
    for row in rows:
        if row['source']['messages'] or (row['source'].get('conversation_title')
                and row['source']['kind'] in ('conversation_metadata', 'desktop_snapshot', 'hook')):
            groups.setdefault(root(session(row['source'])), []).append(row)
    result = {}
    for records in groups.values():
        if not any(r['source']['messages'] or is_excerpt(r['source']) for r in records):
            continue
        keys = [k for r in records for k in (conversation_key(r['source']), session(r['source']))]
        cid = next((key for key in keys if key in paths), keys[0])
        result[cid] = records
    return result


def readable_name(title):
    title = re.sub(r'[<>:"/\\|?*\[\]#^\x00-\x1f]', ' ', title)
    title = re.sub(r'\s+', ' ', title).strip(' .')[:80].rstrip(' .') or '제목 없는 대화'
    if title.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(10)),*(f'LPT{i}' for i in range(10))}:
        title = '대화 - ' + title
    return title


def continuation_groups(rows, grouped):
    """Resolve explicit receipt-to-receipt links against this project's native chats."""
    owners = {r['record_id']: cid for cid, records in grouped.items() for r in records}
    parents = {}
    def root(cid):
        while cid in parents:
            cid = parents[cid]
        return cid
    for row in rows:
        src = row['source']
        if src['kind'] != 'conversation_link' or src['event_name'] != 'LinkContinuation':
            continue
        child = owners.get(src.get('continuation_record'))
        parent = owners.get(src.get('original_record'))
        if child and parent and child not in parents and child != root(parent):
            parents[child] = parent
    result = {cid: [] for cid in grouped if cid not in parents}
    for child in parents:
        result[root(child)].append(child)
    return result


def map_markdown_prose(text, transform, close_fence=False):
    """Transform prose only, with the same fence/code-span rules as graph extraction."""
    lines, prose, fence = [], [], None
    def flush():
        value = ''.join(prose)
        end = 0
        for match in re.finditer(r'(?<!`)(`+)(?!`)[\s\S]*?(?<!`)\1(?!`)', value):
            lines.extend((transform(value[end:match.start()]), match[0]))
            end = match.end()
        lines.append(transform(value[end:]))
        prose.clear()
    for line in text.splitlines(keepends=True):
        match = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line.rstrip('\r\n'))
        if fence:
            lines.append(line)
            if match and match[1][0] == fence[0] and len(match[1]) >= len(fence) and not match[2].strip():
                fence = None
        elif match and (match[1][0] != '`' or '`' not in match[2]):
            flush()
            fence = match[1]
            lines.append(line)
        else:
            prose.append(line)
    flush()
    if fence and close_fence:
        lines.append('\n' + fence + '\n')
    return ''.join(lines)


def display_text(text):
    """Keep readable Markdown and code; quoted links/HTML do not control the vault."""
    def escape(value):
        return value.replace('<', '&lt;').replace('[[', '\\[\\[').replace(']]', '\\]\\]').replace('![', '\\![')
    return map_markdown_prose(text, escape, close_fence=True).rstrip()


def timestamp(row, message=None):
    value = (message or {}).get('source_time')
    label = '발언'
    try:
        stamp = datetime.fromtimestamp(value, timezone.utc) if type(value) in (int,float) else datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            raise ValueError('no timezone')
    except (ValueError, TypeError, OverflowError, OSError):
        stamp = datetime.fromisoformat(row['received_at'])
        label = '수집'
    return label + ' ' + stamp.astimezone(timezone(timedelta(hours=9))).strftime('%Y-%m-%d %H:%M KST')


def logical_key(row, msg):
    src = row['source']
    native = native_claude_chat(src)
    if native:
        return ('claude-native', native, None, msg['role'], msg['message_id'])
    turn = None if src['kind'] in ('model_relay', 'import', 'history_import') else (
        src.get('turn_id') or src.get('event_id') or row['record_id'])
    return (src['client'], src['session_id'], turn, msg['role'], msg['message_id'])


def reconciled_records(rows):
    """Old deliveries retained as sources after a selected Claude branch was reconciled."""
    retired = set()
    eligible = set()
    for row in rows:
        src = row['source']
        if src['event_name'] == 'ReconciledDesktopTranscript' and native_claude_chat(src):
            retired.update(eligible.intersection(src.get('reconciled_records', [])))
        if src['messages'] and service_name(src) == 'Claude':
            eligible.add(row['record_id'])
    return retired


def current_messages(records):
    """Stable cursor per original message, latest delivery as its provenance."""
    first_positions, latest = {}, {}
    records = verified_relay_rows(records)
    retired = set()
    if any(r['source']['event_name'] == 'ReconciledDesktopTranscript' for r in records):
        for group in group_conversations(records, {}).values():
            retired.update(reconciled_records(group))
    for row in records:
        if row['record_id'] in retired:
            continue
        for i, msg in enumerate(row['source']['messages']):
            key = logical_key(row, msg)
            first_positions.setdefault(key, (row['sequence'], i))
            latest[key] = (row, msg)
    return [(first_positions[key], *item) for key, item in latest.items()]


def _history_body(text):
    # Parse only explicit turn/role labels. Ambiguous chunks stay literal.
    pattern = re.compile(r'^\[turn (\d+)\][ \t]*(?:\r?\n[ \t]*)?(?:\*\*)?(user|assistant|human)(?:\*\*)?\s*:?\s*', re.M | re.I)
    quoted, fence, offset = set(), None, 0
    for line in text.splitlines(keepends=True):
        token = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line.rstrip('\r\n'))
        if fence:
            if token and token[1][0] == fence[0] and len(token[1]) >= len(fence) and not token[2].strip():
                fence = None
            else:
                quoted.add(offset)
        elif token and (token[1][0] != '`' or '`' not in token[2]):
            fence = token[1]
        offset += len(line)
    matches = [match for match in pattern.finditer(text) if match.start() not in quoted]
    if not matches or text[:matches[0].start()].strip():
        return '역할 구분이 확인되지 않은 수집 구간\n\n' + display_text(text)
    parts = []
    for i, match in enumerate(matches):
        body = text[match.end():matches[i+1].start() if i+1<len(matches) else len(text)]
        role = '사용자' if match[2].lower() in ('user','human') else 'AI'
        parts.append('### ' + role + ' · 원본 turn ' + match[1] + '\n\n' +
                     (display_text(body) if body.strip() else '> ' + role + ' 입력 본문을 확보하지 못했습니다.'))
    return '\n\n'.join(parts)


def build_conversations(store, rows, manifest, classification, hub_target):
    paths = manifest.setdefault('conversation_paths', {})
    grouped = group_conversations(rows, paths)
    linked_at = {}
    for row in rows:
        src = row['source']
        if src['kind']=='conversation_link' and src['event_name']=='LinkContinuation':
            for key in ('original_record','continuation_record'):
                linked_at.setdefault(src.get(key),row['sequence'])
    desktop_titles = codex_titles(r['source']['session_id'] for r in rows
                                 if r['source']['client'] == 'codex' and r['source']['kind'] == 'hook')
    numbering = manifest.setdefault('conversation_message_numbers', {})
    area = store.area.relative_to(store.vault).as_posix()
    files, messages, catalog = {}, {}, []
    for cid, continuations in continuation_groups(rows, grouped).items():
        primary = grouped[cid]
        sources = list(primary)
        retired = reconciled_records(primary)
        for child in continuations:
            sources.extend(grouped[child])
            retired.update(reconciled_records(grouped[child]))
        records = [r for r in sources if r['record_id'] not in retired]
        original = [r for r in primary if r['record_id'] not in retired]
        first = original[0]['source']
        service = service_name(first)
        services = list(dict.fromkeys(service_name(r['source']) for r in records))
        visible = [(r,m) for r in records for m in r['source']['messages']
                   if m['role'] in ('user','assistant','source') and
                   not classification[(r['record_id'],m['message_id'])]['excluded_from_context']]
        pending_pairs = []
        for source_id in (cid, *continuations):
            group = grouped[source_id]
            if any(is_excerpt(r['source']) for r in group):
                pending_pairs.extend(excerpt_state(group)[0])
        has_dialogue = bool(visible or pending_pairs)
        visible_keys = {key_for(r['record_id'],m['message_id']) for r,m in visible}
        title = next((r['source']['conversation_title'] for r in reversed(original) if r['source'].get('conversation_title')), None)
        if first['client'] == 'codex' and first['session_id'] in desktop_titles:
            title = desktop_titles[first['session_id']]
        if not title:
            title = manifest.get('files', {}).get(paths.get(cid), {}).get('service_title')
        title_origin = '원래 제목'
        if not title:
            title = next((m['text'].strip().splitlines()[0][:80] for r,m in visible if m['role']=='user' and m['text'].strip()), None)
            title_origin = '첫 발화로 표시' if title else '제목 미수집'
        if not title:
            title = '제목 없는 ' + service + ' 대화'
        title = readable_name(title)
        url = next((r['source']['conversation_url'] for r in reversed(original) if r['source'].get('conversation_url')), None)
        native = native_claude_chat(first)
        if not url and native:
            url = 'https://claude.ai/chat/' + native
        pending = bool(manifest.get('claude_project_list') and service == 'Claude' and first['kind'] == 'model_relay' and not url)
        if has_dialogue and '/.obsidian_agent/보조 기록/' in paths.get(cid, ''):
            del paths[cid]  # A formerly generated-only session now has real conversation.
        if cid not in paths:
            folder = ('연결 대기' if pending else '대화') if has_dialogue else '.obsidian_agent/보조 기록'
            used = {p.casefold() for p in paths.values()}
            candidate = f'{area}/{folder}/{title}.md'
            number = 2
            while candidate.casefold() in used or checked(store.vault,store.vault/candidate).exists():
                candidate = f'{area}/{folder}/{title} ({service} {number}).md'
                number += 1
            paths[cid] = candidate
        note = paths[cid]
        numbers = numbering.setdefault(cid,{})
        versions = {}
        for row in records:
            for msg in row['source']['messages']:
                logical = logical_key(row,msg)
                versions.setdefault(logical,[]).append((row,msg))
        # Pair known hook/relay turns, retaining first occurrence order for turns.
        def turn_identity(row,msg):
            src = row['source']
            if src['kind']=='model_relay':
                turn = msg['message_id'].split(':',1)[-1]
            else:
                turn = src.get('turn_id') or str(row['sequence'])
            return src['client'], src['session_id'], turn
        turn_order, turn_sequence = {}, {}
        for row in records:
            for msg in row['source']['messages']:
                turn = turn_identity(row,msg)
                turn_order.setdefault(turn,len(turn_order))
                turn_sequence.setdefault(turn,row['sequence'])
        def order(item):
            row,msg=item[1][0]
            if row['source']['kind']=='history_import':
                span=re.search(r'(?:^|[-_])turns?[-_](\d+)(?:[-_](\d+))?$',row['source'].get('event_id',''))
                return (0,int(span[1]) if span else 10**10,row['sequence'])
            if row['source']['kind']=='import':
                return (1,turn_order[turn_identity(row,msg)],row['source']['messages'].index(msg))
            return (1,turn_order[turn_identity(row,msg)],0 if msg['role']=='user' else 1)
        lines=['---','tags: [conversation-record, record-map]' if has_dialogue else 'tags: [record-internal]',
               'complete_transcript_verified: false','---','', '# '+title,'',
               f'프로젝트: [[{hub_target}|프로젝트 대화 목록]]','',
               f'사용한 AI: {" · ".join(services)} · 제목: {title_origin}',
               timestamp(min(records,key=lambda r:r['sequence']))+' — '+timestamp(max(records,key=lambda r:r['sequence'])),'',
               '> [!info]- 출처·수집 범위',
               '> 수집된 범위만 표시합니다. 미수집 대화·첨부는 포함되지 않습니다.']
        if url:
            lines += ['', '원래 대화: '+url]
        for child in continuations:
            source = grouped[child]
            child_url = next((r['source']['conversation_url'] for r in reversed(source) if r['source'].get('conversation_url')), '')
            lines += ['', '이어진 대화: ' + service_name(source[0]['source']) + (' · ' + child_url if child_url else '')]
        if retired:
            lines += ['', 'Claude에서 확인한 대화 순서입니다. 첨부만 보낸 경우에는 해당 차례를 표시합니다.']
        if first['kind']=='model_relay':
            lines += ['', 'AI가 MCP로 전달한 기록입니다. 서비스 화면과의 동일성은 미검증입니다.']
        if any(r['source']['kind']=='history_import' for r in records):
            lines += ['', '과거 대화 일부 수집 · 구간 표식이 없는 부분은 순서 미확인입니다.',
                      '선택 범위: 사용자 메시지와 최종 답변. 시스템 메시지·내부 추론·도구 활동은 제외합니다.']
        missing=0
        next_number = max(numbers.values(), default=0) + 1
        visible_count = 0
        segment = {r['record_id']: i for i,part in enumerate([cid, *continuations]) for r in grouped[part]}
        joins = [min((linked_at[r['record_id']] for r in grouped[part] if r['record_id'] in linked_at),default=None)
                 for part in (cid,*continuations)]
        def linked_order(item):
            row,msg = item[1][0]
            part = segment[row['record_id']]
            seq = turn_sequence[turn_identity(row,msg)]
            # Keep the original blocks, then append new turns in receipt order across providers.
            if joins[part] is not None and seq > joins[part]:
                return seq,part,order(item)
            return (joins[part] or 0) if part else 0,part,order(item)
        last_segment = 0
        for logical,items in sorted(versions.items(),key=linked_order):
            current_segment = segment[items[0][0]['record_id']]
            if current_segment != last_segment:
                lines += ['', '## ' + service_name(items[0][0]['source']) + '에서 이어진 대화']
                last_segment = current_segment
            runs = []
            for row, msg in items:
                key = key_for(row['record_id'], msg['message_id'])
                signature = (msg['text'], key in visible_keys, scope_review_required(row))
                if not runs or signature != runs[-1][0]:
                    runs.append((signature, []))
                runs[-1][1].append((row, msg))
            # Use the most recent provenance, with the first delivery's heading.
            for _, deliveries in runs:
                first_row, first_msg = deliveries[0]
                first_key = key_for(first_row['record_id'], first_msg['message_id'])
                if first_key not in numbers:
                    numbers[first_key] = next_number
                    next_number += 1
            for revision, (_, deliveries) in enumerate([runs[-1]] + runs[:-1]):
                row, msg = deliveries[-1]
                key=key_for(row['record_id'],msg['message_id'])
                role={'user':'사용자','assistant':service_name(row['source']),'source':'수집 구간'}.get(msg['role'],'보조 기록')
                first_row, first_msg = deliveries[0]
                number = numbers[key_for(first_row['record_id'], first_msg['message_id'])]
                heading=f'{number}. {role}'
                if row['source']['event_name'] == 'ReconciledDesktopTranscript':
                    heading = f"발화 {msg['branch_position']} · {role}"
                for delivery, delivered in deliveries:
                    receipt = key_for(delivery['record_id'], delivered['message_id'])
                    messages[receipt] = dict(note_path=note, heading=heading,
                        raw_path=delivery['raw_path'], raw_sha256=delivery['raw_sha256'])
                withheld=scope_review_required(row)
                hidden=key not in visible_keys
                if not hidden and not revision:
                    visible_count += 1
                lines += ['', ('### ' if hidden or revision else '## ')+heading,'']
                if hidden:
                    kind = classification[(row['record_id'],msg['message_id'])]['kind']
                    lines += ['> [!info]- '+LABELS.get(kind,'자동 생성·보조 기록')+' (대화 목록과 기본 인계에서 제외)',
                              '> '+display_text(msg['text']).replace('\n','\n> ')]
                    continue
                if withheld:
                    lines += ['수집 범위 확인 필요: 구형 혼합 수집본은 원본만 보존하고 본문 표시에서 제외합니다.']
                    continue
                body=display_text(msg['text']) if msg['text'].strip() else '> '+('사용자 입력' if msg['role']=='user' else '답변')+' 본문을 확보하지 못했습니다.'
                if not msg['text'].strip() and msg.get('content_status') == 'attachment_only':
                    body = '> 첨부만 보낸 메시지입니다.'
                elif not msg['text'].strip() and msg.get('content_status') == 'no_visible_text':
                    body = '> Claude에서 별도의 글 본문이 표시되지 않은 차례입니다.'
                elif not msg['text'].strip() and not revision:
                    missing+=1
                if msg['role']=='source' and msg['text'].strip():
                    body=_history_body(msg['text'])
                phase=row['source']['event_name']
                label={'PreparedReply':'출력 예정으로 저장된 답변','PreviousReply':'후속 대화에서 전달된 답변'}.get(phase,'')
                lines += [(label+' · ' if label else '')+timestamp(row,msg),'']
                if revision:
                    lines += ['> [!info]- 이전 버전', '> '+body.replace('\n','\n> ')]
                else:
                    lines += [body]
        lines.extend(excerpt_lines(sorted(pending_pairs,key=lambda item:(item[0]['sequence'],item[1]))))
        if retired:
            # Keep old heading addresses and access to every immutable receipt, without
            # repeating their excerpts, previous answers or missing-body markers.
            lines += ['', '> [!info]- 대조 전 수집 기록의 원본 보기']
            old_headings = {}
            for old in sources:
                if old['record_id'] not in retired:
                    continue
                for msg in old['source']['messages']:
                    key = key_for(old['record_id'], msg['message_id'])
                    heading = manifest.get('messages', {}).get(key, {}).get('heading', '이전 출처 ' + key[:16])
                    messages[key] = dict(note_path=note, heading=heading, raw_path=old['raw_path'], raw_sha256=old['raw_sha256'])
                    old_headings.setdefault(heading, set()).add(old['raw_path'])
            for heading, raw_paths in old_headings.items():
                lines += ['>', '> ## ' + heading]
                for path in sorted(raw_paths):
                    relative = posixpath.relpath(path, posixpath.dirname(note))
                    lines.append('> [수집 원본](<' + relative + '>)')
        files[note]='\n'.join(lines)+'\n'
        if has_dialogue:
            catalog.append(dict(conversation_id=cid,title=title,title_origin=title_origin,service=service,
                note_path=note,conversation_url=url,link_pending=pending,first_received_at=records[0]['received_at'],
                last_received_at=max(r['received_at'] for r in records),message_count=visible_count,pending_pair_count=len(pending_pairs),missing_bodies=missing,
                services=services,continuation_ids=continuations,source_keys=source_keys(r['source'] for r in sources),
                records=[r['record_id'] for r in sources]))
    catalog.sort(key=lambda c: c['last_received_at'], reverse=True)
    roster = manifest.get('claude_project_list')
    if roster:
        positions = {row['url']: i for i, row in enumerate(roster['chats'])}
        catalog.sort(key=lambda c: (c['link_pending'], positions.get(c['conversation_url'], len(positions))))
    return files,messages,catalog
