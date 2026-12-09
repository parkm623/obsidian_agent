from unittest.mock import patch
from tests.record_helpers import RecordCase
from obsidian_agent.history_import import import_history
from obsidian_agent.record_api import RecordingService
from obsidian_agent.record_views import project_records, locate_message, message_key
from obsidian_agent.record_io import read_json, digest, encoded


class HistoryChatLayoutTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.legacy_fixture = True

    def seed_legacy_daily(self):
        # Static pre-conversation-v1 fixture, independent of the new renderer.
        relative = 'projects/demo/대화/2026-01-01.md'
        parts = ['<!-- record-view:' + digest(relative.encode()) + ' -->']
        messages = {}
        for row in self.store.list():
            for msg in row['source']['messages']:
                key = message_key(row['record_id'], msg['message_id'])
                heading = 'message-' + key
                parts += ['## ' + heading, msg['text']]
                messages[key] = dict(note_path=relative, heading=heading,
                    raw_path=row['raw_path'], raw_sha256=row['raw_sha256'])
        generated = '\n'.join(parts) + '\n<!-- end-record-view -->\n'
        path = self.vault / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(generated, encoding='utf-8')
        (self.store.root/'views.json').write_bytes(encoded({'schema':1,
            'files':{relative:{'actual_path':relative,'generated':generated}},'messages':messages}))

    def save(self, chunk='turns-0-3', text='USER AND FINAL REPLY', url=None, title='동일 제목'):
        args = (self.vault, self.reg['project_id'],
                url or 'https://claude.ai/chat/11111111-1111-4111-8111-111111111111',
                title, chunk, text, 'conversation_text', 'partial')
        if self.legacy_fixture:
            with patch('obsidian_agent.history_import.project_records', return_value={}):
                result = import_history(*args)
            self.seed_legacy_daily()
            return result
        return import_history(*args)

    def enable(self):
        self.legacy_fixture = False
        return RecordingService(self.vault).rebuild(self.reg['project_id'], history_by_chat=True)

    def location(self, result, chunk='turns-0-3'):
        return locate_message(self.vault, self.reg['project_id'], result['record_id'], chunk)

    def test_migration_keeps_old_anchors_manual_notes_and_raw_then_is_idempotent(self):
        saved = self.save()
        old = self.location(saved)
        path = self.vault / old['note_path']
        with path.open('a', encoding='utf-8') as f:
            f.write('\nMY MANUAL NOTE\n')
        raw = self.store.read(saved['record_id'])[1]
        self.assertFalse(self.enable()['conflicts'])
        new = self.location(saved)
        self.assertNotEqual(new['note_path'], old['note_path'])
        text = path.read_text(encoding='utf-8')
        self.assertIn('## ' + old['heading'], text)
        self.assertIn(new['note_path'][:-3] + '#' + new['heading'], text)
        self.assertNotIn('USER AND FINAL REPLY', text)
        self.assertIn('MY MANUAL NOTE', text)
        self.assertEqual(self.store.read(saved['record_id'])[1], raw)
        self.assertFalse(project_records(self.vault, self.reg['project_id'])['written'])

    def test_same_chat_across_dates_and_title_changes_stays_one_file_sorted_by_turn(self):
        late = self.save('turns-20-29', 'LATE CHUNK')
        self.enable()
        path = self.location(late, 'turns-20-29')['note_path']
        with patch('obsidian_agent.record_views._day', return_value='2030-01-01'):
            early = self.save('turns-0-9', 'EARLY CHUNK', title='바뀐 제목')
        self.assertNotEqual(self.location(early, 'turns-0-9')['note_path'], path)
        path = self.location(late, 'turns-20-29')['note_path']
        self.assertTrue(path.endswith('/바뀐 제목.md'))
        text = (self.vault / path).read_text(encoding='utf-8')
        self.assertTrue(text.startswith('---\n'))
        self.assertIn('complete_transcript_verified: false', text)
        self.assertIn('> [!info]-', text)
        self.assertLess(text.index('EARLY CHUNK'), text.index('LATE CHUNK'))
        self.assertIn('바뀐 제목', text)
        other = self.save(url='https://claude.ai/chat/11111111-2222-4222-8222-222222222222')
        self.assertNotEqual(self.location(other)['note_path'], path)

    def test_edited_old_daily_view_is_kept_and_new_sources_remain_available(self):
        saved = self.save()
        old = self.location(saved)
        path = self.vault / old['note_path']
        path.write_text(path.read_text(encoding='utf-8').replace('USER AND FINAL REPLY', 'MANUAL EDIT'), encoding='utf-8')
        result = self.enable()
        self.assertIn(old['note_path'], result['conflicts'])
        self.assertIn('MANUAL EDIT', path.read_text(encoding='utf-8'))
        self.assertNotEqual(self.location(saved)['note_path'], old['note_path'])

    def test_failed_destination_does_not_retire_source_body(self):
        saved = self.save()
        old = self.location(saved)
        real = __import__('obsidian_agent.record_views', fromlist=['guarded_atomic']).guarded_atomic
        def fail_new(path, *args, **kwargs):
            if path.parent.name == '대화' and path.name != (self.vault / old['note_path']).name:
                raise ValueError('destination conflict')
            return real(path, *args, **kwargs)
        with patch('obsidian_agent.record_views.guarded_atomic', side_effect=fail_new):
            result = self.enable()
        self.assertTrue(result['conflicts'])
        self.assertEqual(self.location(saved), old)
        self.assertIn('USER AND FINAL REPLY', (self.vault / old['note_path']).read_text(encoding='utf-8'))
        self.assertFalse(project_records(self.vault, self.reg['project_id'])['conflicts'])
        self.assertNotEqual(self.location(saved)['note_path'], old['note_path'])

    def test_mixed_daily_hook_and_history_move_to_separate_conversations(self):
        hook = self.store.append(b'raw hook', self.source())
        saved = self.save()
        old = self.location(saved)
        self.enable()
        daily = (self.vault / old['note_path']).read_text(encoding='utf-8')
        self.assertNotIn('USER AND FINAL REPLY', daily)
        self.assertNotEqual(self.location(saved)['note_path'], old['note_path'])
        location = locate_message(self.vault, self.reg['project_id'], hook['record_id'], 'm1')
        self.assertNotEqual(location['note_path'], self.location(saved)['note_path'])
        self.assertIn('hello', (self.vault / location['note_path']).read_text(encoding='utf-8'))

    def test_user_renamed_daily_and_chat_notes_keep_working(self):
        saved = self.save()
        old = self.location(saved)
        original = self.vault / old['note_path']
        renamed_daily = original.with_name('renamed daily.md')
        original.rename(renamed_daily)
        project_records(self.vault, self.reg['project_id'])
        self.assertFalse(self.enable()['conflicts'])
        self.assertIn('채팅 본문으로 이동', renamed_daily.read_text(encoding='utf-8'))
        chat = self.vault / self.location(saved)['note_path']
        renamed_chat = chat.with_name('renamed chat.md')
        chat.rename(renamed_chat)
        for _ in range(2):
            self.assertFalse(project_records(self.vault, self.reg['project_id'])['conflicts'])
            self.assertEqual(self.location(saved)['note_path'], renamed_chat.relative_to(self.vault).as_posix())

    def test_layout_scope_and_unknown_turn_order_are_not_inferred(self):
        saved = self.save('part-unspecified', 'VISIBLE')
        (self.root / 'second').mkdir()
        self.registry.register(str(self.root / 'second'), 'other', ['claude'])
        self.enable()
        self.assertIn('순서 미확인', (self.vault / self.location(saved, 'part-unspecified')['note_path']).read_text(encoding='utf-8'))
        self.assertFalse((self.vault / 'projects/other/.obsidian_agent/records/views.json').exists())
        with self.assertRaises(ValueError):
            RecordingService(self.vault).rebuild(self.reg['project_id'], history_by_chat=False)
