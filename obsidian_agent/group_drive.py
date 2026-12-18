"""Stage groups and fixed numbers for a connected Drive job. The plugin handles network access."""
import argparse
import json
from datetime import datetime
from pathlib import Path

from obsidian_agent import display_numbers
from obsidian_agent.drive_backup import _identifier, load_policy
from obsidian_agent.group_backup import _backup_path, _counts, _snapshot_bytes, preview_group_restore
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_io import atomic, checked, digest, encoded, guarded_atomic, now, read_json, recording_lock


def _result(snapshot, raw, **details):
    # Report coverage from the staged bytes. Keep the historical receipt key and target format.
    saved = json.loads(raw) if raw is not None else {}
    return dict(snapshot, **_counts(saved.get('settings'), saved.get('display_numbers')), **details)


class GroupDrive:
    """One vault-wide JSON in the explicitly authorized automation and folder."""

    def __init__(self, vault, automation_id, folder_id, *, include_numbers=True):
        if type(include_numbers) is not bool:
            raise ValueError('include_numbers must be a boolean')
        self.include_numbers = include_numbers
        self.groups = ProjectGroups(vault)
        self.vault = self.groups.vault
        self.target = dict(automation_id=_identifier(automation_id), folder_id=_identifier(folder_id))

    def _snapshot(self):
        policy = load_policy(self.vault)
        if not policy or not policy['enabled']:
            return dict(action='skipped', reason='no_active_policy'), None
        if any(policy[key] != value for key, value in self.target.items()):
            return dict(action='skipped', reason='target_mismatch'), None
        # Numbers can precede the first group. An explicitly emptied group registry also matters.
        if not checked(self.vault, self.groups.path).exists() and not (
                self.include_numbers and display_numbers._path(self.vault).exists()):
            return dict(action='skipped', reason='no_settings'), None
        raw = _snapshot_bytes(self.groups, include_numbers=self.include_numbers)
        sha = digest(raw)
        return dict(**self.target, name=f'obsidian-group-settings-{sha}.json', size=len(raw), sha256=sha), raw

    def _receipt(self, snapshot):
        key = digest(encoded(snapshot))
        return checked(self.vault, self.vault / '.obsidian_agent/group-drive-status' / (key + '.json'))

    def _evidence(self, snapshot):
        path = self._receipt(snapshot)
        if not path.exists():
            return dict(verified=False, previous_file_id=None)
        data = read_json(path)
        if (not isinstance(data, dict) or data.get('schema') != 1 or data.get('snapshot') != snapshot
                or data.get('download_hash_verified') is not True or data.get('restore_preview_verified') is not True
                or not isinstance(data.get('verified_at'), str)
                or datetime.fromisoformat(data['verified_at']).tzinfo is None):
            raise ValueError('Invalid group settings verification receipt')
        return dict(verified=True, previous_file_id=_identifier(data.get('file_id')), verified_at=data['verified_at'])

    def status(self):
        """Historical evidence for this exact snapshot and target, never a live Drive check."""
        snapshot, raw = self._snapshot()
        if raw is None:
            return _result(snapshot, raw, verified=False)
        return _result(snapshot, raw, **self._evidence(snapshot))

    def prepare(self, work):
        # No lock or vault write here. Recheck this snapshot immediately before upload.
        snapshot, raw = self._snapshot()
        if raw is None:
            return _result(snapshot, raw)
        evidence = self._evidence(snapshot)
        path = _backup_path(self.vault, Path(work) / snapshot['name'])
        if path.parent.exists():
            raise ValueError('Use a new group backup working directory')
        path.parent.mkdir(parents=True)
        guarded_atomic(path, raw, expected=None, backup_dir=path.parent)
        # Keep the target binding out of the exported JSON.
        guarded_atomic(path.parent / 'target.json', encoded(snapshot), expected=None, backup_dir=path.parent)
        return _result(snapshot, raw, action='lookup', path=str(path), previous_file_id=evidence['previous_file_id'])

    def _staged(self, work):
        snapshot, raw = self._snapshot()
        if raw is None:
            raise ValueError('Group backup is no longer eligible')
        path = _backup_path(self.vault, Path(work) / snapshot['name'])
        target = checked(path.parent, path.parent / 'target.json')
        if (not path.is_file() or path.read_bytes() != raw
                or not target.is_file() or target.read_bytes() != encoded(snapshot)):
            raise ValueError('Group settings, fixed numbers, target or staged file changed. Prepare a fresh backup')
        return snapshot, path, raw

    def check(self, work, missing_file_id=None):
        """Call only after the plugin finds no matching file, including uncertain uploads."""
        with recording_lock(self.vault):
            snapshot, path, raw = self._staged(work)
            if self._evidence(snapshot)['previous_file_id'] != missing_file_id:
                raise ValueError('Recheck the existing Drive file before uploading another copy')
            return _result(snapshot, raw, action='upload', path=str(path))

    def verify(self, work, downloaded, *, file_id, parent_id, name, size):
        """The caller supplies the plugin's actual metadata and raw download, never a URL."""
        snapshot, path, raw = self._staged(work)
        _identifier(file_id)
        if (parent_id != snapshot['folder_id'] or name != snapshot['name']
                or type(size) is not int or size != snapshot['size']):
            raise ValueError('Drive metadata does not match the expected group backup')
        source = _backup_path(self.vault, downloaded)
        if source.samefile(path) or digest(source.read_bytes()) != snapshot['sha256']:
            raise ValueError('Provide an independent Drive download with the expected hash')
        preview = preview_group_restore(self.vault, str(source))
        if not preview['can_restore'] or preview['sha256'] != snapshot['sha256']:
            raise ValueError('Downloaded group settings did not pass restore preview')

        # Do not hold the recording lock while the preview checks selected source sessions.
        with recording_lock(self.vault):
            if self._staged(work)[0] != snapshot:
                raise ValueError('Group settings changed during verification')
            receipt = dict(schema=1, snapshot=snapshot, file_id=file_id, verified_at=now(),
                           download_hash_verified=True, restore_preview_verified=True)
            atomic(self._receipt(snapshot), encoded(receipt))
        return _result(snapshot, raw, action='verified', file_id=file_id, verified_at=receipt['verified_at'],
                       warnings=sorted({w['status'] for w in preview['warnings']}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('vault')
    parser.add_argument('--automation-id', required=True)
    parser.add_argument('--folder-id', required=True)
    # A scheduled command created before v2 may explicitly prohibit uploading the number map.
    parser.add_argument('--include-numbers', action='store_true',
                        help='Include assigned and reserved IDs and numbers for an authorized combined backup')
    actions = parser.add_subparsers(dest='action', required=True)
    actions.add_parser('status')
    actions.add_parser('prepare').add_argument('work')
    check = actions.add_parser('check')
    check.add_argument('work')
    check.add_argument('--missing-file-id')
    verify = actions.add_parser('verify')
    verify.add_argument('work')
    verify.add_argument('downloaded')
    verify.add_argument('--file-id', required=True)
    verify.add_argument('--parent-id', required=True)
    verify.add_argument('--name', required=True)
    verify.add_argument('--size', type=int, required=True)
    args = vars(parser.parse_args())
    job = GroupDrive(args.pop('vault'), args.pop('automation_id'), args.pop('folder_id'),
                     include_numbers=args.pop('include_numbers'))
    result = getattr(job, args.pop('action'))(**args)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
