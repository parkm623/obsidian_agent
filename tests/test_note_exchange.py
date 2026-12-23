"""Two independent PCs share real snapshots via the in-memory, append-only Drive."""
import os
from pathlib import Path
from unittest.mock import patch

from obsidian_agent.portable_backup import rehearse
from obsidian_agent import project_note
from obsidian_agent.config import load_settings
from obsidian_agent.drive_sync import run_sync, sync_status
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import digest, encoded
from obsidian_agent.record_views import project_records
from tests.test_drive_sync import SyncCase


class NoteExchangeTests(SyncCase):
    def setUp(self):
        super().setUp()
        self.record(self.a, 'chat1', 'original text')
        project_records(self.a, self.pid)
        self.sync(self.a)
        self.sync(self.b)
        self.left = self.registry.area(self.pid)
        self.right = ProjectRegistry(self.b).area(self.pid)
        self.allow(self.a)
        self.allow(self.b)

    def allow(self, vault, enabled=True):
        registry = ProjectRegistry(vault)
        rows = registry.list()
        row = next(r for r in rows if r['project_id'] == self.pid)
        row['sync_notes'] = enabled
        row['revision'] = digest(encoded({k: v for k, v in row.items() if k != 'revision'}))
        registry._save(rows)

    def put(self, area, relative, data):
        path = area / relative
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
        return path

    def test_roundtrip_attachment_changes_and_device_consent(self):
        self.allow(self.b, False)
        file = self.put(self.left, '지식/사양.md', '버전 1\r\n![[clip.png]]'.encode())
        pic = self.put(self.left, '자료/clip.png', b'\x89PNG\x00raw')
        self.put(self.left, '.private/file.md', b'hidden')
        self.put(self.left, 'server.py', b'code')
        self.put(self.a, 'personal.md', b'outside')
        self.sync(self.a)
        self.sync(self.b)
        self.assertFalse((self.right / '지식/사양.md').exists())
        self.allow(self.b)
        self.sync(self.b)
        received = self.right / '지식/사양.md'
        self.assertTrue(received.is_file())
        self.assertEqual(received.read_bytes(), file.read_bytes())
        self.assertEqual((self.right / '자료/clip.png').read_bytes(), pic.read_bytes())
        self.assertFalse((self.right / '.private/file.md').exists())
        self.assertFalse((self.right / 'server.py').exists())
        self.assertFalse((self.b / 'personal.md').exists())
        received.write_bytes(b'pc b')
        self.sync(self.b)
        self.sync(self.a)
        self.assertEqual(file.read_bytes(), b'pc b')
        self.cloud.reads.clear()
        self.cloud.writes.clear()
        self.sync(self.a)
        self.sync(self.b)
        self.assertEqual(self.cloud.writes, [])
        self.assertEqual(self.cloud.reads, [])
        received.unlink()
        self.sync(self.b)
        self.sync(self.a)
        self.assertFalse(received.exists())
        self.assertEqual(file.read_bytes(), b'pc b')

    def test_memo_only_and_integrity_after_more_messages(self):
        before = self.raw(self.a)
        left = next((self.left / '대화').glob('*.md'))
        right = next((self.right / '대화').glob('*.md'))
        prefix = right.read_bytes()
        memo = '  개인 메모\r\n\r\n## 표\n'.encode()
        left.write_bytes(left.read_bytes() + memo)
        self.sync(self.a)
        self.sync(self.b)
        self.assertEqual(right.read_bytes(), prefix + memo)
        self.assertEqual(before, self.raw(self.b))
        self.assertEqual(before, self.raw(self.a))
        right.write_bytes(prefix + b'edited\n')
        self.record(self.b, 'new-chat', 'second')
        project_records(self.b, self.pid)
        self.sync(self.b)
        self.sync(self.a)
        self.assertTrue(left.read_bytes().endswith(b'edited\n'))
        self.assertTrue(before.items() <= self.raw(self.a).items())
        self.assertEqual(self.raw(self.b), self.raw(self.a))
        self.assertTrue(rehearse(self.a, self.pid, self.root / 'bk')['local_restore_verified'])

    def test_concurrent_edits_keep_originals_and_surface_conflict_until_resolved(self):
        a = self.put(self.left, 'shared.md', b'common')
        self.sync(self.a)
        self.sync(self.b)
        b = self.right / 'shared.md'
        a.write_bytes(b'left')
        b.write_bytes(b'right')
        self.sync(self.a)
        self.sync(self.b)
        self.sync(self.a)
        self.assertEqual((a.read_bytes(), b.read_bytes()), (b'left', b'right'))
        for pc, value in ((self.a, b'right'), (self.b, b'left')):
            copies = list((pc / '동기화 충돌').rglob('*.md'))
            self.assertEqual([p.read_bytes() for p in copies], [value])
            self.assertEqual(self.sync(pc)['note_sync']['status'], 'conflict')
            self.assertEqual(list((pc / '동기화 충돌').rglob('*.md')), copies)
        a.write_bytes(b'left + right')
        self.assertEqual(self.sync(self.a)['note_sync']['status'], 'synced')
        self.sync(self.b)
        self.assertEqual(b.read_bytes(), b'left + right')

    def test_corrupt_attachment_cannot_overwrite_local_or_break_chat(self):
        self.put(self.left, 'a.pdf', b'first')
        self.sync(self.a)
        self.sync(self.b)
        self.put(self.left, 'a.pdf', b'updated')
        self.record(self.a, 'two')
        self.cloud.writes.clear()
        self.sync(self.a)
        parts = [n for n in self.cloud.writes if n.startswith('obsidian-notes-v1-part-')]
        self.assertTrue(parts)
        saved = self.cloud.data[parts[0]]
        self.cloud.data[parts[0]] = b'bad'
        result = self.sync(self.b)
        self.assertEqual(result['downloaded_records'], 1)
        self.assertEqual(result['note_sync']['status'], 'pending')
        self.assertEqual((self.right / 'a.pdf').read_bytes(), b'first')
        self.cloud.data[parts[0]] = saved
        self.sync(self.b)
        self.assertEqual((self.right / 'a.pdf').read_bytes(), b'updated')

    def test_interrupted_note_publication_does_not_block_next_chat(self):
        self.put(self.left, 'mine.md', b'v1')
        self.record(self.a, 'next')
        upload = self.cloud.upload

        def interrupt(name, data):
            if name.startswith('obsidian-notes-v1-') and '-part-' not in name:
                raise OSError('offline')
            return upload(name, data)

        with patch.object(self.cloud, 'upload', side_effect=interrupt):
            result = self.sync(self.a)
        self.assertEqual(result['uploaded_records'], 1)
        self.assertIn('note_sync', result)
        self.assertEqual(result['note_sync']['status'], 'pending')
        self.assertEqual(self.sync(self.b)['downloaded_records'], 1)
        self.assertFalse((self.right / 'mine.md').exists())
        self.sync(self.a)
        self.sync(self.b)
        self.assertEqual((self.right / 'mine.md').read_bytes(), b'v1')
        self.assertEqual(len([n for n in self.cloud.writes if n.startswith('obsidian-notes-v1-part-')]), 1)

    def test_edited_conflict_copy_is_preserved_and_unrelated_notes_can_still_sync(self):
        self.put(self.left, 'shared.md', b'a')
        self.put(self.right, 'shared.md', b'b')
        self.sync(self.a)
        self.sync(self.b)
        conflict = next((self.b / '동기화 충돌').rglob('*.md'))
        conflict.write_bytes(b'my notes about the conflict')
        self.put(self.left, 'ok.md', b'not related')
        self.sync(self.a)
        report = self.sync(self.b)
        self.assertEqual(report['note_sync']['status'], 'conflict')
        self.assertEqual((self.right / 'ok.md').read_bytes(), b'not related')
        self.assertEqual(conflict.read_bytes(), b'my notes about the conflict')
        self.assertEqual(sorted(p.read_bytes() for p in (self.b / '동기화 충돌').rglob('*.md')),
                         [b'a', b'my notes about the conflict'])

    def test_unchanged_attachment_needs_no_reread_for_unrelated_question(self):
        src = self.put(self.left, 'pictures/cover.png', b'unchanged attachment')
        self.sync(self.a)
        previous = Path.open

        def read(path, *args, **kwargs):
            if path == src:
                self.fail('Repeated chat reloaded an unchanged attachment')
            return previous(path, *args, **kwargs)

        self.record(self.a, 'question')
        with patch.object(Path, 'open', read):
            self.assertEqual(self.sync(self.a)['note_sync']['status'], 'synced')
        self.sync(self.b)
        self.assertEqual((self.right / 'pictures/cover.png').read_bytes(), b'unchanged attachment')
        src.write_bytes(b'new attachment')
        self.sync(self.a)
        self.sync(self.b)
        self.assertEqual((self.right / 'pictures/cover.png').read_bytes(), b'new attachment')

    def test_local_restore_after_deletion_remains_an_explicit_edit(self):
        a = self.put(self.left, 'version.md', b'first')
        self.sync(self.a)
        self.sync(self.b)
        a.unlink()
        self.put(self.right, 'version.md', b'second')
        self.sync(self.b)
        self.assertEqual(self.sync(self.a)['note_sync']['status'], 'conflict')
        self.assertFalse(a.exists())
        a.write_bytes(b'first')
        self.sync(self.a)
        self.assertEqual(a.read_bytes(), b'first')
        self.assertEqual([p.read_bytes() for p in (self.a / '동기화 충돌').rglob('*.md')], [b'second'])

    def test_interrupted_ack_cannot_revert_a_subsequent_local_undo(self):
        a = self.put(self.left, 'version.md', b'first')
        self.sync(self.a)
        a.write_bytes(b'second')
        upload = self.cloud.upload

        def lose_ack(name, data):
            meta = upload(name, data)
            if name.startswith('obsidian-notes-v1-') and '-part-' not in name:
                raise OSError('upload acknowledgement lost')
            return meta

        with patch.object(self.cloud, 'upload', side_effect=lose_ack):
            self.assertEqual(self.sync(self.a)['note_sync']['status'], 'pending')
        a.write_bytes(b'first')
        self.sync(self.a)
        self.assertEqual(a.read_bytes(), b'first')

    def test_case_only_rename_reports_path_issue_without_replacing_either_spelling(self):
        a = self.put(self.left, 'Alpha.md', b'original')
        self.sync(self.a)
        self.sync(self.b)
        a.rename(self.left / 'temporary.md')
        (self.left / 'temporary.md').rename(self.left / 'alpha.md')
        self.put(self.left, 'alpha.md', b'changed')
        result = self.sync(self.a)
        self.assertEqual(result['note_sync']['projects'][self.pid]['reason'], 'path_conflict')
        self.assertEqual((self.left / 'alpha.md').read_bytes(), b'changed')
        self.assertEqual((self.right / 'Alpha.md').read_bytes(), b'original')

    def test_two_pcs_edit_a_memo_and_keep_the_view_title_in_the_conflict_filename(self):
        a = next((self.left / '대화').glob('*.md'))
        b = next((self.right / '대화').glob('*.md'))
        before = self.raw(self.a)
        for path, memo in ((a, b'from A'), (b, b'from B')):
            path.write_bytes(path.read_bytes() + memo)
        self.sync(self.a)
        self.sync(self.b)
        self.sync(self.a)
        copy = next((self.a / '동기화 충돌').rglob('*.md'))
        self.assertIn(a.stem[:24], copy.name)
        self.assertEqual(copy.read_bytes(), b'from B')
        self.assertTrue(a.read_bytes().endswith(b'from A'))
        self.assertTrue(b.read_bytes().endswith(b'from B'))
        self.assertEqual(self.raw(self.a), before)
        self.assertEqual(self.raw(self.b), before)


class PanelDeliveryTests(SyncCase):
    def test_submitted_checkboxes_and_ordinary_events_control_delivery_on_both_machines(self):
        config = self.root / 'private.toml'
        config.write_text('[drive_sync]\nenabled = true\nfolder_id = "private-sync"\n', encoding='utf8')

        def visit(vault, trigger, toggle=False):
            with patch.dict(os.environ, OBSIDIAN_AGENT_CONFIG=str(config), OBSIDIAN_VAULT_PATH=str(vault)), \
                    patch('obsidian_agent.sync_drive.connect', return_value=self.cloud):
                if toggle:
                    project_note.refresh_project_note(vault)
                    panel = vault / project_note.NOTE
                    text = panel.read_text(encoding='utf8')
                    old = 'x' if ProjectRegistry(vault).get(self.pid).get('sync_notes') else ' '
                    new = ' ' if old == 'x' else 'x'
                    text = text.replace(f'- [{old}] 일반 노트', f'- [{new}] 일반 노트')
                    text = text.replace('- [ ] 변경 사항 적용', '- [x] 변경 사항 적용')
                    panel.write_text(text, encoding='utf8')
                result = run_sync(load_settings(Path.cwd()), trigger)
                self.assertEqual(result['status'], 'synced')
                self.assertEqual(sync_status(vault), result)
                return result

        self.record(self.a, 'sign-in')
        a = self.registry.area(self.pid) / '활동.md'
        a.write_bytes(b'my note')
        sent = visit(self.a, 'chat', True)
        self.assertEqual(sent['note_sync']['projects'][self.pid]['uploaded'], 1)
        self.assertNotIn('note_sync', visit(self.b, 'startup'))
        b = ProjectRegistry(self.b).area(self.pid) / a.name
        self.assertFalse(b.exists())
        received = visit(self.b, 'chat', True)
        self.assertEqual(received['note_sync']['projects'][self.pid]['downloaded'], 1)
        self.assertEqual(b.read_bytes(), b'my note')
        b.write_bytes(b'updated')
        visit(self.b, 'desktop')
        visit(self.a, 'save')
        self.assertEqual(a.read_bytes(), b'updated')
        b.write_bytes(b'private')
        self.assertNotIn('note_sync', visit(self.b, 'chat', True))
        self.record(self.b, 'still-collecting')
        visit(self.b, 'save')
        self.assertEqual(visit(self.a, 'chat')['downloaded_records'], 1)
        self.assertEqual(a.read_bytes(), b'updated')
