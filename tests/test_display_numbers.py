"""Stable display numbers must not become a second store of chat content."""
import os
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from obsidian_agent.display_numbers import assign_numbers, numbered_projects, numbered_sources, read_numbers
from obsidian_agent.record_io import encoded, read_json
from tests.record_helpers import RecordCase


def chat(char, service='Claude', received='2026-12-01'):
    return dict(source_conversation_id=char * 64, service=service, last_received_at=received,
                title='same private title')


class DisplayNumbersTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))
        self.pid = self.reg['project_id']
        self.path = self.vault / '.obsidian_agent/display-numbers.json'

    def assign(self, *sources):
        return assign_numbers(self.vault, self.registry.list(), {self.pid: list(sources)})

    def test_read_only_snapshot_never_allocates_missing_numbers(self):
        self.assertEqual(read_numbers(self.vault), ({}, {}))
        self.assertFalse(self.path.exists())
        assigned = self.assign(chat('a'))
        self.registry.register(None, 'new project', ['claude'])
        with patch('obsidian_agent.display_numbers.atomic') as write:
            self.assertEqual(read_numbers(self.vault), assigned)
            write.assert_not_called()

    def test_existing_unreadable_file_cannot_be_reset(self):
        self.assign(chat('f'))
        before = self.path.read_bytes()
        with patch('obsidian_agent.display_numbers.read_json', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.assign(chat('a'))
        self.assertEqual(self.path.read_bytes(), before)

    def test_existing_numbers_work_in_read_only_vault_without_writing_lock_files(self):
        numbers = self.assign(chat('a'))
        with patch('obsidian_agent.display_numbers.recording_lock', side_effect=PermissionError):
            self.assertEqual(self.assign(chat('a')), numbers)
            self.assertEqual(numbered_projects(self.vault)[0]['project_number'], 1)
            with self.assertRaises(PermissionError):
                self.assign(chat('b'))
        self.assertEqual(read_numbers(self.vault), numbers)

    def test_first_assignment_matches_service_and_recency_then_only_appends(self):
        a, b = chat('a', 'Codex', '2026-12-17'), chat('b', received='2026-12-06')
        c, d = chat('c'), chat('d')
        projects, chats = self.assign(a, d, b, c)
        self.assertEqual(projects, {self.pid: 1})
        self.assertEqual(chats[self.pid], {'b'*64: 1, 'd'*64: 2, 'c'*64: 3, 'a'*64: 4})
        self.assertNotIn('private', self.path.read_text(encoding='utf-8'))
        a.update(title='a different title', last_received_at='2026-12-18')
        with patch('obsidian_agent.display_numbers.atomic') as write:
            self.assertEqual(self.assign(c, a, b), (projects, chats))
            write.assert_not_called()
        _, more = self.assign(chat('e', received='2026-12-19'))
        self.assertEqual(more[self.pid], {**chats[self.pid], 'e'*64: 5})
        self.assertEqual(self.assign(d)[1], more)

    def test_project_numbers_ignore_registry_order_changes_and_reserve_missing_ids(self):
        other = self.registry.register(None, 'other', ['claude'])
        self.assertEqual(numbered_projects(self.vault), [dict(self.reg, project_number=1),
                                                        dict(other, project_number=2)])
        self.registry._save([other])
        third = self.registry.register(None, 'third', ['claude'])
        self.assertEqual([r['project_number'] for r in numbered_projects(self.vault)], [2, 3])
        self.registry._save([third, other, self.reg])
        self.assertEqual([r['project_id'] for r in numbered_projects(self.vault)],
                         [self.pid, other['project_id'], third['project_id']])
        _, chats = self.assign(chat('a'), chat('b'))
        _, changed = assign_numbers(self.vault, self.registry.list(), {other['project_id']: [chat('b')]})
        self.assertEqual(chats[self.pid], changed[self.pid])
        self.assertEqual(changed[other['project_id']], {'b'*64: 1})

    def test_numbered_sources_return_live_rows_without_changing_inputs_or_originals(self):
        for service in ('codex', 'claude'):
            src = dict(self.source(), client=service, conversation_title='private title')
            self.store.append(encoded(src), src)
        before = self.store.verified_rows()
        registrations = self.registry.path.read_bytes()
        with patch('obsidian_agent.display_numbers.atomic') as write:
            with self.assertRaises(ValueError):
                numbered_sources(self.vault, 'missing')
            write.assert_not_called()
        rows = numbered_sources(self.vault, self.pid)
        self.assertEqual([(r['project_number'], r['chat_number'], r['service']) for r in rows],
                         [(1, 1, 'Claude'), (1, 2, 'Codex')])
        self.assertEqual(self.registry.path.read_bytes(), registrations)
        self.assertEqual(self.store.verified_rows(), before)
        self.assertNotIn('private', self.path.read_text(encoding='utf-8'))
        self.assertFalse((self.path.parent / 'project-groups.json').exists())
        latest = dict(self.source('t2'), client='claude', session_id='new', conversation_title='new')
        self.store.append(encoded(latest), latest)
        after = numbered_sources(self.vault, self.pid)
        self.assertEqual(after[:2], rows)
        self.assertEqual((after[2]['title'], after[2]['chat_number']), ('new', 3))

    def test_stale_registration_unknown_project_and_invalid_rows_do_not_allocate(self):
        stale = self.registry.list()
        self.registry.set_enabled(self.pid, False, self.reg['revision'])
        with self.assertRaises(ValueError):
            assign_numbers(self.vault, stale, {self.pid: [chat('a')]})
        with self.assertRaises(ValueError):
            assign_numbers(self.vault, self.registry.list(), {'unknown': [chat('a')]})
        for invalid in ([self.reg, self.reg], [{}], [None]):
            with self.subTest(registrations=invalid), self.assertRaises(ValueError):
                assign_numbers(self.vault, invalid, {})
        for rows in ([chat('z')], [chat('a'), chat('a')], [{}], [None]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.assign(*rows)
        self.assertFalse(self.path.exists())

    def test_corruption_does_not_silently_reassign_numbers(self):
        self.assign(chat('a'), chat('b'))
        data = read_json(self.path)
        for raw in (b'{}', b'{"schema":1,"schema":1}', encoded(dict(data, schema=True)),
                    encoded(dict(data, extra=0)), encoded(dict(data, projects={self.pid: 0})),
                    encoded(dict(data, chats={self.pid: {'a'*64: 1, 'b'*64: 1}})),
                    encoded(dict(data, chats={self.pid: {'a'*64: 2, 'b'*64: 1}}))):
            self.path.write_bytes(raw)
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.assign(chat('c'))
            self.assertEqual(self.path.read_bytes(), raw)

    def test_concurrent_updates_merge_under_recording_lock(self):
        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(self.assign, [chat(c) for c in 'abcdef']))
        numbers = self.assign()[1][self.pid]
        self.assertEqual(set(numbers), {c * 64 for c in 'abcdef'})
        self.assertEqual(sorted(numbers.values()), list(range(1, 7)))
