"""An interrupted Codex projection must remain usable by both backup paths."""
import os
from pathlib import Path
from unittest.mock import patch

from obsidian_agent import portable_backup, restore_archive, restore_vault
from obsidian_agent.record_io import atomic, encoded, read_json
from obsidian_agent.record_views import locate_message, message_key, project_records
from tests.test_drive_sync import SyncCase


class RecoveredNoteBackupTests(SyncCase):
    def append_event(self, turn, role, text):
        event, field = ('UserPromptSubmit', 'prompt') if role == 'user' else ('Stop', 'last_assistant_message')
        source = self.source(turn)
        source.update(event_name=event, conversation_title='중단된 대화')
        source['messages'][0].update(message_id=field, role=role, text=text, pointer='/' + field)
        raw = encoded(dict(session_id=source['session_id'], turn_id=turn, hook_event_name=event,
                           conversation_title=source['conversation_title'], **{field: text})) + b'\r\n'
        return self.store.append(raw, source)

    def test_interrupted_reply_and_next_turn_keep_links_on_restore_and_sync(self):
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))
        first = self.append_event('one', 'user', '첫 질문')
        self.assertFalse(project_records(self.a, self.pid)['conflicts'])
        original = locate_message(self.a, self.pid, first['record_id'], 'prompt')
        relative = original['note_path']
        note = self.a / relative
        manifest = self.store._path('views.json')
        baseline = manifest.read_bytes()
        self.assertEqual(self.sync(self.a)['uploaded_records'], 1)
        self.assertEqual(self.sync(self.b, project_roots=self.bind)['downloaded_records'], 1)

        def interrupt(path, data):
            if path == manifest:
                raise OSError('interrupted manifest write')
            atomic(path, data)

        reply = self.append_event('one', 'assistant', '첫 답변\r\n두 번째 줄')
        before = self.raw(self.a)
        with patch('obsidian_agent.record_views.atomic', side_effect=interrupt):
            with self.assertRaisesRegex(OSError, 'interrupted manifest write'):
                project_records(self.a, self.pid)
        self.assertEqual(manifest.read_bytes(), baseline)
        self.assertIn('첫 답변'.encode(), note.read_bytes())
        memo = '개인 메모  \r\n다음 줄\n마지막 줄  '.encode()
        with note.open('ab') as f:
            f.write(memo)

        question = self.append_event('two', 'user', '다음 질문')
        answer = self.append_event('two', 'assistant', '다음 답변 ✓')
        raw = self.raw(self.a)
        self.assertTrue(before.items() <= raw.items())
        result = project_records(self.a, self.pid)
        self.assertEqual(result['conflicts'], [])
        self.assertIn(relative, result['written'])
        recovered = note.read_bytes()
        self.assertTrue(recovered.endswith(memo))
        self.assertEqual(locate_message(self.a, self.pid, first['record_id'], 'prompt'), original)
        links = read_json(manifest)['messages']
        self.assertEqual(len(links), 4)

        self.assertEqual(self.append_event('two', 'assistant', '다음 답변 ✓'), answer)
        retry = project_records(self.a, self.pid)
        self.assertEqual((retry['conflicts'], retry['written']), ([], []))
        self.assertEqual(note.read_bytes(), recovered)
        self.assertEqual(self.raw(self.a), raw)

        report = portable_backup.rehearse(self.a, self.pid, self.root / 'archive')
        self.assertTrue(report['local_restore_verified'])
        self.assertEqual(report['verified_message_links'], 4)
        restored = self.root / 'restored'
        part = restore_archive.extract_project(Path(report['archive']), restored)
        restore_vault.restore_registrations(restored, restored, {self.pid: part}, {}, 'nightly')
        self.assertEqual(restore_vault.verify_project(restored, self.pid), (4, 4))

        self.assertEqual(self.sync(self.a)['uploaded_records'], 3)
        download = self.sync(self.b)
        self.assertEqual((download['status'], download['downloaded_records']), ('synced', 3))
        self.cloud.writes.clear()
        for vault in (self.a, self.b):
            again = self.sync(vault)
            self.assertEqual((again['uploaded_records'], again['downloaded_records']), (0, 0))
        self.assertEqual(self.cloud.writes, [])

        for vault in (self.a, restored, self.b):
            with self.subTest(vault=vault.name):
                self.assertEqual(self.raw(vault), raw)
                body = (vault / relative).read_bytes()
                # Drive regenerates the note from receipts. Only the ZIP carries the local memo.
                self.assertEqual(body, recovered.removesuffix(memo) if vault == self.b else recovered)
                for number, row in enumerate((first, reply, question, answer), 1):
                    message, = row['source']['messages']
                    key = message_key(row['record_id'], message['message_id'])
                    link = locate_message(vault, self.pid, row['record_id'], message['message_id'])
                    self.assertEqual(link, links[key])
                    role = '사용자' if message['role'] == 'user' else 'Codex'
                    self.assertEqual(link, dict(note_path=relative, heading=f'{number}. {role}',
                                                raw_path=row['raw_path'], raw_sha256=row['raw_sha256']))
                    self.assertEqual(body.count(message['text'].encode()), 1)
