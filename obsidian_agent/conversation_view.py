"""Deterministic conversation views: no interpretation or generated summaries."""
import re
import posixpath
from datetime import datetime, timezone, timedelta
from obsidian_agent.record_io import digest, encoded
from obsidian_agent.history_scope import scope_review_required
from obsidian_agent.message_origin import LABELS
from obsidian_agent.conversation_excerpts import excerpt_lines
from obsidian_agent.conversation_catalog import (
    group_conversations, iter_conversations, service_name, sort_catalog,
    # Existing imports from conversation_view remain available to clients.
    conversation_key, continuation_groups, current_messages, logical_key, native_claude_chat,
    readable_name, reconciled_records, source_keys, verified_relay_rows,
)


def key_for(record_id, message_id):
    return digest(encoded([record_id, message_id]))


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
    numbering = manifest.setdefault('conversation_message_numbers', {})
    files, messages, catalog = {}, {}, []
    for chat in iter_conversations(store, rows, manifest, classification, grouped):
        entry = chat.entry
        cid, continuations = entry['conversation_id'], entry['continuation_ids']
        note, url, services = entry['note_path'], entry['conversation_url'], entry['services']
        title, title_origin = entry['title'], entry['title_origin']
        records = chat.records
        first = records[0]['source']
        numbers = numbering.setdefault(cid, {})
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
        lines=['---','tags: [conversation-record, record-map]' if chat.has_dialogue else 'tags: [record-internal]',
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
        if chat.retired:
            lines += ['', 'Claude에서 확인한 대화 순서입니다. 첨부만 보낸 경우에는 해당 차례를 표시합니다.']
        if first['kind']=='model_relay':
            lines += ['', 'AI가 MCP로 전달한 기록입니다. 서비스 화면과의 동일성은 미검증입니다.']
        if any(r['source']['kind']=='history_import' for r in records):
            lines += ['', '과거 대화 일부 수집 · 구간 표식이 없는 부분은 순서 미확인입니다.',
                      '선택 범위: 사용자 메시지와 최종 답변. 시스템 메시지·내부 추론·도구 활동은 제외합니다.']
        next_number = max(numbers.values(), default=0) + 1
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
        for logical,items in sorted(chat.versions.items(),key=linked_order):
            current_segment = segment[items[0][0]['record_id']]
            if current_segment != last_segment:
                lines += ['', '## ' + service_name(items[0][0]['source']) + '에서 이어진 대화']
                last_segment = current_segment
            runs = []
            for row, msg in items:
                key = row['record_id'], msg['message_id']
                signature = (msg['text'], key in chat.visible_keys, scope_review_required(row))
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
                key = row['record_id'], msg['message_id']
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
                hidden=key not in chat.visible_keys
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
                if msg['role']=='source' and msg['text'].strip():
                    body=_history_body(msg['text'])
                phase=row['source']['event_name']
                label={'PreparedReply':'출력 예정으로 저장된 답변','PreviousReply':'후속 대화에서 전달된 답변'}.get(phase,'')
                lines += [(label+' · ' if label else '')+timestamp(row,msg),'']
                if revision:
                    lines += ['> [!info]- 이전 버전', '> '+body.replace('\n','\n> ')]
                else:
                    lines += [body]
        lines.extend(excerpt_lines(sorted(chat.pending_pairs,key=lambda item:(item[0]['sequence'],item[1]))))
        if chat.retired:
            # Keep old heading addresses and access to every immutable receipt, without
            # repeating their excerpts, previous answers or missing-body markers.
            lines += ['', '> [!info]- 대조 전 수집 기록의 원본 보기']
            old_headings = {}
            for old in chat.sources:
                if old['record_id'] not in chat.retired:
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
        if chat.has_dialogue:
            catalog.append(entry)
    sort_catalog(catalog, manifest)
    return files,messages,catalog
