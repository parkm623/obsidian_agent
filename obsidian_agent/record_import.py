"""Explicit exports enter the same immutable recording store as hooks."""
from pathlib import Path
import io
import json
import zipfile
from obsidian_agent.conversations import parse_export, MAX_INPUT_BYTES
from obsidian_agent.record_io import digest
from obsidian_agent.record_store import RecordStore


def import_export(vault, project_id, source_path, service):
    path = Path(source_path)
    if path.suffix.lower() != '.json':
        raise ValueError('Only explicitly selected JSON exports are supported')
    with path.open('rb') as handle:
        raw = handle.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise ValueError('Input exceeds 32 MiB')
    parsed = parse_export(raw, service)
    store = RecordStore(vault, project_id)
    records, warnings, pending = [], [], []
    for conversation in parsed:
        messages = []
        for message in conversation['messages']:
            role = {'human': 'user', 'assistant': 'assistant'}.get(message['role'], message['role'])
            if role not in ('user', 'assistant', 'system', 'tool'):
                role = 'unknown'
            messages.append(dict(message_id=str(message['id']), role=role, text=message['text'],
                                 pointer=message['pointer'], source_time=message.get('timestamp'),
                                 parent_id=message.get('parent'), original_role=message['role']))
        source = dict(kind='import', client=service, session_id=conversation['id'], event_name='Import',
                      conversation_title=conversation.get('title'),
                      event_id=conversation['id'] + ':' + conversation['pointer'], turn_id=None,
                      messages=messages, coverage=['export_text_only', 'attachments_not_downloaded'],
                      legacy_ref={'conversation_revision': conversation['revision'], 'pointer': conversation['pointer']})
        pending.append(store.validate_source(source))
        warnings.extend(conversation['warnings'])
    for source in pending:
        records.append(store.append(raw, source)['record_id'])
    return {'record_ids': records, 'conversation_count': len(parsed), 'warnings': warnings}


def _claude_export(source_path):
    """Read bounded local input once; never extract ZIP paths or follow manifest URLs."""
    path = Path(source_path)
    if path.suffix.lower() not in ('.json', '.zip'):
        raise ValueError('Select a local conversations JSON or ZIP')
    with path.open('rb') as handle:
        archive = handle.read(MAX_INPUT_BYTES + 1)
    if len(archive) > MAX_INPUT_BYTES:
        raise ValueError('Input exceeds 32 MiB')
    raw, member = archive, None
    if path.suffix.lower() == '.zip':
        try:
            with zipfile.ZipFile(io.BytesIO(archive)) as z:
                members = [i for i in z.infolist() if i.filename == 'conversations.json']
                if len(members) != 1:
                    raise ValueError('ZIP must contain exactly one root conversations.json')
                info = members[0]
                if info.file_size > MAX_INPUT_BYTES or info.flag_bits & 1:
                    raise ValueError('Oversized or encrypted export is not supported')
                with z.open(info) as handle:
                    raw = handle.read(MAX_INPUT_BYTES + 1)
                if len(raw) > MAX_INPUT_BYTES:
                    raise ValueError('Uncompressed input exceeds 32 MiB')
                member = info.filename
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
            raise ValueError('Unsupported or damaged export ZIP') from exc
    # Validates the entire array, duplicate keys/IDs and supported message structure.
    parsed = parse_export(raw, 'claude')
    text = raw.decode('utf-8-sig')
    decoder = json.JSONDecoder()
    offset = len(raw) - len(text.encode('utf-8'))  # Optional UTF-8 BOM.
    cursor = text.index('[') + 1
    byte_cursor, last_cursor = offset, 0
    entries = []
    for conversation in parsed:
        while text[cursor] in ' \r\n\t':
            cursor += 1
        start = cursor
        value, cursor = decoder.raw_decode(text, cursor)
        byte_cursor += len(text[last_cursor:start].encode('utf-8'))
        byte_start = byte_cursor
        byte_cursor += len(text[start:cursor].encode('utf-8'))
        entries.append(dict(parsed=conversation, value=value, byte_start=byte_start,
                            byte_end=byte_cursor, raw=raw[byte_start:byte_cursor]))
        last_cursor = cursor
        while cursor < len(text) and text[cursor] in ' \r\n\t':
            cursor += 1
        if cursor < len(text) and text[cursor] == ',':
            cursor += 1
    return dict(source_sha256=digest(archive), member_sha256=digest(raw),
                member=member, entries=entries)


def inspect_claude_export(source_path):
    """Preview metadata only. Titles and source fields are untrusted data."""
    export = _claude_export(source_path)
    return dict(source_sha256=export['source_sha256'], member=export['member'],
                conversation_count=len(export['entries']),
                conversations=[dict(conversation_id=e['parsed']['id'],
                                    title=e['parsed']['title'],
                                    message_count=len(e['parsed']['messages']),
                                    project_id=e['value'].get('project_uuid') or e['value'].get('project_id'))
                               for e in export['entries']],
                notice='Select conversation IDs explicitly; missing project membership is not inferred. No records saved.')


def import_selected_claude_export(vault, project_id, source_path, conversation_ids, expected_sha256):
    """Keep exact selected JSON object bytes, not the account-wide export."""
    if (not isinstance(conversation_ids, list) or not conversation_ids
            or any(not isinstance(i, str) or not i or len(i) > 512 for i in conversation_ids)
            or len(set(conversation_ids)) != len(conversation_ids)):
        raise ValueError('Explicit nonempty unique conversation IDs required')
    export = _claude_export(source_path)
    if expected_sha256 != export['source_sha256']:
        raise ValueError('Source changed or was not previewed; inspect the export again')
    available = {e['parsed']['id']: e for e in export['entries']}
    if any(i not in available for i in conversation_ids):
        raise ValueError('Selected conversation not found')
    store = RecordStore(vault, project_id)
    pending, warnings = [], []
    for identity in conversation_ids:
        entry = available[identity]
        conversation = entry['parsed']
        messages, seen = [], set()
        for message, original in zip(conversation['messages'], entry['value']['chat_messages']):
            role = message['role']
            if not isinstance(role, str) or message['id'] in seen:
                raise ValueError('Invalid role or duplicate message ID')
            seen.add(message['id'])
            role = {'human': 'user', 'assistant': 'assistant'}.get(role, role)
            if role not in ('user', 'assistant', 'system', 'tool'):
                role = 'unknown'
            # The raw record is the object itself, not the original containing array.
            pointer = message['pointer'][len(conversation['pointer']):]
            text = original['text'] if isinstance(original.get('text'), str) else message['text']
            messages.append(dict(message_id=message['id'], role=role, text=text,
                                 pointer=pointer, source_time=message.get('timestamp'),
                                 parent_id=original.get('parent_message_uuid'), original_role=message['role']))
        source = dict(kind='import', client='claude', session_id=identity,
                      conversation_title=conversation.get('title'),
                      event_name='SelectedExport', event_id=identity, turn_id=None,
                      messages=messages,
                      coverage=['selected_export_snapshot', 'attachments_not_downloaded',
                                'project_assignment_explicit', 'automatic_capture_not_verified'],
                      legacy_ref=dict(source_sha256=export['source_sha256'],
                                      member=export['member'], member_sha256=export['member_sha256'],
                                      pointer=conversation['pointer'], byte_start=entry['byte_start'],
                                      byte_end=entry['byte_end'], extraction='exact_json_object_bytes',
                                      conversation_revision=conversation['revision']))
        pending.append((entry['raw'], store.validate_source(source)))
        warnings.extend(conversation['warnings'])
    # All selected sources are validated before the first write. Filesystem failures can
    # still leave a partial batch; each receipt is immutable and retries are idempotent.
    records = [store.append(raw, source)['record_id'] for raw, source in pending]
    return dict(record_ids=records, conversation_count=len(records), warnings=warnings,
                automatic_capture=False, project_assignment='explicit_conversation_selection')
