"""Prepare and rehearse one portable project ZIP locally, without modifying the vault."""
import argparse
import json
from pathlib import Path
import re
import zipfile
import zlib

from obsidian_agent import display_numbers, restore_archive
from obsidian_agent.daily_chat import policy_path
from obsidian_agent.drive_backup import load_policy
from obsidian_agent.group_backup import _snapshot_bytes
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.project_identity import valid_service
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_context import build_context
from obsidian_agent.record_io import checked, digest, encoded, now, read_json
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import locate_message


def _bindings(value):
    if not isinstance(value, dict) or any(
            not valid_service(service) or not isinstance(source, str) or not source.strip() or len(source) > 512
            for service, source in value.items()):
        raise ValueError('Invalid project source bindings')
    return value


def _recording_preferences(row):
    # Omit missing fields to retain legacy registrations. A Drive pause is device-only.
    result = {key: row[key] for key in ('auto_save', 'auto_context') if key in row}
    if any(type(value) is not bool for value in result.values()):
        raise ValueError('Invalid project recording preference')
    return result


def _registration(row):
    # Only public registry fields belong in a project archive. Unknown local
    # extensions may contain device setup or credentials, even in an enrollment.
    result = {key: row[key] for key in ('schema', 'project_id', 'project_name', 'project_root',
                                        'vault_root', 'clients', 'enabled', 'activated_at')}
    result.update(_recording_preferences(row))
    result['intervals'] = [dict(start=i['start'], end=i['end']) for i in row['intervals']]
    if 'relay_sources' in row:
        result['relay_sources'] = _bindings(row['relay_sources'])
    if 'drive_backup' in row:
        result['drive_backup'] = {key: row['drive_backup'][key] for key in
                                  ('provider', 'enabled', 'folder_id', 'automation_id', 'enrolled_at')}
    result['revision'] = digest(encoded(result))
    return result


def _settings(vault, registration):
    pid = registration['project_id']
    files = {'vault/.obsidian_agent/projects.json': encoded(dict(schema=1, projects=[registration]))}
    path = policy_path(vault)
    if path.is_file():
        policy = read_json(path)
        if (not isinstance(policy, dict) or policy.get('schema', 1) != 1
                or not isinstance(policy.get('sources'), dict)):
            raise ValueError('Invalid daily chat policy')
        sources = policy['sources']
        selected = {pid: _bindings(sources[pid])} if pid in sources else {}
        files['vault/.obsidian_agent/daily-chat.json'] = encoded(dict(schema=1, sources=selected))
    policy = load_policy(vault)
    if policy is not None:
        keys = ('schema', 'provider', 'enabled', 'default_for_new_projects', 'folder_id', 'automation_id')
        files['vault/.obsidian_agent/drive-backup.json'] = encoded({key: policy[key] for key in keys})
    return files


def _group_fingerprint(vault):
    # Do not allocate numbers or embed another project's group memberships.
    # A broken independent export must not stop the project ZIP from being made.
    try:
        groups = ProjectGroups(vault)
        if not checked(vault, groups.path).exists() and not display_numbers._path(vault).exists():
            return None, False
        return digest(_snapshot_bytes(groups)), False
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return None, True


_SENSITIVE = re.compile(r'(?:^|[._-])(?:credentials?|secrets?|tokens?|oauth|passwords?|id_rsa|id_ed25519)(?:[._-]|$)',
                        re.IGNORECASE)


def _safe_preferences(value):
    if isinstance(value, dict):
        for key, item in value.items():
            label = re.sub('[^a-z0-9]', '', key.casefold())
            if (re.search('credential|secret|token|password|passwd|passphrase|oauth|apikey|privatekey|cookie|sessionid'
                          '|authorization|^auth$|^key$', label) or not _safe_preferences(item)):
                return False
    if isinstance(value, list):
        return all(map(_safe_preferences, value))
    if isinstance(value, str):
        return not re.match(r'^(?:[A-Za-z]:[\\/]|/|\\\\|file:|bearer\s)', value.strip(), re.IGNORECASE)
    return True


def _references(vault):
    # Only include inert references known to the legacy ZIP reader. Never copy
    # repository configuration, workspace state, plugin code or credentials.
    repo = Path(__file__).resolve().parents[1]
    for name in ('docs/mcp-chat.md', 'docs/claude-project-instructions.md'):
        path = checked(repo, repo / name)
        if path.is_file():
            yield 'setup-reference/' + name, path.read_bytes()
    for name in ('graph.json', 'app.json', 'appearance.json', 'core-plugins.json'):
        path = checked(vault, vault / '.obsidian' / name)
        if not path.is_file():
            continue
        raw = path.read_bytes()
        try:
            obj = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=restore_archive._unique,
                             parse_float=restore_archive._finite, parse_constant=restore_archive._finite)
            if name == 'core-plugins.json':
                if not (isinstance(obj, dict) and all(type(v) is bool for v in obj.values())
                        or isinstance(obj, list) and all(isinstance(v, str) for v in obj)):
                    continue
            elif not isinstance(obj, dict):
                continue
            if _safe_preferences(obj):
                yield 'vault/.obsidian/' + name, raw
        except (ValueError, RecursionError):
            continue


def _project_file(area, path):
    parts = path.relative_to(area).parts
    # Auxiliary conversations are hidden from the main list, but immutable
    # receipts still link to the generated message headings in these notes.
    if parts[:2] == ('.obsidian_agent', '보조 기록') and path.suffix.lower() == '.md':
        return path.read_bytes()
    if parts[:2] != ('.obsidian_agent', 'records'):
        # Ordinary project notes, attachments and supporting files travel together.
        if (any(p.startswith('.') for p in parts) or path.name.casefold().startswith('index.sqlite3')
                or path.suffix.lower() in ('.toml', '.pem', '.key', '.p12', '.pfx', '.kdbx', '.env')
                or (path.suffix.lower() not in ('.md', '.canvas', '.base') and any(_SENSITIVE.search(p) for p in parts))):
            return None
        return path.read_bytes()
    if parts[2:] == ('mcp-chat.json',):
        config = read_json(path)
        if config.get('schema') != 1:
            raise ValueError('Invalid MCP chat configuration')
        return encoded({key: config[key] for key in ('schema', 'configured_at') if key in config})
    if parts[2:] in (('views.json',), ('state-coverage.json',)):
        return path.read_bytes()
    if len(parts) == 4 and parts[2] in ('raw', 'receipts') and path.suffix == '.json':
        return path.read_bytes()
    if len(parts) == 4 and parts[2] == 'migration-snapshots' and path.suffix == '.sqlite3':
        return path.read_bytes()
    if (parts[2] in ('manual-backups', 'manual-fragments', 'home-snapshots', 'layout-snapshots',
                     'title-link-backups') and path.suffix in ('.md', '.json')):
        return path.read_bytes()
    return None


def _snapshot(registry, project_id):
    vault = registry.vault
    registration = _registration(registry.get(project_id))
    area = registry.area(project_id)
    files = _settings(vault, registration)
    files.update(_references(vault))
    # Projects can be registered as parent/subfolder. Prune other registrations
    # before entering them, including their file names in neither ZIP nor manifest.
    other_areas = {vault / 'projects' / row['project_name'] for row in registry.list()
                   if row['project_id'] != project_id}
    excluded = []
    pending = [area] if area.is_dir() else []
    while pending:
        for path in sorted(pending.pop().iterdir()):
            if path in other_areas:
                continue
            checked(vault, path)
            if path.is_dir():
                pending.append(path)
            elif path.is_file():
                name = path.relative_to(vault).as_posix()
                raw = _project_file(area, path)
                if raw is None:
                    excluded.append(name)
                else:
                    files['vault/' + name] = raw
    return registration, files, excluded


def _write_member(z, name, raw):
    # Probe large members only until the reader's maximum ratio is satisfied.
    # zipfile uses raw deflate, so no zlib wrapper is counted in this size.
    mib = restore_archive._MIB
    mode = zipfile.ZIP_DEFLATED
    if len(raw) > mib:
        compressor = zlib.compressobj(wbits=-15)
        size = 0
        for offset in range(0, len(raw), mib):
            size += len(compressor.compress(raw[offset:offset + mib]))
            if 500 * size >= len(raw):
                break
        else:
            if 500 * (size + len(compressor.flush())) < len(raw):
                mode = zipfile.ZIP_STORED
    z.writestr(name, raw, compress_type=mode)


def _round_trip(archive, files, manifest, restored):
    with zipfile.ZipFile(archive, 'x', compression=zipfile.ZIP_DEFLATED) as z:
        for name, raw in files.items():
            _write_member(z, name, raw)
        _write_member(z, 'manifest.json', encoded(manifest))
    restored.mkdir()
    with zipfile.ZipFile(archive) as z:
        entries = restore_archive._inspect(z)
        if restore_archive._manifest(z, entries) != manifest or entries.keys() != files.keys():
            raise ValueError('Unexpected archive manifest or entries')
        for name, expected in files.items():
            raw = z.read(name)
            if raw != expected:
                raise ValueError('Backup entry differs from captured bytes')
            if name in restore_archive._REFERENCE:
                continue
            target = checked(restored, restored / name)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as handle:
                handle.write(raw)
            if target.read_bytes() != expected:
                raise ValueError('Restored file differs from captured bytes')


def rehearse(vault, project_id, output):
    registry = ProjectRegistry(vault)
    output = Path(output).absolute()
    checked(Path(output.anchor), output)
    if output.exists() or output.resolve().is_relative_to(registry.vault.resolve()):
        raise ValueError('Use a new output directory outside the live vault')
    # Take two read-only snapshots. No locks, flushing or note regeneration in the live vault.
    registration, files, excluded = _snapshot(registry, project_id)
    group_sha, group_invalid = _group_fingerprint(registry.vault)
    if files != _snapshot(registry, project_id)[1]:
        raise ValueError('Source changed during capture. Retry the rehearsal.')
    manifest = dict(schema=1, created_at=now(), project_id=project_id,
                    project_name=registration['project_name'],
                    group_settings_sha256=group_sha, group_settings_invalid=group_invalid,
                    scope='received records and selected project files only', excluded=excluded,
                    limitations=['uncollected chats and attachments excluded',
                                 'MCP relays are not verified service originals',
                                 'hooks, machine configuration and disposable indexes excluded',
                                 'groups and fixed numbers use the separate settings backup',
                                 'local rehearsal only, cloud backup not verified'],
                    files={key: dict(sha256=digest(raw), size=len(raw)) for key, raw in files.items()})
    output.mkdir(parents=True)
    archive, restored = output / 'selected-project.zip', output / 'restored'
    _round_trip(archive, files, manifest, restored)
    store = RecordStore(restored / 'vault', project_id)
    verified = store.verify()
    indexed = store.rebuild_index()
    links, missing = 0, []
    for row in store.list():
        for message in row['source']['messages']:
            try:
                locate_message(store.vault, project_id, row['record_id'], message['message_id'])
                links += 1
            except ValueError as error:
                missing.append(dict(record_id=row['record_id'], message_id=message['message_id'], reason=str(error)))
    context = build_context(store.vault, project_id)
    report = dict(created_at=now(), archive=str(archive), archive_bytes=archive.stat().st_size,
                  archive_sha256=digest(archive.read_bytes()), restored_vault=str(store.vault),
                  group_settings_sha256=group_sha, group_settings_invalid=group_invalid,
                  files=len(files), source_bytes=sum(map(len, files.values())),
                  **verified, **indexed, verified_message_links=links, unavailable_message_links=missing,
                  restored_context_sequence=context['through_sequence'],
                  restored_context_nonempty=bool(context['text']),
                  local_restore_verified=not missing and bool(context['text']),
                  cloud_upload_verified=False, automatic_backup_enabled=False,
                  limitations=manifest['limitations'])
    (output / 'report.json').write_bytes(encoded(report))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('vault')
    parser.add_argument('project_id')
    parser.add_argument('output')
    args = parser.parse_args(argv)
    print(json.dumps(rehearse(args.vault, args.project_id, args.output), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
