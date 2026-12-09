"""Conversation projections for historical captures; originals stay immutable."""
import json
import re
from obsidian_agent.conversations import _fenced
from obsidian_agent.history_scope import scope_review_required
from obsidian_agent.record_io import digest, encoded


def turn_range(row):
    match = re.search(r'(?:^|[-_])turns?[-_](\d+)(?:[-_](\d+))?$', row['source']['event_id'])
    if match and int(match[1]) <= int(match[2] or match[1]):
        return int(match[1]), int(match[2] or match[1])
    return None


def chat_path(area, row, manifest):
    # Freeze the initial path so a later title change cannot fork a conversation.
    url = row['source']['conversation_url']
    paths = manifest.setdefault('history_paths', {})
    if url not in paths:
        title = re.sub(r'[<>:"/\\|?*\[\]#^\x00-\x1f]', ' ', row['source']['conversation_title'])
        title = re.sub(r'\s+', ' ', title).strip(' .')[:48].rstrip(' .') or '대화'
        uid = url.rsplit('/', 1)[-1]
        path = f'{area}/대화/{title} ({uid[:8]}).md'
        if path.casefold() in {p.casefold() for p in paths.values()}:
            path = f'{area}/대화/{title} ({uid}).md'
        paths[url] = path
    return paths[url]


def collapsed(label, lines):
    return ['> [!info]- ' + label] + ['> ' + line if line else '>' for line in lines] + ['']


def render_chat(note, rows, hub, replacements):
    latest = max(rows, key=lambda r: r['sequence'])['source']
    current = [r for r in rows if r['record_id'] not in replacements and not scope_review_required(r)]
    ranges = sorted({turn_range(r) for r in current if turn_range(r) is not None})
    meta = dict(tags=['conversation-record'], conversation_url=latest['conversation_url'],
                title=latest['conversation_title'],
                completeness='partial' if any(r['source']['completeness'] == 'partial' for r in current) else 'unknown',
                complete_transcript_verified=False,
                captured_turn_ranges=[f'{a}-{b}' for a, b in ranges],
                excluded_categories=sorted({c for r in rows for c in r['source'].get('excluded_categories', [])}),
                source_time_verified=False, attachments_collected=False)
    lines = ['---'] + [k + ': ' + json.dumps(v, ensure_ascii=False) for k, v in meta.items()] + ['---', '']
    title = re.sub(r'\s+', ' ', latest['conversation_title'])
    lines += [f'# {title}', '', f'프로젝트: [[{hub}|프로젝트]]', '',
              '원래 대화: ' + latest['conversation_url'], '',
              '> 일부 수집 · 서비스 원문 일치와 전체 수집 미검증. 턴 범위는 전달된 구간 표식이며 누락 없음의 증거가 아닙니다.',
              '> 수집 시각은 원래 발언 날짜가 아닙니다. 첨부·내부 지시·추론·도구 기록은 본문 보존 대상에서 제외합니다.', '']
    messages = {}
    def order(row):
        span = turn_range(row)
        return (span is None, *(span or (0, 0)), row['sequence'])
    for row in sorted(rows, key=order):
        source = row['source']
        span = turn_range(row)
        label = f'턴 {span[0]}–{span[1]}' if span else '순서 미확인 구간'
        for msg in source['messages']:
            key = digest(encoded([row['record_id'], msg['message_id']]))
            heading = f'{label} · {key[:12]}'
            lines += ['## ' + heading, '']
            details = dict(record_id=row['record_id'], message_id=msg['message_id'],
                           raw_path=row['raw_path'], raw_sha256=row['raw_sha256'],
                           received_at=row['received_at'], source_time=msg.get('source_time'),
                           content_kind=source['content_kind'], completeness=source['completeness'],
                           selection_scope=source.get('selection_scope', 'legacy_unspecified'))
            if row['record_id'] in replacements:
                details['superseded_by_record_id'] = replacements[row['record_id']]
            lines += collapsed('출처·수집 정보', _fenced(encoded(details).decode()))
            if scope_review_required(row):
                lines += ['수집 범위 확인 필요: 구형 혼합 수집본은 원본만 보존하고 본문 표시에서 제외합니다.', '']
            elif row['record_id'] in replacements:
                lines += collapsed('이전 수집본 · 이후 버전으로 대체됨', _fenced(msg['text']))
            else:
                lines += _fenced(msg['text']) + ['']
            messages[key] = dict(note_path=note, heading=heading, raw_path=row['raw_path'], raw_sha256=row['raw_sha256'])
    return '\n'.join(lines), messages
