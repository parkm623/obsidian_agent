"""Read-only first-prompt retrieval over original conversations, never note links."""
import json
import re
from dataclasses import dataclass

from obsidian_agent.capture_status import _queue, pending_rows
from obsidian_agent.conversation_access import visible_messages
from obsidian_agent.conversation_catalog import catalog_inputs, service_name
from obsidian_agent.conversation_excerpts import is_excerpt
from obsidian_agent.display_numbers import read_numbers
from obsidian_agent.message_origin import classify_messages
from obsidian_agent.message_search import _center, _match
from obsidian_agent.project_identity import auto_context_enabled
from obsidian_agent.record_io import digest, encoded
from obsidian_agent.recording_policy import CONTEXT_NOTICE
from obsidian_agent.search_scope import group_read


_REFERENCE = re.compile(r'(\d+차|v\d+(?:\.\d+)*)(?:에서|으로|은|는|이|가|을|를|과|와|도|에|의)?')


def _terms(query):
    # Bound work for pasted files. Common Korean particles often differ between turns.
    terms = {}
    for token in re.findall(r'\w+(?:[.-]\w+)*', query[:4096].casefold()):
        if len(token) > 80 or len(token) < 2:
            continue
        reference = _REFERENCE.fullmatch(token)
        token = reference[1] if reference else re.sub(
            r'(?<=[가-힣][가-힣])(?:에서|으로|은|는|이|가|을|를|과|와|도|에)$', '', token)
        terms[token] = None
        if len(terms) == 16:
            break
    return sorted(terms, key=len, reverse=True)


@dataclass
class Passage:
    project: dict
    cid: str
    row: dict
    message: dict
    position: tuple
    score: int
    match: tuple
    reference: bool

    def line(self, numbers, budget):
        src = self.row['source']
        pid = self.project['project_id']
        projects, chats = numbers
        number = chats.get(pid, {}).get(self.cid)
        label = f'{projects[pid]}-{number}' if number else self.cid[:12]
        status = ''
        if 'received_at' not in self.row:
            status = ' · 저장 대기'
        elif is_excerpt(src) or src['kind'] in ('model_relay', 'history_import'):
            status = ' · 서비스 원문 대조 전'
        prefix = (f"[{self.project['project_name'][:48]} · {label} · {service_name(src)[:24]}"
                  f" · {self.message['role']}{status}] ")
        body = self.message['text']
        length = min(480, budget - len(prefix) - 4)
        # Keep a match in view even when JSON quoting expands control characters.
        while length >= 32:
            start = _center(len(body), *self.match, length)
            snippet = ('…' if start else '') + body[start:start + length]
            if start + length < len(body):
                snippet += '…'
            line = prefix + json.dumps(snippet, ensure_ascii=False)
            if len(line) <= budget:
                return line, length < len(body)
            length //= 2
        return '', True


def _exchanges(project, cid, records, classification, terms, exclude_record_id=None):
    """Keep a matching question beside the answer, within a single native chat."""
    # A roadmap can contain many more general query terms than the actual
    # request. Keep a specific phase/version in view, excluding 17차 for 7차.
    references = [re.compile(r'(?<![a-z0-9])' + re.escape(t) + r'(?![a-z0-9]|\.\d)', re.I)
                  for t in terms if _REFERENCE.fullmatch(t)]
    question = None
    for position, row, msg in visible_messages(records, classification):
        if row['record_id'] == exclude_record_id or not msg['text'].strip():
            continue
        body = msg['text']
        folded = body.casefold()
        hits = [term for term in terms if term in folded]
        reference = next((m for pattern in references if (m := pattern.search(body))), None)
        match = reference.span() if reference else (_match(body, hits[0]) if hits else None)
        item = Passage(project, cid, row, msg, position, len(hits), match or (0, 0), bool(reference))
        if question:
            previous = question.row['source'].get('turn_id')
            current = row['source'].get('turn_id')
            if msg['role'] == 'assistant' and (not previous or not current or previous == current):
                yield (question, item)
                question = None
                continue
            yield (question,)
            question = None
        if msg['role'] == 'user':
            question = item
        else:
            yield (item,)
    if question:
        yield (question,)


def _with_default_group(store, local, terms, numbers, max_chars):
    # Format inside group_read so a change during ranking discards external results.
    linked = []
    try:
        with group_read(store.vault, project_id=store.project_id) as scope:
            for project, chat, classification in scope.sources(exclude_project_id=store.project_id, automatic=True):
                linked.extend(_exchanges(project, chat.entry['conversation_id'], chat.sources,
                                         classification, terms))
            return _render(local + linked, store.project_id, numbers, max_chars)
    except (OSError, ValueError):
        # No default, stale settings or an unreadable archive never widen access.
        return _render(local, store.project_id, numbers, max_chars)


def _render(exchanges, pid, numbers, max_chars):
    if not exchanges:
        return '', False

    def rank(exchange):
        last = exchange[-1]
        request = exchange[0]
        user_match = request.reference and request.message['role'] == 'user'
        return (request.score if user_match else 0, any(p.reference for p in exchange),
                max(p.score for p in exchange), last.project['project_id'] == pid,
                last.row.get('received_at', '~'), last.position)

    # Take a representative hit from each chat before filling with further hits.
    first, rest = {}, []
    for exchange in sorted(exchanges, key=rank, reverse=True):
        key = exchange[0].project['project_id'], exchange[0].cid
        if key in first:
            rest.append(exchange)
        else:
            first[key] = exchange
    text = (f'Obsidian 과거 대화 {len(first)}개 검색 · 자동 해석·요약 없이 대화 원문 일부만 전달합니다.\n'
            + CONTEXT_NOTICE)
    truncated = False
    for index, exchange in enumerate([*first.values(), *rest]):
        remaining = max_chars - len(text)
        # Share space across chats, but keep a readable minimum for the best
        # matches when there are more chats than the client can accommodate.
        share = remaining // max(1, len(first) - index)
        available = min(remaining, max(420, share))
        for i, passage in enumerate(exchange):
            budget = available // (len(exchange) - i) - 1
            line, clipped = passage.line(numbers, budget)
            truncated |= clipped
            if not line:
                return text, True
            text += '\n' + line
            available -= len(line) + 1
    return text, truncated


def automatic_context(store, query, max_chars, *, pending_session=None, exclude_record_id=None, manual=False):
    """Read the whole local project plus just its directly selected external scope."""
    project = store.registry.get(store.project_id)
    if not project['enabled']:
        raise ValueError('Project recording is stopped')
    if not manual and not auto_context_enabled(project):
        return dict(text='', revision='', through_sequence=0, state_through_sequence=0,
                    excluded_generated_messages=0, truncated=False, warnings=['auto_context_disabled'])
    terms = _terms(query)
    # Snapshot the queue before receipts so a concurrent flush cannot hide a turn.
    events = {}
    if pending_session:
        events = {key: src for key, src in _queue(store)[0].items()
                  if (src['client'], src['session_id']) != pending_session}
    rows = store.verified_rows()
    combined = rows + pending_rows(rows, events)
    classification = classify_messages(combined)
    _, grouped = catalog_inputs(store, combined)
    local = [pair for cid, records in grouped.items()
             for pair in _exchanges(project, cid, records, classification, terms, exclude_record_id)]
    try:
        numbers = read_numbers(store.vault)
    except (OSError, ValueError):
        numbers = {}, {}
    text, truncated = _with_default_group(store, local, terms, numbers, max_chars)
    if store.registry.get(store.project_id) != project:
        raise ValueError('Project changed during the read')
    if not text and pending_session is None:
        # Immediate recording always returns a context, even on its very first
        # turn. The current question itself is never part of the past dialogue.
        text = 'Obsidian 기록 · 이번 조회에서 참고할 이전 문답이 없습니다.'
    return dict(text=text, revision=digest(encoded([project['revision'], text])),
                through_sequence=rows[-1]['sequence'] if rows else 0, state_through_sequence=0,
                excluded_generated_messages=sum(c['excluded_from_context'] for c in classification.values()),
                truncated=truncated, warnings=['source_excerpt_truncated'] if truncated else [])
