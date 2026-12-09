"""Human-owned topics, sourced decisions and explicit graph connections."""
import re
from pathlib import Path
from obsidian_agent.conversations import _fenced
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_io import atomic, guarded_atomic, checked, digest, encoded, recording_lock
from obsidian_agent.record_views import locate_message
from obsidian_agent.project_home import home_name, project_note_path
from obsidian_agent.message_origin import classify_messages


def readable_name(title):
    value = re.sub(r'[<>:"/\\|?*\[\]#^\x00-\x1f]', ' ', title)
    value = re.sub(r'\s+', ' ', value).strip(' .')[:48].rstrip(' .') or '기록'
    if value.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(10)), *(f'LPT{i}' for i in range(10))}:
        value = '기록 - ' + value
    return value


class ProjectNotes:
    def __init__(self, vault, project_id):
        self.store = RecordStore(vault, project_id)

    def _result(self, path):
        return {'path': path.relative_to(self.store.vault).as_posix(), 'content_hash': digest(path.read_bytes())}

    def _create(self, category, identity, text, links, title=None):
        folder = checked(self.store.vault, self.store.area / category)
        marker = f'<!-- record-note:{identity} -->'
        candidates = [p for p in folder.glob('*.md') if marker in checked(self.store.vault, p).read_text(encoding='utf-8').splitlines()]
        if len(candidates) > 1:
            raise ValueError('Ambiguous note identity')
        if candidates:
            return self._result(candidates[0])
        legacy = checked(self.store.vault, folder / (identity + '.md'))
        if legacy.exists():
            return self._result(legacy)  # Explicit layout migration handles old references.
        name = readable_name(title or text)
        path = checked(self.store.vault, folder / (name + '.md'))
        if path.exists():
            path = checked(self.store.vault, folder / (name + ' - ' + identity[:12] + '.md'))
        if path.exists():
            raise ValueError('Note name collision; existing note preserved')
        if not path.exists():
            home = self.store.area / home_name(self.store.area)
            if home.name == '프로젝트.md':
                home = project_note_path(self.store.vault, self.store.area) or home
            hub = home.relative_to(self.store.vault).with_suffix('').as_posix()
            navigation = f'소속 프로젝트: [[{hub}|프로젝트 개요]]' if category == '주제' else '프로젝트: ' + self.store.registry.get(self.store.project_id)['project_name']
            body = f'---\ntags: [record-map]\n---\n{marker}\n\n# {name}\n\n{navigation}\n\n' + '\n'.join(_fenced(text))
            body += '\n\n## 출처\n\n' + '\n'.join(f'- [[{link}|대화 원문 {number}]]' for number, link in enumerate(links, 1))
            body += '\n\n<!-- managed-links -->\n<!-- end-managed-links -->\n'
            atomic(path, body.encode('utf-8'))
        return self._result(path)

    def create_topic(self, title):
        if not isinstance(title, str) or not title.strip() or len(title) > 500:
            raise ValueError('Topic title required (maximum 500 characters)')
        with recording_lock(self.store.vault):
            return self._create('주제', digest(title.strip().encode()), title.strip(), [])

    def record_decision(self, text, sources, title=None):
        if not isinstance(text, str) or not text.strip() or not isinstance(sources, list) or not sources:
            raise ValueError('Decision text and message sources required')
        with recording_lock(self.store.vault):
            links = []
            classification = classify_messages(self.store.list())
            for source in sources:
                if classification.get((source['record_id'], source['message_id']), {}).get('excluded_from_context'):
                    raise ValueError('App-generated messages cannot serve as decision sources; use an actual conversation message')
                target = locate_message(self.store.vault, self.store.project_id, source['record_id'], source['message_id'])
                links.append(Path(target['note_path']).with_suffix('').as_posix() + '#' + target['heading'])
            if title is not None and (not isinstance(title, str) or not title.strip()):
                raise ValueError('Decision title must be nonempty')
            return self._create('결정', digest(encoded([text, sources])), text, links, title)

    def update_links(self, note_path, targets, expected_hash):
        with recording_lock(self.store.vault):
            path = checked(self.store.area, self.store.vault / note_path)
            relative = path.relative_to(self.store.area)
            if len(relative.parts) != 2 or relative.parts[0] not in ('주제', '결정') or path.suffix != '.md':
                raise ValueError('Only topic and decision relation sections are editable')
            old = path.read_bytes()
            if digest(old) != expected_hash:
                raise ValueError('Read fresh note hash before editing links')
            if not isinstance(targets, list):
                raise ValueError('targets must be a list')
            links = []
            for target in targets:
                if not isinstance(target, str) or any(c in target for c in ('[', ']', '|', '\n', '\r', '#')):
                    raise ValueError('Invalid link target')
                node = checked(self.store.area, self.store.vault / target)
                if '.obsidian_agent' in node.parts or not node.is_file() or node.suffix != '.md':
                    raise ValueError('Existing project Markdown target required')
                links.append(node.relative_to(self.store.vault).with_suffix('').as_posix())
            text = old.decode('utf-8')
            start, end = '<!-- managed-links -->', '<!-- end-managed-links -->'
            if text.count(start) != 1 or text.count(end) != 1:
                raise ValueError('Relation section changed; preserve manual content')
            before, rest = text.split(start)
            _, after = rest.split(end)
            replacement = before + start + '\n' + ''.join(f'- [[{link}|{Path(link).name}]]\n' for link in sorted(set(links))) + end + after
            guarded_atomic(path, replacement.encode('utf-8'), old, self.store._path('manual-backups'))
            return self._result(path)
