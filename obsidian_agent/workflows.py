"""Minimal legacy project bootstrap retained for pilot data migration tests."""
from pathlib import Path
from obsidian_agent.shared_work import _project_name
from obsidian_agent.record_io import atomic, checked


def create_project_workspace(vault_path, project_name):
    vault = Path(vault_path).absolute()
    area = checked(vault, vault / 'projects' / _project_name(project_name))
    area.mkdir(parents=True, exist_ok=True)
    brief = checked(vault, area / 'brief.md')
    if not brief.exists():
        atomic(brief, '# Project\n'.encode())
    return 'OK: project workspace ready.'
