"""Preserve retrieved historical text without claiming verified service transcripts."""
import re
import json
from obsidian_agent.record_io import encoded
from obsidian_agent.history_scope import internal_marker, scope_review_required
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from obsidian_agent.shared_work import project_lock

CLIENT = 'claude-history'
SELECTION_SCOPE = 'user_messages_and_final_replies'
EXCLUDED_BY_POLICY = ['system_messages', 'internal_reasoning', 'tool_activity', 'attachments']


def _check_visible_selection(text, excluded_categories):
    # Detect known wrapper formats only; this is not a semantic privacy classifier.
    # Inspect decoded markup but never rewrite the actual conversation text.
    if internal_marker(text):
        raise ValueError('Only user-visible messages and final replies are supported; '
                         'internal/system/tool blocks must not be submitted. Do not retry blocked content.')
    if excluded_categories is None:
        return []
    if not isinstance(excluded_categories, list) or any(
            not isinstance(item, str) or item not in EXCLUDED_BY_POLICY for item in excluded_categories):
        raise ValueError('Use exclusion category names only; never include excluded content')
    return sorted(set(excluded_categories))


def import_history(vault, project_id, conversation_url, title, chunk_key, text,
                   content_kind, completeness, retrieval_method='claude_chat_search', excluded_categories=None):
    if not isinstance(conversation_url, str) or not re.fullmatch(
            r'https://claude\.ai/chat/[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}', conversation_url):
        raise ValueError('An observed Claude chat URL is required; never invent a URL')
    if not isinstance(title, str) or not title.strip() or len(title) > 500:
        raise ValueError('Observed conversation title required')
    if not isinstance(chunk_key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', chunk_key):
        raise ValueError('Stable chunk key required')
    if not isinstance(text, str) or not text.strip() or len(text) > 1_000_000:
        raise ValueError('Nonempty retrieved text of at most 1000000 characters required')
    exclusions = _check_visible_selection(text, excluded_categories)
    if content_kind not in ('conversation_text', 'search_excerpt'):
        raise ValueError('Import retrieved text/excerpts only; keep generated summaries in separate sourced notes')
    if completeness not in ('partial', 'unknown'):
        raise ValueError('Complete transcript cannot be verified by model/UI retrieval')
    if retrieval_method not in ('claude_chat_search', 'desktop_accessibility'):
        raise ValueError('Unsupported retrieval method')
    store = RecordStore(vault, project_id)
    url = conversation_url.lower()
    payload = dict(conversation_url=url, title=title, chunk_key=chunk_key, text=text,
                   content_kind=content_kind, completeness=completeness, retrieval_method=retrieval_method,
                   selection_scope=SELECTION_SCOPE, excluded_categories=exclusions,
                   excluded_by_policy=EXCLUDED_BY_POLICY)
    coverage = ['retrieved_historical_text', 'service_original_unverified',
                'attachments_not_collected', 'completeness_' + completeness, content_kind, SELECTION_SCOPE]
    with project_lock(store.vault, '_history_' + project_id):
        previous = next((r for r in reversed(store.list()) if r['source']['client'] == CLIENT
                         and r['source']['session_id'] == url and r['source']['event_id'] == chunk_key), None)
        source = dict(kind='history_import', client=CLIENT, session_id=url, event_id=chunk_key,
                      event_name='HistoricalText', conversation_url=url, conversation_title=title,
                      content_kind=content_kind, completeness=completeness, retrieval_method=retrieval_method,
                      selection_scope=SELECTION_SCOPE, excluded_categories=exclusions,
                      excluded_by_policy=EXCLUDED_BY_POLICY,
                      coverage=coverage, messages=[dict(message_id=chunk_key, role='source', text=text,
                          pointer='/text', source_time=None, parent_id=None)])
        if previous:
            old_raw = store.read(previous['record_id'])[1]
            old_payload = json.loads(old_raw)
            old_payload.pop('supersedes_record_id', None)
            if old_payload == payload:
                payload = json.loads(old_raw)
            else:
                payload['supersedes_record_id'] = previous['record_id']
            if 'supersedes_record_id' in payload:
                source['supersedes_record_id'] = payload['supersedes_record_id']
        raw = encoded(payload)
        row = store.append(raw, source)
        try:
            notes = not bool(project_records(vault, project_id).get('conflicts'))
        except (OSError, ValueError):
            notes = False
    return dict(saved=True, notes_updated=notes, record_id=row['record_id'], message_id=chunk_key,
                complete_transcript_verified=False, completeness=completeness, coverage=coverage,
                selection_scope=SELECTION_SCOPE, excluded_categories=exclusions, excluded_by_policy=EXCLUDED_BY_POLICY)


def list_history(vault, project_id):
    store = RecordStore(vault, project_id)
    groups = {}
    for row in store.list():
        source = row['source']
        if source['client'] != CLIENT:
            continue
        entry = groups.setdefault(source['conversation_url'], {})
        entry[source['event_id']] = row
    result = []
    for url, chunks in groups.items():
        rows = list(chunks.values())
        latest = max(rows, key=lambda r:r['sequence'])
        result.append(dict(conversation_url=url, title=latest['source']['conversation_title'],
                           chunks=len(rows), record_ids=[r['record_id'] for r in rows],
                           completeness='partial' if any(r['source']['completeness']=='partial' for r in rows) else 'unknown',
                           complete_transcript_verified=False,
                           scope_review_required=any(scope_review_required(r) for r in rows),
                           eligible_chunks=sum(not scope_review_required(r) for r in rows),
                           selection_scopes=sorted({r['source'].get('selection_scope', 'legacy_unspecified') for r in rows}),
                           excluded_categories=sorted({category for r in rows for category in r['source'].get('excluded_categories', [])})))
    return result
