"""Explicit archival of obsolete navigation; captured conversations are never edited."""
import os
import re
import uuid
import posixpath
from urllib.parse import unquote, quote, urlsplit
from pathlib import Path

from obsidian_agent.conversation_view import map_markdown_prose
from obsidian_agent.record_io import atomic, checked, digest, encoded, guarded_atomic, matching_generated, recording_lock
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import _manifest, project_records


def retarget(text, mapping, origin='', destination='', notes=()):
    def resolve(address, wiki):
        address = unquote(address)
        try:
            external = urlsplit(address).scheme or address.startswith('//')
        except ValueError:
            return None
        if external:
            return None
        bare = address[:-3] if address.endswith('.md') else address
        relative = posixpath.normpath(posixpath.join(posixpath.dirname(origin), bare))
        candidates = [bare, relative] if wiki else [relative, bare]
        for candidate in candidates:
            if candidate in mapping or candidate in notes:
                return candidate
        if wiki:
            matches = [p for p in notes if p.endswith('/' + bare)]
            if len(matches) == 1:
                return matches[0]
        return None

    def prose(value):
        def replace(match):
            address, tail = match[1], match[2]
            if address.endswith('\\') and tail.startswith('|'):
                address, tail = address[:-1], '\\' + tail
            resolved = resolve(address, True)
            if resolved not in mapping:
                return match[0]
            return '[[' + mapping[resolved] + ('.md' if address.endswith('.md') else '') + tail + ']]'
        def markdown(match):
            address = match[2]
            angle = address.startswith('<') and address.endswith('>')
            raw = address[1:-1] if angle else address
            base, separator, anchor = unquote(raw).partition('#')
            if not base:
                return match[0]
            resolved = resolve(base, False)
            if resolved is None or (resolved not in mapping and origin == destination):
                return match[0]
            target = mapping.get(resolved, resolved) + ('.md' if base.endswith('.md') else '')
            target = posixpath.relpath(target, posixpath.dirname(destination) or '.') + separator + anchor
            return match[1] + ('<' + target + '>' if angle else quote(target, safe='/#')) + match[3]
        output = []
        for line in value.splitlines(keepends=True):
            # Indented code remains literal, just like fenced code and inline spans.
            if line.startswith(('    ', '\t')):
                output.append(line)
                continue
            line = re.sub(r'(?<!\\)\[\[([^#|\]]+)((?:[#|][^\]]*)?)\]\]', replace, line)
            line = re.sub(r'(!?\[[^\]\n]*\]\()(<[^>\n]+>|[^)\s]+)(\s+"[^"\n]*"\s*\)|\))', markdown, line)
            line = re.sub(r'(^ {0,3}\[[^\]\n]+\]:\s*)(<[^>\n]+>|\S+)([^\n]*$)', markdown, line)
            output.append(line)
        return ''.join(output)
    return map_markdown_prose(text, prose)


def organize_vault(vault, project_ids):
    stores = [RecordStore(vault, pid) for pid in dict.fromkeys(project_ids)]
    if not stores:
        return dict(moved={}, snapshot=None)
    vault = stores[0].vault
    for store in stores:
        result = project_records(vault, store.project_id)
        if result['conflicts']:
            raise ValueError('Resolve generated note conflicts before organization')
    with recording_lock(vault):
        manifests = {s.project_id: _manifest(s) for s in stores}
        moves, managed, current = {}, {}, set()
        # Protect generated source bodies in other registered projects too.
        for registration in stores[0].registry.list():
            other = RecordStore(vault, registration['project_id'])
            managed.update((e['actual_path'], e) for e in _manifest(other)['files'].values())
        for store in stores:
            manifest = manifests[store.project_id]
            current.update(c['note_path'] for c in manifest.get('conversations', []))
            managed.update((e['actual_path'], e) for e in manifest['files'].values())
            for folder in ('주제', '결정', '이전 정리'):
                for path in checked(vault, store.area / folder).rglob('*.md'):
                    relative = path.relative_to(store.area)
                    if any(part.startswith('.') for part in relative.parts):
                        continue
                    destination = store.area / '이전 자료' / relative
                    moves[checked(vault, path)] = checked(vault, destination)
            work = checked(vault, store.area / '작업 현황.md')
            if work.exists():
                moves[work] = checked(vault, store.area / '이전 자료/작업 현황.md')
            for entry in manifest['files'].values():
                path = checked(store.area, vault / entry['actual_path'])
                relative = path.relative_to(store.area)
                if (entry['actual_path'] not in current and relative.parts[0] == '대화'
                        and path.exists() and '· 이전 출처 안내' in entry['generated']):
                    moves[path] = checked(vault, store.area / '이전 자료/이전 대화 주소' / Path(*relative.parts[1:]))
        if not moves:
            return dict(moved={}, snapshot=None)
        if len(set(moves.values())) != len(moves) or any(p.exists() for p in moves.values()):
            raise ValueError('Archive destination collision; existing notes preserved')
        mapping = {a.relative_to(vault).with_suffix('').as_posix(): b.relative_to(vault).with_suffix('').as_posix()
                   for a, b in moves.items()}
        originals, outputs = {}, {}
        visible = [p for p in vault.rglob('*.md') if not any(part.startswith('.') for part in p.relative_to(vault).parts)]
        notes = {p.relative_to(vault).with_suffix('').as_posix() for p in visible}
        for path in visible:
            checked(vault, path)
            old = path.read_bytes()
            text = old.decode('utf-8')
            target = moves.get(path, path)
            origin = path.relative_to(vault).as_posix()
            destination = target.relative_to(vault).as_posix()
            entry = managed.get(path.relative_to(vault).as_posix())
            if entry:
                matched = matching_generated(text, entry['generated'])
                if matched is None:
                    raise ValueError('Generated note manually edited; preserved: ' + str(path))
                before, after = text.split(matched, 1)
                updated = retarget(before, mapping, origin, destination, notes) + matched + retarget(after, mapping, origin, destination, notes)
            else:
                updated = retarget(text, mapping, origin, destination, notes)
            if target != path or updated != text:
                originals[path] = old
                outputs[target] = (None if target != path else old, updated.encode('utf-8'))
        snapshot = checked(vault, vault / '.obsidian_agent/note-organization' / uuid.uuid4().hex)
        snapshot.mkdir(parents=True)
        report = dict(state='prepared', moved={a.relative_to(vault).as_posix(): b.relative_to(vault).as_posix() for a, b in moves.items()},
                      originals={p.relative_to(vault).as_posix(): digest(raw) for p, raw in originals.items()})
        atomic(snapshot / 'report.json', encoded(report))
        for path, raw in originals.items():
            atomic(snapshot / 'before' / path.relative_to(vault), raw)
        for store in stores:
            atomic(snapshot / (store.project_id + '-views.json'), encoded(manifests[store.project_id]))
        # Publish destinations before retiring any old address. Guarded writes preserve concurrent edits.
        for target, (expected, content) in outputs.items():
            guarded_atomic(target, content, expected, snapshot / 'displaced')
        for old, new in moves.items():
            retired = checked(vault, snapshot / 'retired' / old.relative_to(vault))
            retired.parent.mkdir(parents=True, exist_ok=True)
            if old.read_bytes() != originals[old]:
                raise ValueError('Note changed during organization; both versions preserved')
            os.rename(old, retired)
            if retired.read_bytes() != originals[old]:
                if not old.exists():
                    os.rename(retired, old)
                raise ValueError('Concurrent edit retained; inspect organization snapshot')
        for store in stores:
            manifest = manifests[store.project_id]
            for entry in manifest['files'].values():
                path = vault / entry['actual_path']
                if path in moves:
                    entry['actual_path'] = moves[path].relative_to(vault).as_posix()
            atomic(store.root / 'views.json', encoded(manifest))
        report['state'] = 'complete'
        atomic(snapshot / 'report.json', encoded(report))
        # Only empty directories within selected project areas are removed.
        for store in stores:
            for folder in ('주제', '결정', '이전 정리'):
                directory = checked(store.area, store.area / folder)
                if directory.is_dir() and not any(directory.iterdir()):
                    directory.rmdir()
    results = [project_records(vault, s.project_id) for s in stores]
    if any(r['conflicts'] for r in results):
        raise ValueError('Notes preserved; post-organization projection requires conflict review')
    return dict(moved=report['moved'], snapshot=snapshot.relative_to(vault).as_posix())
