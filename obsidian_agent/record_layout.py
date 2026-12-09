"""Explicit, scoped migration from session views and opaque note names."""
import os
import re
import uuid
from pathlib import Path
from obsidian_agent.record_io import atomic, checked, digest, encoded, read_json, recording_lock, guarded_atomic
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records, _manifest
from obsidian_agent.project_notes import readable_name
from obsidian_agent.shared_work import WorkStore, _expiry, _now
from obsidian_agent.project_home import has_project_note


def rewrite_links(text, mapping):
    """Retarget navigation, never literal conversation/code examples."""
    fence = None
    output = []
    for line in text.splitlines(keepends=True):
        match = re.match(r'^\s*(`{3,}|~{3,})', line)
        if match:
            token = match[1]
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
            output.append(line)
            continue
        if fence is None:
            def replace(m):
                target, rest = m[1], m[2]
                updated = mapping.get(target, target)
                if updated != target and '|' not in rest:
                    rest += '|' + ('원문 ' if rest.startswith('#') else '') + Path(updated).name
                return '[[' + updated + rest + ']]'
            line = re.sub(r'\[\[([^#|\]]+)((?:[#|][^\]]*)?)\]\]', replace, line)
        output.append(line)
    return ''.join(output)


def merge_project_home(vault, project_id, navigation_paths=(), work_session=None, work_hash=None):
    """Merge human brief and generated overview, preserving originals for recovery."""
    store = RecordStore(vault, project_id)
    with recording_lock(store.vault):
        home = checked(store.vault, store.area / '프로젝트.md')
        brief = checked(store.vault, store.area / 'brief.md')
        legacy_key = (store.area / '개요.md').relative_to(store.vault).as_posix()
        home_key = home.relative_to(store.vault).as_posix()
        manifest = _manifest(store)
        entry = manifest['files'].get(legacy_key)
        if home.exists():
            if brief.exists() or entry:
                raise ValueError('Partial or conflicting merge; inspect preserved snapshots first')
            return dict(moved=[], snapshot=None)
        if not brief.is_file() or not entry:
            raise ValueError('Legacy brief and generated overview required')
        overview = checked(store.area, store.vault / entry['actual_path'])
        originals = {brief: brief.read_bytes(), overview: overview.read_bytes()}
        old = originals[overview].decode('utf-8').replace('\r\n', '\n')
        if not old.startswith(entry['generated']):
            raise ValueError('Overview generated area was edited; preserve and resolve first')
        mapping = {p.relative_to(store.vault).with_suffix('').as_posix(): home_key[:-3]
                   for p in (brief, overview)}
        mapping[legacy_key[:-3]] = home_key[:-3]
        introduction = rewrite_links(originals[brief].decode('utf-8').replace('\r\n', '\n'), mapping)
        # Links to the merged note itself become ordinary labels.
        introduction = re.sub(r'\[\[' + re.escape(home_key[:-3]) + r'(?:\|([^\]]+))?\]\]',
                              lambda m: m[1] or '프로젝트', introduction)
        generated = rewrite_links(entry['generated'], mapping)
        suffix = rewrite_links(old[len(entry['generated']):], mapping)
        changes = {home: (None, (introduction.rstrip() + '\n\n' + generated + suffix).encode())}
        paths = set(store.area.rglob('*.md'))
        for relative in navigation_paths:
            paths.add(checked(store.vault, store.vault / relative))
        for path in paths:
            if path in originals or '.obsidian_agent' in path.parts or path.name == '작업 현황.md':
                continue
            checked(store.vault, path)
            old_bytes = path.read_bytes()
            text = old_bytes.decode('utf-8').replace('\r\n', '\n')
            view = next((e for e in manifest['files'].values()
                         if store.vault / e['actual_path'] == path), None)
            if view:
                if not text.startswith(view['generated']):
                    raise ValueError('Generated view edited; resolve before merging')
                # The projection updates generated links after migration; only edit manual notes here.
                updated = view['generated'] + rewrite_links(text[len(view['generated']):], mapping)
            else:
                updated = rewrite_links(text, mapping)
            if updated != text:
                changes[path] = (old_bytes, updated.encode())
        work = WorkStore(store.vault)
        name = store.registry.get(project_id)['project_name']
        state = work.context(name)
        source_map = {old + '.md': new + '.md' for old, new in mapping.items()}
        needs_work = state.get('initialized') and any(s in source_map for s in state.get('sources', []))
        if needs_work and (not work_session or state.get('status') != 'in_progress'
                           or state.get('session_id') != work_session or state.get('content_hash') != work_hash
                           or _expiry(state['lease_expires_at']) <= _now()):
            raise ValueError('Claim current shared work before retargeting its source references')
        snapshot = store._path('home-snapshots/' + uuid.uuid4().hex)
        saved = {}
        for path, raw in {**originals, **{p: v[0] for p, v in changes.items() if v[0] is not None}}.items():
            relative = path.relative_to(store.vault).as_posix()
            filename = digest(relative.encode()) + '.md'
            atomic(snapshot / filename, raw)
            saved[relative] = dict(snapshot_file=filename, sha256=digest(raw))
        atomic(snapshot / 'views-before.json', encoded(manifest))
        report = dict(state='prepared', mapping=mapping, originals=saved)
        atomic(snapshot / 'manifest.json', encoded(report))
        for path, (expected, content) in changes.items():
            guarded_atomic(path, content, expected, store._path('manual-backups'))
        updated_work = work.remap_sources(name, work_session, work_hash, source_map) if needs_work else None
        del manifest['files'][legacy_key]
        manifest['files'][home_key] = dict(generated=generated, actual_path=home_key)
        atomic(store._path('views.json'), encoded(manifest))
        for path, expected in originals.items():
            # A concurrent editor's bytes are retained even when the retirement races.
            destination = snapshot / ('retired-' + digest(str(path).encode()) + '.md')
            if path.read_bytes() != expected:
                raise ValueError('Note changed before retirement; snapshots retained')
            os.replace(path, destination)
            if destination.read_bytes() != expected:
                if not path.exists():
                    os.rename(destination, path)
                raise ValueError('Concurrent edit retained; merge requires review')
        report['state'] = 'complete'
        atomic(snapshot / 'manifest.json', encoded(report))
    projection = project_records(vault, project_id)
    return dict(moved=list(mapping), snapshot=snapshot.relative_to(store.vault).as_posix(),
                projection=projection, work=updated_work)


def migrate_layout(vault, project_id, titles=None, work_session=None, work_hash=None):
    store = RecordStore(vault, project_id)
    projection = project_records(vault, project_id)
    if projection['conflicts']:
        raise ValueError('Resolve generated view conflicts before layout migration')
    with recording_lock(store.vault):
        manifest = _manifest(store)
        mapping, retired, changes, annotations = {}, {}, {}, {}
        for relative, entry in manifest['files'].items():
            parts = Path(relative).relative_to(store.area.relative_to(store.vault)).parts
            if len(parts) != 3 or parts[0] != '대화':
                continue
            path = checked(store.vault, store.vault / entry['actual_path'])
            if not path.exists():
                continue
            old = path.read_bytes()
            text = old.decode('utf-8').replace('\r\n', '\n')
            if not text.startswith(entry['generated']):
                raise ValueError('Legacy generated note was edited; preserved: ' + str(path))
            if manifest.get('layout') == 'conversation-v1':
                # The common projection already bridges known message identities.
                # Unmapped session notes and annotations cannot be assigned by date.
                continue
            daily_key = (store.area / '대화' / (parts[1] + '.md')).relative_to(store.vault).as_posix()
            daily = checked(store.vault, store.vault / manifest['files'][daily_key]['actual_path'])
            mapping[path.relative_to(store.vault).with_suffix('').as_posix()] = daily.relative_to(store.vault).with_suffix('').as_posix()
            suffix = text[len(entry['generated']):]
            if suffix.strip() not in ('', '## 내 메모'):
                annotations.setdefault(daily, []).append('\n### 이전 대화 메모 · ' + path.stem + '\n' + suffix)
            retired[path] = old
        for category in ('주제', '결정'):
            for path in checked(store.vault, store.area / category).glob('*.md'):
                checked(store.vault, path)
                if not re.fullmatch(r'[a-f0-9]{64}', path.stem):
                    continue
                old = path.read_bytes()
                text = old.decode('utf-8')
                match = re.search(r'^(`{3,})[^\n]*\n(.*?)\n\1\s*$', text, re.M | re.S)
                if not match or '<!-- managed-links -->' not in text:
                    raise ValueError('Unrecognized legacy note; preserved: ' + str(path))
                title = (titles or {}).get(path.stem, match[2])
                name = readable_name(title)
                target = checked(store.vault, path.with_name(name + '.md'))
                if target.exists() or target in changes:
                    raise ValueError('Readable note name collision: ' + str(target))
                mapping[path.relative_to(store.vault).with_suffix('').as_posix()] = target.relative_to(store.vault).with_suffix('').as_posix()
                tagged = f'---\ntags: [record-map]\n---\n<!-- record-note:{path.stem} -->\n\n'
                text = text.replace('# ' + category, '# ' + name, 1)
                if category == '결정':
                    text = re.sub(r'^소속 프로젝트:.*$', '프로젝트: ' + store.registry.get(project_id)['project_name'], text, flags=re.M)
                changes[target] = (None, (tagged + text).encode())
                retired[path] = old
        for path, chunks in annotations.items():
            old = path.read_bytes()
            changes[path] = (old, old + ''.join(chunks).encode())
        for path in store.area.rglob('*.md'):
            if '.obsidian_agent' in path.parts or path in retired or path.name == '작업 현황.md':
                continue
            checked(store.vault, path)
            old = path.read_bytes()
            base = changes[path][1] if path in changes else old
            # Preserve generated quotes; manual annotations still need live navigation.
            if '대화' in path.relative_to(store.area).parts:
                entry = next((e for e in manifest['files'].values()
                              if store.vault / e['actual_path'] == path), None)
                text = base.decode('utf-8').replace('\r\n', '\n')
                if entry is None or not text.startswith(entry['generated']):
                    continue
                generated = entry['generated']
                updated = (generated + rewrite_links(text[len(generated):], mapping)).encode()
            else:
                updated = rewrite_links(base.decode('utf-8'), mapping).encode()
            if updated != old:
                changes[path] = (old, updated)
        for path, (old, content) in list(changes.items()):
            if old is None:
                changes[path] = (old, rewrite_links(content.decode(), mapping).encode())
        if not mapping:
            return {'moved': [], 'snapshot': None, 'projection': projection}
        work = WorkStore(store.vault)
        name = store.registry.get(project_id)['project_name']
        state = work.context(name) if has_project_note(store.area, store.vault) else {'initialized': False}
        source_map = {old + '.md': new + '.md' for old, new in mapping.items()}
        needs_work = state.get('initialized') and any(s in source_map for s in state.get('sources', []))
        if needs_work and (not work_session or state.get('status') != 'in_progress'
                           or state.get('session_id') != work_session or state.get('content_hash') != work_hash
                           or _expiry(state['lease_expires_at']) <= _now()):
            raise ValueError('Claim current shared work before retargeting its source references')
        snapshot = store._path('layout-snapshots/' + uuid.uuid4().hex)
        original_paths = {}
        for path, raw in {**retired, **{p: pair[0] for p, pair in changes.items() if pair[0] is not None}}.items():
            relative = path.relative_to(store.vault).as_posix()
            identity = digest(relative.encode())
            atomic(snapshot / (identity + '.md'), raw)
            original_paths[relative] = {'snapshot_file': identity + '.md', 'sha256': digest(raw)}
        report = dict(mapping=mapping, originals=original_paths, state='prepared')
        atomic(snapshot / 'manifest.json', encoded(report))
        for path, (old, content) in changes.items():
            guarded_atomic(path, content, old, store._path('manual-backups'))
        updated_work = None
        if needs_work:
            updated_work = work.remap_sources(name, work_session, work_hash, source_map)
        for path, old in retired.items():
            destination = checked(store.vault, snapshot / ('retired-' + digest(str(path).encode()) + '.md'))
            if path.read_bytes() != old:
                raise ValueError('Note changed during migration; snapshots retained')
            os.replace(path, destination)
            if destination.read_bytes() != old:
                if not path.exists():
                    os.rename(destination, path)
                raise ValueError('Concurrent edit preserved; migration requires review')
        for relative in list(manifest['files']):
            actual = store.vault / manifest['files'][relative]['actual_path']
            if actual in retired:
                del manifest['files'][relative]
        # Remapped generated navigation must remain the baseline for subsequent rebuilds.
        for entry in manifest['files'].values():
            entry['generated'] = rewrite_links(entry['generated'], mapping)
        manifest['schema'] = 2
        atomic(store._path('views.json'), encoded(manifest))
        report['state'] = 'complete'
        atomic(snapshot / 'manifest.json', encoded(report))
    final = project_records(vault, project_id)
    return dict(moved=list(mapping), snapshot=snapshot.relative_to(store.vault).as_posix(),
                projection=final, work=updated_work)
