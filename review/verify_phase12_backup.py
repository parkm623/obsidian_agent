"""Offline regression rehearsal for this workspace's project 1. No writes to the live vault."""
import argparse
import asyncio
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from obsidian_agent import display_numbers, portable_backup, restore_archive, restore_vault, sync_log
from obsidian_agent.config import load_settings
from obsidian_agent.daily_chat import policy_path
from obsidian_agent.drive_backup import load_policy
from obsidian_agent.drive_sync import sync_once
from obsidian_agent.group_backup import export_group_settings
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.project_session import identify
from obsidian_agent.record_io import checked, digest, encoded, read_json
from obsidian_agent.record_store import RecordStore
from obsidian_agent.sync_settings import portable_settings
from tests.test_drive_sync import Cloud


def require(ok, message):
    if not ok:
        raise ValueError(message)


def snapshot(store):
    """Include only the selected recordings, their rendered notes and portable metadata."""
    vault, pid = store.vault, store.project_id
    if any(store.registry.area(r['project_id']).is_relative_to(store.area)
           for r in store.registry.list() if r['project_id'] != pid):
        raise ValueError('This rehearsal requires a project without nested registrations')
    source = portable_backup._registration(store.registry.get(pid))
    files = portable_backup._settings(vault, source)
    numbers, chats = display_numbers.read_numbers(vault)
    require(numbers.get(pid) == 1, 'Expected project number 1')
    files['vault/.obsidian_agent/display-numbers.json'] = encoded(
        display_numbers.number_registry({pid: 1}, {pid: chats[pid]}))
    settings = ProjectGroups(vault)._load()
    groups = [g for g in settings['groups'] if {x['project_id'] for x in g['members']} == {pid}]
    defaults = {pid: settings['defaults'][pid]} if settings['defaults'].get(pid) in {
        g['group_id'] for g in groups} else {}
    files['vault/.obsidian_agent/project-groups.json'] = encoded(
        dict(schema=1, groups=groups, defaults=defaults))

    paths = [store._path('views.json'), store._path('mcp-chat.json')]
    for folder in ('receipts', 'raw'):
        paths.extend(store._path(folder).glob('*.json'))
    for item in read_json(store._path('views.json'))['files'].values():
        paths.append(restore_vault._note_path(store, item['actual_path']))
    for path in paths:
        key = 'vault/' + path.relative_to(vault).as_posix()
        files[key] = portable_backup._project_file(store.area, checked(vault, path))
        require(files[key] is not None, 'Unsupported recording file')
    return files


def immutable(store):
    # verified_rows checks both the receipt checksum and the raw bytes.
    return {row['record_id']: (row['receipt_sha256'], row['raw_sha256']) for row in store.verified_rows()}


def exercise_relay(vault, pid):
    question, answer = '테스트 질문 ✓\n  원문', '테스트 답변 ✓\n  원문'
    source = read_json(policy_path(vault))['sources'][pid]['claude']
    result = asyncio.run(identify(SimpleNamespace(vault_path=vault, config={}), 'claude',
                                  source_project=source, new_chat=True, query=question))
    require(result.get('project_id') == pid and result.get('relay_key'), 'No scoped Claude relay')
    key = result['relay_key']
    chat = McpChat(vault, pid)
    saved = chat.sync(key, 't1', question, service='claude')
    reply = chat.reply(key, 't1', answer)
    for item, text in ((saved, question), (reply, answer)):
        require(item.get('saved') and item.get('notes_updated'), 'Claude note update failed')
        receipt, _ = chat.store.read(item['record_id'])
        require(receipt['source']['messages'][0]['text'] == text, 'Changed relay text')


def verify(vault, pid, work, relay):
    store = RecordStore(vault, pid)
    original = immutable(store)
    expected_settings = portable_settings(vault, [pid])
    drive = Cloud()
    initial = sync_once(vault, drive, project_ids=[pid])
    require(initial['uploaded_records'] == len(original), 'Incomplete initial Drive mock')
    if relay:
        exercise_relay(vault, pid)
    current = immutable(store)
    require(original.items() <= current.items(), 'An existing record changed')
    require(len(current) == len(original) + (2 if relay else 0), 'Unexpected number of new records')
    delta = sync_once(vault, drive, project_ids=[pid])
    require(delta['uploaded_records'] == len(current) - len(original), 'Incorrect delta')
    require(not sync_once(vault, drive, project_ids=[pid])['uploaded_records'], 'Repeated upload')
    _, packets = sync_log.pull(drive, {}, [pid])
    remote = {p['receipt']['record_id']: (p['receipt']['receipt_sha256'],
                                         digest(base64.b64decode(p['raw_b64'], validate=True)))
              for p in packets}
    require(len(packets) == len(current) and remote == current, 'Drive mock records differ')

    settings = work / 'settings.json'
    export = export_group_settings(vault, settings)
    report = portable_backup.rehearse(vault, pid, work / 'archive')
    require(report['local_restore_verified'], 'Project ZIP verification failed')
    require(export['sha256'] == report['group_settings_sha256'], 'Group snapshot mismatch')
    target = work / 'restored'
    part = restore_archive.extract_project(Path(report['archive']), target)
    restore_vault.restore_registrations(target, target, {pid: part}, {}, load_policy(vault)['folder_id'])
    count, links = restore_vault.verify_project(target, pid)
    require(immutable(RecordStore(target, pid)) == current, 'Restored records differ')
    restored = restore_vault.restore_groups(target, settings)
    # Restore rotates local group revisions, so compare canonical portable settings.
    require(portable_settings(target, [pid]) == expected_settings, 'Restored project settings differ')
    return dict(original_records=len(original), restored_records=count, message_links=links,
                mock_drive_records=len(packets), mock_drive_delta=delta['uploaded_records'],
                restored_groups=restored['group_count'], restored_numbers=restored['chat_number_count'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exercise-relay', action='store_true', help='Test a synthetic Q&A on the private copy')
    args = parser.parse_args()
    vault = load_settings(ROOT).vault_path
    pid, = [pid for pid, number in display_numbers.read_numbers(vault)[0].items() if number == 1]
    root = ProjectRegistry(vault).get(pid)['project_root']
    require(root and Path(root).resolve() == ROOT, 'Project 1 is not this workspace')
    live = RecordStore(vault, pid)
    temp = checked(ROOT, ROOT / '.test-tmp')
    require(not temp.resolve().is_relative_to(vault), 'Choose a workspace outside the live vault')
    temp.mkdir(exist_ok=True)
    before = snapshot(live)
    try:
        with tempfile.TemporaryDirectory(dir=temp) as directory:
            work = Path(directory)
            for name, raw in before.items():
                path = checked(work, work / name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(raw)
            # Keep title refreshes independent of the current PC's session index.
            with patch.dict(os.environ, CODEX_HOME=str(work)):
                report = verify(work / 'vault', pid, work, args.exercise_relay)
    finally:
        require(snapshot(live) == before, 'Source changed during verification. Retry with a stable source.')
    print(json.dumps(dict(report, live_snapshot_unchanged=True)))


if __name__ == '__main__':
    main()
