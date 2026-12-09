"""Verbatim portions of one source chat whose continuity is still unconfirmed."""
import re
from collections import defaultdict
from datetime import date


def is_excerpt(source):
    return source['kind'] == 'conversation_metadata' and (
        source['event_name'] == 'VisibleChatExcerpt' or
        (source['event_name'] == 'UserProvidedExcerpt' and source['client'] == 'user-excerpt'))


def validate_excerpt(excerpt):
    if not isinstance(excerpt, dict) or set(excerpt) != {'date', 'pairs'}:
        raise ValueError('Pass the observed Korean date and complete visible question/answer pairs')
    day, pairs = excerpt['date'], excerpt['pairs']
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise ValueError('Use the observed date as YYYY-MM-DD')
    if not isinstance(pairs, list) or not pairs:
        raise ValueError('A nonempty list of completed pairs is required')
    ids = set()
    for p in pairs:
        if (not isinstance(p, dict) or set(p) - {'question','answer','question_id','answer_id','missing_image'}
                or not all(isinstance(p.get(k),str) and p[k].strip() for k in ('question','answer'))
                or type(p.get('missing_image',False)) is not bool):
            raise ValueError('Pass the visible user text and final reply verbatim')
        if 'question_id' in p or 'answer_id' in p:
            for k in ('question_id','answer_id'):
                mid = p.get(k)
                if not isinstance(mid,str) or not mid.strip() or len(mid)>512 or mid in ids:
                    raise ValueError('Use distinct observed source IDs for both messages or omit both')
                ids.add(mid)
    return day, pairs


def _text_key(text):
    from obsidian_agent.conversation_view import map_markdown_prose
    return map_markdown_prose(text.replace('\r\n','\n'), lambda prose:
        re.sub(r'\s+', ' ', prose.replace('\\\n','\n').replace('&#x20;', ' '))).strip()


class PairIndex:
    """Consume each matching occurrence at most once within one observed window."""
    def __init__(self):
        self.by_id = {}
        self.by_text = defaultdict(list)
        self.used = set()
        self.size = 0

    def add(self, day, pair, *, undated_sequence=None, position=None):
        if position is None:
            position = self.size
            self.size += 1
        ids = (pair['question_id'],pair['answer_id']) if pair.get('question_id') else None
        if ids:
            self.by_id[ids] = position
        text = (_text_key(pair['question']), _text_key(pair['answer']))
        self.by_text[text].append((position,day,ids,undated_sequence))

    def match(self, day, pair, *, observed_at=None):
        ids = (pair['question_id'],pair['answer_id']) if pair.get('question_id') else None
        pos = self.by_id.get(ids)
        if pos is None:
            text = (_text_key(pair['question']), _text_key(pair['answer']))
            choices = [(n,d,seq) for n,d,other_ids,seq in self.by_text.get(text,())
                       if n not in self.used and not (ids and other_ids)]
            pos = next((n for n,d,_ in choices if d==day),None)
            if pos is None and observed_at is not None:
                later = {n for n,_,seq in choices if seq is not None and seq>observed_at}
                if len(later)==1:
                    pos = later.pop()
        if pos is None or pos in self.used:
            return None
        self.used.add(pos)
        return pos


def excerpt_state(records):
    """One source only. Return dated pending pairs and an index for idempotent retries."""
    from obsidian_agent.conversation_view import current_messages, timestamp
    originals = PairIndex()
    history = [(r,m) for _,r,m in current_messages(records) if m['role'] in ('user','assistant')]
    def native_id(r,m):
        return (m.get('observed_message_id') or
                (m['message_id'] if r['source']['kind'] in ('import','desktop_snapshot') else None))
    for (row,q),(answer_row,a) in zip(history,history[1:]):
        if q['role'] != 'user' or a['role'] != 'assistant':
            continue
        pair = dict(question=q['text'],answer=a['text'],question_id=native_id(row,q),answer_id=native_id(answer_row,a))
        if not pair['answer_id']:
            pair['question_id'] = None
        originals.add(timestamp(row,q).split()[1],pair,
                      undated_sequence=answer_row['sequence'] if q.get('source_time') is None else None)
    entries = [(r,i,p) for r in records if is_excerpt(r['source']) for i,p in enumerate(r['source']['pairs'])]
    matched = set()
    # Reserve exact source identities before using a same-day text comparison.
    for row,i,p in sorted(entries,key=lambda entry: not entry[2].get('question_id')):
        src = row['source']
        pos = originals.match(src['excerpt_date'],p,observed_at=row['sequence'])
        if pos is not None:
            matched.add((row['record_id'],i))
            originals.add(src['excerpt_date'],p,position=pos)
    pending = [(r,i,p) for r,i,p in entries if (r['record_id'],i) not in matched]
    if history and history[-1][1]['role']=='user':
        row,q = history[-1]
        mid = native_id(row,q)
        exact = [n for n,(_,_,p) in enumerate(pending) if mid and mid==p.get('question_id')]
        day = timestamp(row,q).split()[1]
        possible = exact or [n for n,(r,_,p) in enumerate(pending) if not p.get('question_id')
                             and day==r['source']['excerpt_date'] and _text_key(q['text'])==_text_key(p['question'])]
        if len(possible)==1:
            pos = possible[0]
            r,i,p = pending[pos]
            pending[pos] = (r,i,dict(p,question_already_visible=True))
    originals.used.clear()
    for row,_,pair in pending:
        originals.add(row['source']['excerpt_date'],pair)
    return pending, originals


def excerpt_lines(pending):
    from obsidian_agent.conversation_view import display_text, service_name
    lines = []
    last_heading = None
    for row,_,pair in pending:
        source = row['source']
        copied = source['event_name'] == 'UserProvidedExcerpt'
        heading = ('사용자가 전달한 대화' if copied else '원문 대조 전 대화') + ' · ' + source['excerpt_date']
        if heading != last_heading:
            provenance = '사용자가 복사한 본문입니다.' if copied else '현재 채팅에서 전달받은 질문과 답변입니다.'
            lines.extend(['', '## ' + heading, '', '> ' + provenance + ' 서비스 원문과의 연속성은 아직 확인 중입니다.'])
            last_heading = heading
        if not pair.get('question_already_visible'):
            lines.extend(['','### 사용자','',display_text(pair['question'])])
        if pair.get('missing_image'):
            lines.extend(['','> 이 질문에 첨부한 이미지의 원본은 전달본에 포함되지 않았습니다.'])
        lines.extend(['','### '+service_name(source),'',display_text(pair['answer'])])
    return lines
