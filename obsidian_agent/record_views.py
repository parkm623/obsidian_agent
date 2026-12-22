"""Readable, regenerable Obsidian projections with conflict detection."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from obsidian_agent.conversations import _fenced
from obsidian_agent.notes import extract_links
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_io import atomic, guarded_atomic, compact_generated_backup, matching_generated, checked, digest, encoded, read_json, recording_lock
from obsidian_agent.project_home import home_name, initial_project_text, project_note_path
from obsidian_agent.project_identity import auto_save_enabled
from obsidian_agent.message_origin import classify_messages, LABELS
from obsidian_agent.history_scope import scope_review_required
from obsidian_agent.record_chat_view import chat_path, render_chat
from obsidian_agent.view_recovery import PendingViews, generated_block, replay_interrupted_chat


def message_key(record_id, message_id):
    return digest(encoded([record_id, message_id]))


def _day(row, message=None):
    value = (message or {}).get('source_time')
    try:
        stamp = (datetime.fromtimestamp(value, timezone.utc) if type(value) in (int, float)
                 else datetime.fromisoformat(value))
        if stamp.tzinfo is None:
            raise ValueError('Ambiguous timezone')
    except (ValueError, TypeError, OverflowError, OSError):
        value = (row['source'].get('legacy_ref') or {}).get('received_at') or row['received_at']
        stamp = datetime.fromisoformat(value)
    return stamp.astimezone(timezone(timedelta(hours=9))).date().isoformat()


def _manifest(store):
    path = store._path('views.json')
    return read_json(path) if path.exists() else {'schema': 1, 'files': {}, 'messages': {}}


def _conversation_table(catalog, accepted, roster):
    columns = ['| 대화 제목 | AI | 최근 수집 | 수집 상태 |', '| --- | --- | --- | --- |']
    lines = ['## 대화 목록', '']
    def saved(chat):
        key = chat['note_path']
        target = Path(accepted.get(key, key)).with_suffix('').as_posix()
        title = chat['title'].replace('|', ' ')
        status = ('본문 미확보 ' + str(chat['missing_bodies']) + '건') if chat['missing_bodies'] else '수집된 범위'
        separator = '\\|' if roster else '|'
        services = ' · '.join(chat.get('services') or [chat['service']])
        return f"| [[{target}{separator}{title}]] | {services} | {chat['last_received_at'][:10]} | {status} |"
    ordered = sorted(catalog, key=lambda c: c['last_received_at'], reverse=True)
    if not roster:
        return lines + ['> 사용자와 AI가 나눈 발화를 보존합니다. 해석·요약은 자동 생성하지 않습니다.', ''] + columns + [saved(chat) for chat in ordered]
    from obsidian_agent.conversation_view import readable_name
    lines += ['Claude 프로젝트 화면에서 마지막으로 확인한 순서입니다.', ''] + columns
    by_url = {c['conversation_url']: c for c in catalog if c['service'] == 'Claude'}
    urls = set()
    for row in roster['chats']:
        url = row['url']
        urls.add(url)
        if url in by_url:
            lines.append(saved(by_url[url]))
        else:
            title = readable_name(row['title']).replace('(', '\\(').replace(')', '\\)')
            lines.append(f"| [{title}]({url}) | Claude | — | 본문 미수집 |")
    remaining = [c for c in ordered if c['service'] != 'Claude' or c['conversation_url'] not in urls]
    for pending, heading in ((False, '그 밖의 저장된 대화'), (True, '원래 대화 연결 대기')):
        section = [saved(c) for c in remaining if bool(c.get('link_pending')) == pending]
        if section:
            lines += ['', '### ' + heading, ''] + columns + section
    return lines


def project_records(vault, project_id, history_by_chat=None, *, claude_project_list=None):
    if history_by_chat is not None and history_by_chat is not True:
        raise ValueError('history_by_chat must be true to enable, or omitted to retain the current layout')
    store = RecordStore(vault, project_id)
    with recording_lock(store.vault):
        rows = store.verified_rows()
        classification = classify_messages(rows)
        historical_replacements = {r['source']['supersedes_record_id']: r['record_id'] for r in rows
                                   if r['source']['kind'] == 'history_import' and r['source'].get('supersedes_record_id')}
        manifest = _manifest(store)
        pending_views = PendingViews(store, manifest)
        if claude_project_list is not None:
            reg = store.registry.get(project_id)
            if not auto_save_enabled(reg) or 'claude' not in reg['clients']:
                raise ValueError('Project recording is stopped')
            manifest['claude_project_list'] = claude_project_list
        if history_by_chat is True:
            manifest['history_by_chat'] = True
        from obsidian_agent.conversation_view import build_conversations
        area = store.area.relative_to(store.vault).as_posix()
        hub = f'{area}/{home_name(store.area)}'
        unified_home = hub.endswith('/프로젝트.md')
        actual_home = project_note_path(store.vault, store.area) if unified_home else None
        hub_target = actual_home.relative_to(store.vault).with_suffix('').as_posix() if actual_home else hub[:-3]
        files, messages, catalog = build_conversations(store, rows, manifest, classification, hub_target)
        from obsidian_agent.conversation_titles import follow_titles
        title_warnings = follow_titles(store, manifest, catalog, messages)
        chats = dict(files)
        chat_by_path = {c['note_path']: c for c in catalog}
        path_ids = {path: cid for cid, path in manifest.get('conversation_paths', {}).items()}
        manifest['layout'] = 'conversation-v1'
        # Old note/heading addresses remain as redirects, including references in
        # work history and other projects. Never rewrite captured literal links.
        aliases = manifest.setdefault('message_aliases', {})
        def same_location(previous, desired):
            actual = manifest['files'].get(desired['note_path'], {}).get('actual_path', desired['note_path'])
            return previous['heading'] == desired['heading'] and previous['note_path'] in (desired['note_path'], actual)
        for key, previous in manifest['messages'].items():
            desired = messages.get(key)
            if desired and not same_location(previous, desired):
                aliases[previous['note_path'] + '#' + previous['heading']] = key
        bridges = {}
        for address, key in sorted(aliases.items()):
            desired = messages.get(key)
            if not desired:
                continue
            old_note, heading = address.split('#', 1)
            if not same_location(dict(note_path=old_note, heading=heading), desired):
                canonical = next((key for key, entry in manifest['files'].items() if entry['actual_path'] == old_note), old_note)
                bridges.setdefault(canonical, []).append((heading, desired))
        hub_lines = []
        legacy = [p for folder in ('주제', '결정', '이전 정리') for p in checked(store.vault, store.area / folder).glob('*.md')]
        work = store.area / '작업 현황.md'
        if work.exists():
            legacy.append(work)
        if legacy:
            hub_lines += ['', '### 이전 정리', '', '이전 정리는 보존하지만 기본 AI 인계 자료로 사용하지 않습니다.']
            for p in sorted(legacy):
                checked(store.vault,p)
                target = p.relative_to(store.vault).with_suffix('').as_posix()
                hub_lines.append(f'- [[{target}|{p.stem}]]')
        archive = checked(store.vault, store.area / '이전 자료')
        archived_notes = sorted(p for p in archive.rglob('*.md') if p.name != '목록.md')
        if archived_notes:
            archive_key = (archive / '목록.md').relative_to(store.vault).as_posix()
            hub_lines += ['', '### 이전 자료', '', f'[[{archive_key[:-3]}|이전 정리와 옛 출처 주소 보기]]']
            archive_lines = ['# 이전 자료', '', '현재 대화 목록과 구분해 보존한 과거 자료입니다. 자동으로 최신화하거나 AI 인계에 포함하지 않습니다.', '',
                             f'[[{hub_target}|현재 대화 목록]]', '']
            for p in archived_notes:
                checked(store.vault, p)
                target = p.relative_to(store.vault).with_suffix('').as_posix()
                archive_lines.append(f'- [[{target}|{p.relative_to(archive).with_suffix("").as_posix()}]]')
            files[archive_key] = '\n'.join(archive_lines) + '\n'
        # Commit destinations first; only then replace daily bodies with bridges.
        files = {**{n: files[n] for n in chats}, **{n: b for n, b in files.items() if n not in chats}}
        for old_note in bridges:
            if old_note not in files:
                files[old_note] = '# ' + Path(old_note).stem + ' · 이전 출처 안내\n\n채팅별 노트로 이동했습니다. 아래 링크는 기존 출처 주소를 보존합니다.\n'
        files[hub] = ''
        result = dict(written=[], unchanged=[], conflicts=[], warnings=title_warnings, revision=digest(encoded([r['receipt_sha256'] for r in rows])))
        accepted, pending_backups = {}, []
        for relative, body in files.items():
            if relative == hub:
                body = '\n'.join(_conversation_table(catalog, accepted, manifest.get('claude_project_list')) + hub_lines) + '\n'
            if relative in bridges:
                if any(d['note_path'] != relative and d['note_path'] not in accepted for _, d in bridges[relative]):
                    result['conflicts'].append(relative)
                    continue
                for heading, destination in bridges[relative]:
                    key = destination['note_path']
                    target = Path(accepted.get(key, manifest['files'].get(key, {}).get('actual_path', key))).with_suffix('').as_posix()
                    body += f'\n## {heading}\n\n[[{target}#{destination["heading"]}|채팅 본문으로 이동]]\n'
            identity = digest(relative.encode())
            prefix = f'<!-- record-view:{identity} -->\n'
            generated = generated_block(relative, body, conversation=relative in chats)
            path = checked(store.vault, store.vault / relative)
            previous = manifest['files'].get(relative)
            if previous and previous['actual_path'] != relative:
                mapped = checked(store.area, store.vault / previous['actual_path'])
                if path.exists() and mapped.exists() and not path.samefile(mapped) and prefix.encode().strip() in path.read_bytes():
                    result['conflicts'].append(relative)
                    continue
                if mapped.exists() or (not path.exists() and relative in pending_views.pending):
                    # A displaced note still owns its user-selected filename.
                    path = mapped
            # Locate renamed generated notes by a stable first-line marker.
            if not path.exists() and previous:
                candidates = [p for p in store.area.rglob('*.md') if '.obsidian_agent' not in p.parts
                              and (prefix in checked(store.vault, p).read_text(encoding='utf-8') if relative == hub and unified_home
                                   else prefix.rstrip('\n') in checked(store.vault, p).read_text(encoding='utf-8').splitlines())]
                if len(candidates) > 1:
                    result['conflicts'].append(relative)
                    continue
                if candidates:
                    path = candidates[0]
            actual = path.relative_to(store.vault).as_posix()
            expected = path.read_bytes() if path.exists() else None
            try:
                old_bytes = expected if expected is not None else pending_views.displaced(relative, actual)
            except ValueError:
                result['conflicts'].append(relative)
                continue
            # The generated baseline may itself contain literal CRLF from a
            # captured message. Normalizing only the existing file invents a
            # manual-edit conflict on the next rebuild and changes user notes.
            old = old_bytes.decode('utf-8') if old_bytes is not None else None
            suffix = '\n## 내 메모\n\n'
            preamble = initial_project_text() if relative == hub and unified_home else ''
            baseline = previous['generated'] if previous else generated
            if old is not None:
                embedded = relative == hub and unified_home
                matched = matching_generated(old, baseline, at_start=not (embedded and previous))
                if matched is None:
                    matched = pending_views.match(relative, actual, previous, old, embedded=embedded)
                if matched is None and previous:
                    matched = matching_generated(old, generated, at_start=not embedded)
                if matched is None and previous and relative in chats and relative not in bridges:
                    matched = replay_interrupted_chat(store, rows, manifest, chat_by_path.get(relative),
                                                      previous, old, hub_target)
                if matched is not None:
                    baseline = matched
                if embedded and matched is not None and old.count(matched) == 1:
                    preamble, suffix = old.split(matched)
                elif embedded and not previous and '<!-- record-view:' not in old and '<!-- end-record-view -->' not in old:
                    preamble = old.rstrip() + '\n\n'
                elif embedded or matched is None or not old.startswith(matched):
                    result['conflicts'].append(relative)
                    continue
                else:
                    suffix = old[len(matched):]
            content = preamble + generated + suffix
            if expected is not None and old == content:
                result['unchanged'].append(actual)
            else:
                pending_views.prepare(relative, actual, previous, generated, path_ids.get(relative), old_bytes)
                try:
                    backup = guarded_atomic(path, content.encode('utf-8'), expected, store._path('manual-backups'))
                    pending_backups.append((path, backup, expected, baseline))
                except ValueError:
                    result['conflicts'].append(relative)
                    continue
                result['written'].append(actual)
            manifest['files'][relative] = dict(previous or {}, generated=generated, actual_path=actual)
            accepted[relative] = actual
        for key, entry in messages.items():
            if entry['note_path'] in accepted:
                entry['note_path'] = accepted[entry['note_path']]
                manifest['messages'][key] = entry
        manifest['conversations'] = [dict(c, note_path=accepted.get(c['note_path'], c['note_path']))
                                     for c in catalog if c['note_path'] in accepted]
        manifest['revision'] = result['revision']
        atomic(store._path('views.json'), encoded(manifest))
        pending_views.finish(accepted, result['warnings'])
        for pending in pending_backups:
            try:
                compact_generated_backup(*pending)
            except (OSError, ValueError):
                result['warnings'].append('Recovery snapshot retained: ' + str(pending[0]))
        return result


def locate_message(vault, project_id, record_id, message_id):
    store = RecordStore(vault, project_id)
    row, _ = store.read(record_id)
    if not any(m['message_id'] == message_id for m in row['source']['messages']):
        raise ValueError('Source message not found')
    result = _manifest(store)['messages'].get(message_key(record_id, message_id))
    if not result:
        raise ValueError('Message view unavailable; rebuild views')
    path = checked(store.vault, store.vault / result['note_path'])
    if not path.exists() or ('## ' + result['heading']) not in path.read_text(encoding='utf-8'):
        raise ValueError('Message view changed; rebuild or resolve conflict')
    return result
