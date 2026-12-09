"""Canonical project note, with explicit compatibility for unconverted projects."""


def home_name(area):
    if (area / '프로젝트.md').exists():
        return '프로젝트.md'
    if (area / 'brief.md').exists() or (area / '개요.md').exists():
        return '개요.md'
    return '프로젝트.md'


def project_note_path(vault, area):
    # Local import keeps shared_work -> record_io's lock dependency acyclic.
    from obsidian_agent.record_io import checked, read_json, digest
    home = checked(vault, area / '프로젝트.md')
    brief = checked(vault, area / 'brief.md')
    for path in (home, brief):
        if path.is_file():
            return path
    manifest_path = checked(vault, area / '.obsidian_agent/records/views.json')
    if manifest_path.exists():
        key = home.relative_to(vault).as_posix()
        entry = read_json(manifest_path).get('files', {}).get(key)
        if entry:
            candidate = checked(area, vault / entry['actual_path'])
            marker = '<!-- record-view:' + digest(key.encode()) + ' -->'
            if candidate.is_file() and candidate.suffix == '.md' and marker in candidate.read_text(encoding='utf-8').splitlines():
                return candidate
            if not candidate.exists():
                matches = [p for p in area.rglob('*.md') if '.obsidian_agent' not in p.parts
                           and marker in checked(area, p).read_text(encoding='utf-8').splitlines()]
                if len(matches) > 1:
                    raise ValueError('Ambiguous project note identity')
                if matches:
                    return matches[0]
    return None


def has_project_note(area, vault):
    return project_note_path(vault, area) is not None


def initial_project_text():
    return '# 프로젝트\n\n#record-map\n\n사용자 요청으로 이 프로젝트의 대화를 보존합니다. 목적과 범위는 여기에 정리합니다.\n\n'
