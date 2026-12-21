"""Recover an interrupted Markdown publication without adopting arbitrary edits."""
import re

from obsidian_agent.record_io import atomic, checked, digest, encoded, matching_generated, read_json


def generated_block(relative, body, *, conversation):
    marker = '<!-- record-view:' + digest(relative.encode()) + ' -->\n'
    if conversation:
        front, body = body.split('\n---\n', 1)
        marker = front + '\n---\n' + marker
    return marker + body + '\n<!-- end-record-view -->\n'


def _fingerprint(text):
    return digest(text.replace('\r\n', '\n').encode())


class PendingViews:
    """Save a short write intent before publishing each changed file.

    A process can exit between the individual Markdown replacements and the
    final views.json replacement. No transcript or personal memo is journaled.
    """
    def __init__(self, store, manifest):
        self.folder = store._path('pending-views')
        self.backups = store._path('manual-backups')
        self.pending = {}
        for path in self.folder.glob('*.json'):
            data = read_json(checked(store.root, path))
            checksum = data.pop('checksum', None)
            if digest(encoded(data)) != checksum:
                raise ValueError('Invalid pending view checksum')
            relative = data['relative']
            if path.stem != digest(relative.encode()):
                raise ValueError('Invalid pending view identity')
            self.pending[relative] = data
            cid = data.get('conversation_id')
            if cid and relative not in manifest['files']:
                # A newly created note would otherwise appear to be an occupied
                # name, so the next render would invent a second filename.
                target = checked(store.area, store.vault / relative)
                if (target.is_file() and target.suffix == '.md' and re.fullmatch('[0-9a-f]{64}', cid)
                        and relative not in manifest.get('conversation_paths', {}).values()):
                    manifest.setdefault('conversation_paths', {}).setdefault(cid, relative)

    def _path(self, relative):
        return checked(self.folder, self.folder / (digest(relative.encode()) + '.json'))

    def prepare(self, relative, actual, previous, generated, cid, original):
        data = dict(relative=relative, actual=actual, conversation_id=cid,
                    previous=_fingerprint(previous['generated']) if previous else None,
                    original=digest(original) if original is not None else None,
                    lines=generated.count('\n'), sha256=_fingerprint(generated))
        atomic(self._path(relative), encoded(dict(data, checksum=digest(encoded(data)))))
        self.pending[relative] = data

    def displaced(self, relative, actual):
        """Handle a crash after moving the previous note but before installing its replacement."""
        data = self.pending.get(relative)
        if not data or not data['original']:
            return None
        if actual != data['actual']:
            raise ValueError('Displaced view path changed')
        for path in self.backups.glob('*.md'):
            raw = checked(self.backups, path).read_bytes()
            if digest(raw) == data['original']:
                return raw
        raise ValueError('No verified copy of the displaced note')

    def match(self, relative, actual, previous, text, *, embedded):
        data = self.pending.get(relative)
        if not data or data['actual'] != actual:
            return None
        if data['previous'] != (_fingerprint(previous['generated']) if previous else None):
            return None
        start = 0
        if embedded:
            marker = '<!-- record-view:' + digest(relative.encode()) + ' -->'
            if text.count(marker) != 1:
                return None
            start = text.index(marker)
        # Boundaries in literal message text (including fenced examples) are
        # not trustworthy. Verify the whole prefix including its trailing LF.
        parts = text[start:].split('\n', data['lines'])
        if len(parts) != data['lines'] + 1:
            return None
        block = '\n'.join(parts[:-1]) + '\n'
        if _fingerprint(block) == data['sha256'] and block.replace('\r\n', '\n').endswith('<!-- end-record-view -->\n'):
            return block
        return None

    def finish(self, accepted, warnings):
        for relative in self.pending.keys() & accepted.keys():
            try:
                self._path(relative).unlink(missing_ok=True)
            except OSError:
                warnings.append('Pending view cleanup deferred: ' + relative)


def replay_interrupted_chat(store, rows, manifest, chat, previous, old, hub_target):
    """Pre-journal recovery: prove the exact text of an intermediate render.

    Use verified receipts already held under the recording lock. Replaying a
    prefix must not mutate current message numbers or follow file renames.
    """
    from obsidian_agent.conversation_view import build_conversations, key_for, timestamp
    from obsidian_agent.message_origin import classify_messages

    if not chat or chat.get('continuation_ids') or not old.startswith('---'):
        return None
    relative = chat['note_path']
    cid = chat['conversation_id']
    if manifest['conversation_paths'].get(cid) != relative:
        return None
    ids = set(chat['records'])
    records = [r for r in rows if r['record_id'] in ids]
    linked = manifest['messages']

    def committed(row):
        return any(linked.get(key_for(row['record_id'], msg['message_id']), {}).get('note_path')
                   in (relative, previous['actual_path']) for msg in row['source']['messages'])

    last = max((i for i, row in enumerate(records) if committed(row)), default=-1)
    if last < 0:
        return None
    for end in range(last + 1, len(records)):
        # Only a hint to avoid unnecessary renders, never proof of ownership.
        if timestamp(records[end]) not in old[:1024]:
            continue
        prefix = records[:end + 1]
        scratch = dict(conversation_paths=dict(manifest['conversation_paths']), messages=linked,
                       conversation_message_numbers={cid: dict(manifest['conversation_message_numbers'][cid])})
        files, _, _ = build_conversations(store, prefix, scratch, classify_messages(prefix), hub_target)
        if relative in files:
            block = generated_block(relative, files[relative], conversation=True)
            match = matching_generated(old, block, at_start=True)
            if match is not None:
                return match
    return None
