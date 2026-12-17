"""Literal group search and exact, bounded context from the same original chat."""
from dataclasses import dataclass

from obsidian_agent.conversation_access import message_fields, visible_messages
from obsidian_agent.conversation_excerpts import is_excerpt
from obsidian_agent.message_index import message_index
from obsidian_agent.record_io import digest, encoded
from obsidian_agent.search_scope import group_read


def _number(value, minimum, maximum, name):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f'{name} must be {minimum}..{maximum}')


def _token(key, *positions):
    """Bind a position to a snapshot. Access is checked separately on every read."""
    return ':'.join([digest(encoded([key, positions])), *map(str, positions)])


def _positions(token, key, count):
    if isinstance(token, str) and len(token) <= 128:
        fields = token.split(':')[1:]
        if len(fields) == count and all(s.isascii() and s.isdecimal() for s in fields):
            values = tuple(map(int, fields))
            if _token(key, *values) == token:
                return values
    raise ValueError('Invalid or expired search reference. Search the selected group again')


def _boundaries(text):
    offset = 0
    yield 0, 0
    for index, char in enumerate(text, 1):
        offset += len(char.casefold())
        yield offset, index


def _match(text, needle):
    """Map the first case-insensitive literal match back to original code points."""
    folded = text.casefold()
    start = folded.find(needle)
    if start < 0:
        return None
    if len(folded) == len(text):
        return start, start + len(needle)
    # A match must span whole source characters. ß matches ss but not s.
    # Forward iterators handle overlaps without a full offset table.
    starts, ends = _boundaries(text), _boundaries(text)
    left, right = next(starts), next(ends)
    while start >= 0:
        end = start + len(needle)
        while left[0] < start:
            left = next(starts)
        while right[0] < end:
            right = next(ends)
        if left[0] == start and right[0] == end:
            return left[1], right[1]
        start = folded.find(needle, start + 1)
    return None


def _center(length, start, end, budget):
    return max(0, min(length - budget, (start + end - budget) // 2))


def _provenance(row, msg):
    source = row['source']
    return dict(message_fields(row, msg), source_kind=source['kind'],
                verification_status='pending' if is_excerpt(source) else 'captured',
                excerpt_date=source.get('excerpt_date'))


@dataclass(slots=True)
class _Message:
    project: dict
    entry: dict
    version: str
    ordinal: int
    row: dict
    msg: dict

    def hit(self, start, end):
        text = self.msg['text']
        offset = _center(len(text), start, end, 400)
        return dict(_provenance(self.row, self.msg),
                    project_id=self.project['project_id'], project_name=self.project['project_name'],
                    source_conversation_id=self.entry['conversation_id'], title=self.entry['title'],
                    hit_id=_token(self.version, self.ordinal, start, end),
                    match_start=start, match_end=end,
                    snippet_start=offset, snippet=text[offset:offset + 400])


def _source_messages(scope, project_id, chat, classification):
    messages = visible_messages(chat.sources, classification)
    # An origin proof can reconcile a pending pair without itself being a
    # dialogue receipt. Bind ordinals to the actual visible sequence as well.
    positions = [(pos, row['record_id'], msg['message_id']) for pos, row, msg in messages]
    version = digest(encoded([scope.source_key(project_id, chat), positions]))
    return version, messages


def _snapshot(scope):
    messages = []
    versions = []
    for project, chat, classification in scope.sources():
        version, visible = _source_messages(scope, project['project_id'], chat, classification)
        versions.append(version)
        for i, (_, row, msg) in enumerate(visible):
            messages.append(_Message(project, chat.entry, version, i, row, msg))
    messages.sort(key=lambda m: (m.row['received_at'], m.row['sequence'], m.ordinal), reverse=True)
    version = digest(encoded([scope.group['revision'], versions, scope.warnings]))
    return version, messages


def search_group_messages(vault, query, group_id=None, project_id=None, limit=5, cursor=None):
    """One hit per current message, newest delivery first. No fallback to vault search."""
    if (not isinstance(query, str) or not query.strip() or '\x00' in query
            or len(query) > 200 or len(query.casefold()) > 400):
        raise ValueError('Use 1..200 characters of literal search text')
    _number(limit, 1, 20, 'limit')
    needle = query.casefold()
    with group_read(vault, group_id, project_id) as scope:
        version, messages = _snapshot(scope)
        page_key = [version, needle]
        start = 0
        if cursor is not None:
            start, = _positions(cursor, page_key, 1)
        texts = [m.msg['text'] for m in messages]
        results = []
        next_cursor = None
        for i in message_index.candidates(version, texts, needle):
            if i < start:
                continue
            match = _match(texts[i], needle)
            if match is None:
                continue
            if len(results) == limit:
                next_cursor = _token(page_key, i)
                break
            results.append(messages[i].hit(*match))
        return dict(group_id=scope.group['group_id'], revision=scope.group['revision'],
                    results=results, next_cursor=next_cursor, warnings=scope.warnings,
                    complete_transcript_verified=False)


def _budgets(window, focus, match_length, max_chars):
    """Reserve the match, then share spare space among messages that need it."""
    sizes = [0] * len(window)
    sizes[focus] = match_length
    remaining = max_chars - match_length
    lengths = [len(msg['text']) for _, _, msg in window]
    # Short messages release their unused allowance to longer neighbors.
    order = sorted(range(len(window)), key=lambda i: lengths[i] - sizes[i])
    for rank, i in enumerate(order):
        extra = min(lengths[i] - sizes[i], remaining // (len(window) - rank))
        sizes[i] += extra
        remaining -= extra
    return sizes


def read_group_message_context(vault, group_id, project_id, source_conversation_id, hit_id,
                               before=2, after=2, max_chars=4000):
    """Read adjacent visible messages without crossing a native chat boundary."""
    _number(before, 0, 10, 'before')
    _number(after, 0, 10, 'after')
    _number(max_chars, 512, 12000, 'max_chars')
    with group_read(vault, group_id) as scope:
        chat, classification = scope.source(project_id, source_conversation_id)
        version, messages = _source_messages(scope, project_id, chat, classification)
        ordinal, start, end = _positions(hit_id, version, 3)
        if ordinal >= len(messages) or not 0 <= start < end <= len(messages[ordinal][2]['text']) or end - start > 400:
            raise ValueError('Invalid position. Search the selected group again')
        first = max(0, ordinal - before)
        window = messages[first:ordinal + after + 1]
        focus = ordinal - first
        budgets = _budgets(window, focus, end - start, max_chars)
        result = []
        for i, ((_, row, msg), size) in enumerate(zip(window, budgets)):
            text = msg['text']
            if i == focus:
                offset = _center(len(text), start, end, size)
            else:
                offset = len(text) - size if i < focus else 0
            result.append(dict(_provenance(row, msg), text=text[offset:offset + size],
                               text_offset=offset, complete=size == len(text)))
        return dict(group_id=group_id, revision=scope.group['revision'], project_id=project_id,
                    source_conversation_id=source_conversation_id, title=chat.entry['title'],
                    messages=result, match_index=focus, match_start=start, match_end=end,
                    has_earlier=first > 0, has_later=first + len(window) < len(messages),
                    complete_transcript_verified=False)
