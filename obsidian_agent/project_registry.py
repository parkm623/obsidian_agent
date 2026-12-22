"""Persistent opt-in projects. Reads never enable recording."""
import uuid
from pathlib import Path
from obsidian_agent.record_io import atomic, checked, digest, encoded, now, read_json, recording_lock
from obsidian_agent.shared_work import _project_name, project_lock


class ProjectRegistry:
    def __init__(self, vault):
        self.vault = Path(vault).absolute()
        checked(self.vault, self.vault)
        if not self.vault.is_dir():
            raise ValueError('Existing vault required')
        self.path = checked(self.vault, self.vault / '.obsidian_agent/projects.json')

    def _all(self):
        if not self.path.exists():
            return []
        data = read_json(checked(self.vault, self.path))
        if data.get('schema') != 1 or not isinstance(data.get('projects'), list):
            raise ValueError('Unsupported project registry')
        return data['projects']

    def list(self):
        return self._all()

    def get(self, project_id):
        for row in self._all():
            if row['project_id'] == project_id:
                return row
        raise ValueError('Unknown recording project')

    def area(self, project_id):
        reg = self.get(project_id)
        return checked(self.vault, self.vault / 'projects' / _project_name(reg['project_name']))

    def publication_lock(self):
        """Serialize registry replacement with queue writes, never a whole view rebuild.

        Registry writers already hold recording_lock. Never acquire it inside this lock.
        """
        return project_lock(self.vault, '_recording_registry')

    def _save(self, rows):
        with self.publication_lock():
            atomic(checked(self.vault, self.path), encoded({'schema': 1, 'projects': rows}))

    def bind_relay_source(self, rows, project_id, sources):
        """Publish the validated selection under the caller's recording lock."""
        row = next(row for row in rows if row['project_id'] == project_id)
        row['relay_sources'] = sources
        row['revision'] = digest(encoded({k: v for k, v in row.items() if k != 'revision'}))
        self._save(rows)

    def register(self, project_root, project_name, clients):
        root = None
        if project_root is not None:
            root = Path(project_root)
            if not root.is_absolute() or not root.is_dir():
                raise ValueError('Existing absolute project root required')
            checked(root, root)
            root = root.resolve()
        name = _project_name(project_name)
        from obsidian_agent.project_identity import valid_service
        if root is None:
            if not isinstance(clients, list) or len(clients) != 1 or not valid_service(clients[0]):
                raise ValueError('Folderless registration requires one service identifier')
        elif not isinstance(clients, list) or not clients or any(c not in ('codex', 'claude') for c in clients):
            raise ValueError('Supported recording clients: codex, claude')
        clients = sorted(set(clients))
        checked(self.vault, self.vault / 'projects' / name)
        with recording_lock(self.vault):
            rows = self._all()
            for row in rows:
                other = Path(row['project_root']) if row.get('project_root') is not None else None
                if root == other and name == row['project_name'] and clients == row['clients']:
                    return row
                if (root is not None and other is not None and
                        (root.is_relative_to(other) or other.is_relative_to(root))) or name.casefold() == row['project_name'].casefold():
                    raise ValueError('Project root/name overlaps an existing registration')
            stamp = now()
            row = dict(schema=1, project_id=str(uuid.uuid4()), project_name=name,
                       project_root=str(root) if root is not None else None, vault_root=str(self.vault), clients=clients,
                       enabled=True, activated_at=stamp, intervals=[{'start': stamp, 'end': None}])
            from obsidian_agent.drive_backup import default_enrollment
            enrollment = default_enrollment(self.vault)
            if enrollment:
                row['drive_backup'] = enrollment
            row['revision'] = digest(encoded(row))
            rows.append(row)
            self._save(rows)
            return row

    def set_enabled(self, project_id, enabled, expected_revision):
        if type(enabled) is not bool:
            raise ValueError('enabled must be boolean')
        with recording_lock(self.vault):
            rows = self._all()
            row = next((r for r in rows if r['project_id'] == project_id), None)
            if row is None or row['revision'] != expected_revision:
                raise ValueError('Read fresh registration revision')
            if row['enabled'] == enabled:
                return row
            row['enabled'] = enabled
            if enabled:
                row['intervals'].append({'start': now(), 'end': None})
            else:
                row['intervals'][-1]['end'] = now()
            row['revision'] = digest(encoded({k: v for k, v in row.items() if k != 'revision'}))
            self._save(rows)
            return row

    def resolve(self, cwd, client):
        from obsidian_agent.project_identity import resolve_project
        return resolve_project(self.vault, client, cwd=cwd)
