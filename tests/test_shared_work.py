import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

from obsidian_agent.shared_work import WorkStore, project_lock


def claim_worker(vault, digest, gate, results):
    gate.wait()
    try:
        results.put(('ok', WorkStore(vault).begin('demo', 'same-label', digest)))
    except ValueError as exc:
        results.put(('error', str(exc)))


def crash_worker(vault, ready):
    with project_lock(Path(vault), 'demo'):
        ready.set()
        os._exit(7)


def hold_lock_worker(vault, ready, release):
    with project_lock(Path(vault), 'DEMO'):
        ready.set()
        release.wait(15)


def probe_lock_worker(vault, acquired):
    with project_lock(Path(vault), 'demo'):
        acquired.set()


class SharedWorkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.vault = Path(self.temp.name)
        (self.vault / 'projects/demo').mkdir(parents=True)
        (self.vault / 'projects/demo/brief.md').write_text('# Demo', encoding='utf-8')
        self.store = WorkStore(self.vault)

    def init(self):
        return self.store.initialize('demo', 'Ship shared work', 'Known baseline', ['Implement'], ['brief.md'])

    def test_full_handoff_preserves_history_and_evidence(self):
        initial = self.init()
        self.assertIn('## 현재 상태', initial['content'])
        self.assertEqual(self.store.list_work()['projects'][0]['work_id'], initial['work_id'])
        owner = self.store.begin('demo', 'Claude', initial['content_hash'])
        checkpoint = self.store.checkpoint('demo', owner['session_id'], owner['content_hash'], 'Implemented', ['Review'], completed=['Core'], evidence=['unit tests'])
        released = self.store.handoff('demo', owner['session_id'], checkpoint['content_hash'], 'Reviewed', [], completed=['Review'], evidence=['integration tests'], status='done')
        self.assertEqual(released['work_id'], initial['work_id'])
        self.assertEqual(released['completed'], ['Core', 'Review'])
        self.assertEqual(released['evidence'], ['unit tests', 'integration tests'])
        self.assertIsNone(released['session_id'])
        self.assertIn('Known baseline', released['content'])
        self.assertIn('Implemented', released['content'])
        replacement = self.store.initialize('demo', 'New task', 'New baseline', [], expected_hash=released['content_hash'])
        self.assertNotEqual(replacement['work_id'], initial['work_id'])
        self.assertIn('integration tests', replacement['content'])

    def test_manual_edit_stale_hash_and_raw_backup(self):
        initial = self.init()
        path = self.vault / initial['path']
        raw = path.read_bytes().replace(b'Known baseline', b'Human baseline').replace(b'\n', b'\r\n')
        path.write_bytes(raw)
        with self.assertRaises(ValueError):
            self.store.begin('demo', 'Codex', initial['content_hash'])
        edited = self.store.context('demo')
        self.assertEqual(edited['current_status'], 'Human baseline')
        self.assertEqual(edited['content_hash'], hashlib.sha256(raw).hexdigest())
        self.store.begin('demo', 'Codex', edited['content_hash'])
        self.assertTrue(any(p.read_bytes() == raw for p in (self.vault / '.obsidian_agent/backups').glob('*.md')))

    def test_expiry_wrong_session_and_completion_preconditions(self):
        initial = self.init()
        owner = self.store.begin('demo', 'same-label', initial['content_hash'])
        for token in ['same-label', 'wrong']:
            with self.assertRaises(ValueError):
                self.store.handoff('demo', token, owner['content_hash'], 'bad', [])
        with self.assertRaises(ValueError):
            self.store.handoff('demo', owner['session_id'], owner['content_hash'], 'bad', [], status='done')
        future = datetime.now(timezone.utc) + timedelta(hours=2)
        with patch('obsidian_agent.shared_work._now', return_value=future):
            with self.assertRaises(ValueError):
                self.store.checkpoint('demo', owner['session_id'], owner['content_hash'], 'expired', [])
            claimed = self.store.begin('demo', 'same-label', owner['content_hash'])
            self.assertNotEqual(claimed['session_id'], owner['session_id'])
            with self.assertRaises(ValueError):
                self.store.checkpoint('demo', owner['session_id'], claimed['content_hash'], 'old owner', [])

    def test_metadata_wrong_types_rejected_as_value_error(self):
        initial = self.init()
        path = self.vault / initial['path']
        for key, value in [('status', []), ('schema', True), ('work_id', {}), ('owner_agent', [])]:
            content = initial['content']
            line = next(line for line in content.splitlines() if line.startswith(key + ':'))
            path.write_text(content.replace(line, key + ': ' + json.dumps(value), 1), encoding='utf-8')
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.store.context('demo')

    def test_multiline_lists_round_trip(self):
        items = ['First line\n  indented detail\n- nested literal', '두 번째 항목']
        state = self.store.initialize('demo', '목표', '첫째\n둘째', items)
        self.assertEqual(state['next_steps'], items)
        self.assertEqual(self.store.context('demo')['next_steps'], items)

    def test_history_heading_text_inside_source_is_not_a_delimiter(self):
        sources = ['Read ## 인수인계 기록\nimportant citation', 'second citation']
        state = self.store.initialize('demo', '목표', '상태', [], sources=sources)
        self.assertEqual(state['sources'], sources)
        self.assertEqual(self.store.context('demo')['sources'], sources)
        owner = self.store.begin('demo', 'Codex', state['content_hash'])
        self.assertEqual(owner['sources'], sources)
        self.assertIn('> - second citation', owner['content'])

    def test_input_bounds_and_heading_spoof_rejected(self):
        for next_steps in ['not list', ['## 다음 할 일'], [''], ['x'] * 201]:
            with self.subTest(value=str(next_steps)[:40]), self.assertRaises(ValueError):
                self.store.initialize('demo', 'goal', 'status', next_steps)
        with self.assertRaises(ValueError):
            self.store.initialize('demo', 'x' * 20001, 'status', [])

    def test_done_cannot_have_blockers_or_next_actions(self):
        initial = self.init()
        owner = self.store.begin('demo', 'Codex', initial['content_hash'])
        self.assertEqual(owner['status'], 'in_progress')
        for steps, blockers in [(['remaining'], []), ([], ['blocked'])]:
            with self.assertRaises(ValueError):
                self.store.handoff('demo', owner['session_id'], owner['content_hash'], 'done', steps, blockers=blockers, evidence=['proof'], status='done')
        self.assertEqual(self.store.context('demo')['content_hash'], owner['content_hash'])

    def test_manual_history_preserved_across_checkpoint(self):
        initial = self.init()
        owner = self.store.begin('demo', 'Codex', initial['content_hash'])
        path = self.vault / initial['path']
        path.write_text(owner['content'] + '\n### 사람 기록\n\n지우지 말아야 할 기록\n', encoding='utf-8')
        edited = self.store.context('demo')
        result = self.store.checkpoint('demo', owner['session_id'], edited['content_hash'], 'Updated', [])
        self.assertIn('지우지 말아야 할 기록', result['content'])

    def test_manual_edit_during_backup_preparation_is_not_overwritten(self):
        initial = self.init()
        path = self.vault / initial['path']
        human_raw = initial['content'].replace('Known baseline', 'Concurrent human change').encode('utf-8')
        real_fsync = os.fsync
        injected = False

        def edit_during_fsync(fd):
            nonlocal injected
            real_fsync(fd)
            if not injected:
                injected = True
                path.write_bytes(human_raw)

        with patch('obsidian_agent.shared_work.os.fsync', side_effect=edit_during_fsync):
            with self.assertRaisesRegex(ValueError, 'changed'):
                self.store.begin('demo', 'Codex', initial['content_hash'])
        self.assertTrue(injected)
        self.assertEqual(path.read_bytes(), human_raw)
        self.assertFalse(list(path.parent.glob('.shared-work-*.tmp')))

    def test_malformed_and_initialization_conflict_fail_closed(self):
        self.assertFalse(self.store.context('demo')['initialized'])
        with self.assertRaises(ValueError):
            self.store.initialize('missing', 'goal', 'status', [])
        for bad in ['../demo', '/demo', 'demo/../../bad', 'demo\\..\\bad']:
            with self.assertRaises(ValueError):
                self.store.context(bad)
        initial = self.init()
        with self.assertRaises(ValueError):
            self.store.initialize('demo', 'replace', 'bad', [], expected_hash=initial['content_hash'])
        path = self.vault / initial['path']
        malformed = path.read_text(encoding='utf-8').replace('## 다음 할 일', '## Lost heading')
        path.write_text(malformed, encoding='utf-8')
        with self.assertRaises(ValueError):
            self.store.context('demo')
        self.assertEqual(path.read_text(encoding='utf-8'), malformed)

    def test_independent_processes_only_one_claim_and_crash_releases_lock(self):
        initial = self.init()
        ctx = multiprocessing.get_context('spawn')
        gate, results = ctx.Event(), ctx.Queue()
        processes = [ctx.Process(target=claim_worker, args=(str(self.vault), initial['content_hash'], gate, results)) for _ in range(2)]
        for process in processes:
            process.start()
        gate.set()
        outcomes = [results.get(timeout=20) for _ in processes]
        for process in processes:
            process.join(20)
            self.assertEqual(process.exitcode, 0)
        self.assertEqual(sorted(outcome[0] for outcome in outcomes), ['error', 'ok'])
        ready = ctx.Event()
        crash = ctx.Process(target=crash_worker, args=(str(self.vault), ready))
        crash.start()
        self.assertTrue(ready.wait(15))
        crash.join(15)
        self.assertEqual(crash.exitcode, 7)
        self.assertTrue(self.store.context('demo')['initialized'])

    @unittest.skipUnless(os.name == 'nt', 'Windows case-insensitive filesystem')
    def test_case_aliases_share_same_os_lock(self):
        ctx = multiprocessing.get_context('spawn')
        ready, release, acquired = ctx.Event(), ctx.Event(), ctx.Event()
        holder = ctx.Process(target=hold_lock_worker, args=(str(self.vault), ready, release))
        probe = ctx.Process(target=probe_lock_worker, args=(str(self.vault), acquired))
        holder.start()
        self.assertTrue(ready.wait(15))
        probe.start()
        try:
            self.assertFalse(acquired.wait(1))
        finally:
            release.set()
            holder.join(15)
            probe.join(15)
        self.assertTrue(acquired.is_set())


if __name__ == '__main__':
    unittest.main()
