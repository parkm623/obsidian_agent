"""Source identity and conversation metadata shared by read and render paths."""
import re
from dataclasses import dataclass

from obsidian_agent.conversation_excerpts import excerpt_state, is_excerpt
from obsidian_agent.conversation_titles import codex_titles
from obsidian_agent.history_scope import scope_review_required
from obsidian_agent.record_io import checked, digest, encoded, read_json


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


@dataclass
class Conversation:
    entry: dict
    sources: list
    records: list
    retired: set
    visible_keys: set
    pending_pairs: list
    versions: dict

    @property
    def has_dialogue(self):
        return bool(self.visible_keys or self.pending_pairs)


def _note_path(store, paths, cid, title, service, pending, has_dialogue):
    if has_dialogue and '/.obsidian_agent/보조 기록/' in paths.get(cid, ''):
        del paths[cid]  # A formerly generated-only session now has real conversation.
    if cid not in paths:
        area = store.area.relative_to(store.vault).as_posix()
        folder = ('연결 대기' if pending else '대화') if has_dialogue else '.obsidian_agent/보조 기록'
        used = {p.casefold() for p in paths.values()}
        candidate = f'{area}/{folder}/{title}.md'
        number = 2
        while candidate.casefold() in used or checked(store.vault, store.vault / candidate).exists():
            candidate = f'{area}/{folder}/{title} ({service} {number}).md'
            number += 1
        paths[cid] = candidate
    return paths[cid]


def iter_conversations(store, rows, manifest, classification, grouped, *, view='full'):
    """Keep explicit continuation links out of the original-chat picker."""
    paths = manifest.setdefault('conversation_paths', {})
    title_rows = (r for chat in grouped.values() for r in chat) if view == 'sources' else rows
    desktop_titles = codex_titles(r['source']['session_id'] for r in title_rows
                                 if r['source']['client'] == 'codex' and r['source']['kind'] == 'hook')
    groups = {cid: [] for cid in grouped} if view == 'sources' else continuation_groups(rows, grouped)
    for cid, continuations in groups.items():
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
        versions = {}
        for row in records:
            for msg in row['source']['messages']:
                versions.setdefault(logical_key(row, msg), []).append((row, msg))

        if view == 'sources':
            # The picker and group pages must not identify a chat by a withheld
            # history row or by a superseded version of a user's first message.
            withheld = {r['record_id'] for r in records if scope_review_required(r)}
            original = [r for r in original if r['record_id'] not in withheld]
            candidates = (items[-1] for items in versions.values() if items[-1][0]['record_id'] not in withheld)
        else:
            candidates = ((r, m) for r in records for m in r['source']['messages'])
        visible = [(r, m) for r, m in candidates
                   if m['role'] in ('user', 'assistant', 'source') and
                   not classification[(r['record_id'], m['message_id'])]['excluded_from_context']]
        pending_pairs = []
        for source_id in (cid, *continuations):
            group = grouped[source_id]
            if any(is_excerpt(r['source']) for r in group):
                pending_pairs.extend(excerpt_state(group)[0])
        visible_keys = {(r['record_id'], m['message_id']) for r, m in visible}
        title_records = original
        if view == 'sources':
            # A generated note can aggregate other chats and retain titles from
            # older versions, automatic prompts or withheld historical rows.
            visible_ids = {rid for rid, _ in visible_keys}
            title_records = [r for r in original if not r['source']['messages'] or r['record_id'] in visible_ids]
        title = next((r['source']['conversation_title'] for r in reversed(title_records)
                      if r['source'].get('conversation_title')), None)
        if first['client'] == 'codex' and first['session_id'] in desktop_titles:
            title = desktop_titles[first['session_id']]
        if not title and view != 'sources':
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
        # A revision replaces a logical message's visible body, not its position.
        visible_count = missing = 0
        for deliveries in versions.values():
            row, msg = deliveries[-1]
            if (row['record_id'], msg['message_id']) not in visible_keys:
                continue
            visible_count += 1
            if (not msg['text'].strip() and msg.get('content_status') not in ('attachment_only', 'no_visible_text')
                    and not scope_review_required(row)):
                missing += 1
        entry = dict(conversation_id=cid, title=title, title_origin=title_origin, service=service)
        chat = Conversation(entry, sources, records, retired, visible_keys, pending_pairs, versions)
        if view == 'full':
            entry['note_path'] = _note_path(store, paths, cid, title, service, pending, chat.has_dialogue)
        # The URL and pending flag are needed for roster order even on compact lists.
        entry.update(conversation_url=url, link_pending=pending, first_received_at=records[0]['received_at'],
                     last_received_at=max(r['received_at'] for r in records), message_count=visible_count,
                     pending_pair_count=len(pending_pairs), missing_bodies=missing)
        if view == 'full':
            entry.update(services=list(dict.fromkeys(service_name(r['source']) for r in records)),
                         continuation_ids=continuations, source_keys=source_keys(r['source'] for r in sources),
                         records=[r['record_id'] for r in sources])
        yield chat


def sort_catalog(catalog, manifest):
    catalog.sort(key=lambda c: c['last_received_at'], reverse=True)
    roster = manifest.get('claude_project_list')
    if roster:
        positions = {row['url']: i for i, row in enumerate(roster['chats'])}
        catalog.sort(key=lambda c: (c['link_pending'], positions.get(c['conversation_url'], len(positions))))


def catalog_inputs(store, rows):
    """Resolve source identities against the same paths for lists and scoped reads."""
    path = store._path('views.json')
    manifest = read_json(path) if path.exists() else {}
    return manifest, group_conversations(rows, manifest.get('conversation_paths', {}))


def read_catalog(store, rows, classification, *, view='full'):
    """Use current receipts even when the last note rebuild was delayed or conflicted."""
    manifest, grouped = catalog_inputs(store, rows)
    catalog = []
    for chat in iter_conversations(store, rows, manifest, classification, grouped, view=view):
        if not chat.has_dialogue:
            continue
        entry = chat.entry
        if view == 'full':
            note = entry['note_path']
            entry['note_path'] = manifest.get('files', {}).get(note, {}).get('actual_path', note)
        catalog.append(entry)
    sort_catalog(catalog, manifest)
    return catalog
