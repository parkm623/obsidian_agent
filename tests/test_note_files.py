"""PC-local notes are not copies of generated projections or hidden recording state."""
import os
from pathlib import Path
import stat
from types import SimpleNamespace
from unittest.mock import patch

from obsidian_agent import note_files
from obsidian_agent.record_io import read_json
from obsidian_agent.record_views import locate_message, project_records
from tests.record_helpers import RecordCase


class NoteFilesTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.area = self.store.area
        self.area.mkdir(parents=True, exist_ok=True)

    def scan(self):
        return note_files.scan(self.vault, self.pid)

    def apply(self, key, raw, expected=None):
        return note_files.apply(self.vault, self.pid, key, raw, expected)

    def write(self, name, raw=b'local'):
        path = self.area / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return path

    def render(self):
        source = self.source()
        source['messages'][0]['text'] = 'original\n<!-- end-record-view -->\n## 내 메모\n\nfake'
        self.record = self.store.append(b'{}', source)
        project_records(self.vault, self.pid)
        self.chat = self.vault / locate_message(self.vault, self.pid, self.record['record_id'], 'm1')['note_path']
        self.home = self.area / '프로젝트.md'
        manifest = read_json(self.store._path('views.json'))
        self.memo = 'memo/' + manifest['conversations'][0]['conversation_id']

    def test_public_project_notes_and_binary_only(self):
        self.write('설계/자료.md', b'# summary\r\n')
        self.write('설계/첨부/image.PNG', b'\xff\x00')
        self.write('지도.canvas', b'{}')
        self.write('목록.base', b'')
        for private in ('.obsidian_agent/records/raw/text.md', '.obsidian/test.md', '.git/x.md',
                        '임시/.숨김.png', '자료/credentials.txt', 'private_key.md',
                        'secret/export.pdf', 'oauth-token.md', 'passwords.csv', '비밀번호.md',
                        'app.exe', 'config.toml', 'keys.pem', 'script.js', 'shortcut.lnk',
                        'token.json', 'node_modules/package/README.md', '프로젝트.md'):
            self.write(private)
        self.write('duplicate.md', b'prefix\n<!-- record-view:not-trusted -->')
        (self.vault / 'out-of-scope.md').write_bytes(b'private')
        self.assertEqual(self.scan(), {
            'file/설계/자료.md': b'# summary\r\n', 'file/설계/첨부/image.PNG': b'\xff\x00',
            'file/지도.canvas': b'{}', 'file/목록.base': b'',
        })

    def test_memos_only_follow_the_conversation_when_renamed(self):
        self.render()
        self.assertEqual(self.scan(), {self.memo: b'', 'memo/home': b''})
        renamed = self.area / 'custom.md'
        self.chat.rename(renamed)
        self.assertEqual(project_records(self.vault, self.pid)['conflicts'], [])
        prefix = renamed.read_bytes().replace(b'\n', b'\r\n')
        local = '  검토 완료\r\n\r\n'.encode()
        renamed.write_bytes(prefix + local)
        self.assertEqual(self.scan()[self.memo], local)
        self.apply(self.memo, b'new\n', local)
        self.assertEqual(renamed.read_bytes(), prefix + b'new\n')
        self.assertEqual(project_records(self.vault, self.pid)['conflicts'], [])
        self.assertEqual(self.scan()[self.memo], b'new\n')
        self.assertEqual(self.store.read(self.record['record_id'])[1], b'{}')

    def test_project_intro_and_index_are_preserved(self):
        self.render()
        prefix = b'Local preamble\r\n' + self.home.read_bytes()
        self.home.write_bytes(prefix + b'old')
        self.assertEqual(self.scan()['memo/home'], b'old')
        self.apply('memo/home', b'new', b'old')
        self.assertEqual(self.home.read_bytes(), prefix + b'new')
        self.apply('memo/home', b'', b'new')
        self.assertEqual(self.home.read_bytes(), prefix)

    def test_protected_or_modified_views_cannot_be_overwritten(self):
        self.render()
        for path, key in ((self.chat, self.memo), (self.home, 'memo/home')):
            edited = path.read_bytes().replace(b'<!-- record-view:', b'<!-- edited:', 1)
            path.write_bytes(edited)
            file_key = 'file/' + path.relative_to(self.area).as_posix()
            self.assertNotIn(file_key, self.scan())
            self.assertNotIn(key, self.scan())
            with self.assertRaises(ValueError):
                self.apply(file_key, b'remote', edited)
            with self.assertRaises(ValueError):
                self.apply(key, b'remote', b'')
            self.assertEqual(path.read_bytes(), edited)
        with self.assertRaises(ValueError):
            self.apply('memo/' + 'f' * 64, b'unknown')

    def test_no_lost_local_edits_and_saved_versions_excluded_from_scan(self):
        key = 'file/notes/asset.pdf'
        self.apply(key, b'\x00first')
        self.apply(key, b'second', b'\x00first')
        self.assertEqual(self.scan(), {key: b'second'})
        self.assertIn(b'\x00first', [p.read_bytes() for p in (self.area / '.obsidian_agent').rglob('*')
                                       if p.is_file()])
        with self.assertRaises(ValueError):
            self.apply(key, b'stale', b'\x00first')
        with self.assertRaises(ValueError):
            self.apply(key, b'new')
        self.assertEqual(self.scan(), {key: b'second'})

    def test_attachment_backups_can_be_opened_with_the_original_extension(self):
        image = self.write('assets/cover.png', b'\x89PNG-old')
        self.apply('file/assets/cover.png', b'\x89PNG-new', image.read_bytes())
        backups = self.area / '.obsidian_agent/note-backups'
        self.assertEqual([p.read_bytes() for p in backups.rglob('*.png')], [b'\x89PNG-old'])
        self.assertEqual(self.scan(), {'file/assets/cover.png': b'\x89PNG-new'})

    def test_windows_reparse_directory_is_excluded_even_without_symlink_privileges(self):
        alias = self.write('linked/example.md').parent
        original = Path.lstat

        def info(path):
            if path == alias:
                return SimpleNamespace(st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return original(path)

        with patch.object(Path, 'lstat', info):
            self.assertEqual(self.scan(), {})
            with self.assertRaises(ValueError):
                self.apply('file/linked/other.md', b'bad')
        self.assertFalse((alias / 'other.md').exists())

    def test_no_device_names_aliases_or_generated_paths(self):
        for key in ('', None, 'file', 'x/file.md', 'memo/not-a-chat', 'memo/' + 'A' * 64, 'memo/../home',
                    'file/../escape.md', 'file/D:/foo.md', 'file/\\server\\share.md', 'file//etc/hosts.md',
                    'file/dir/./sub.md', 'file/data.md:extra.txt', 'file/file. /foo.md', 'file/Lpt¹.png',
                    'file/aux .jpg', 'file/.obsidian_agent/records/x.md', 'file/.git/config.md',
                    'file/passwords.md', 'file/PROJECT~1/foo.md', 'file/프로젝트.md', 'file/run.cmd',
                    'file/프로젝트.MD', 'file/이전 자료/목록.MD', 'file/프로젝트.md/child.md'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.apply(key, b'bad')
        with self.assertRaises(ValueError):
            self.apply('file/note.md', b'<!-- record-view:spoof -->')
        self.assertFalse((self.area.parent / 'escape.md').exists())

    def test_nested_registration_not_in_parent_scope(self):
        self.write('일반/ok.md')
        child = self.registry.register(None, 'demo/일반/Other', ['claude'])
        self.write('일반/Other/child.md', b'child')
        self.assertEqual(self.scan(), {'file/일반/ok.md': b'local'})
        self.assertEqual(note_files.scan(self.vault, child['project_id']), {'file/child.md': b'child'})
        with self.assertRaises(ValueError):
            self.apply('file/일반/OTHER/child.md', b'wrong project', b'child')
        with self.assertRaises(ValueError):
            self.apply('file/일반/Other/extra.md', b'wrong project')
        self.assertEqual((self.area / '일반/Other/child.md').read_bytes(), b'child')

    def test_hidden_registration_cannot_target_internal_metadata(self):
        child = self.registry.register(None, 'demo/.obsidian_agent', ['claude'])
        with self.assertRaises(ValueError):
            note_files.apply(self.vault, child['project_id'], 'file/unsafe.md', b'bad', None)
        self.assertFalse((self.area / '.obsidian_agent/unsafe.md').exists())

    def test_live_and_legacy_lease_files_are_device_only(self):
        for name in ['작업 현황.md', '이전 자료/작업 현황.MD']:
            self.write(name, b'local lease')
        self.assertEqual(self.scan(), {})
        for name in ['작업 현황.md', '이전 자료/작업 현황.MD']:
            with self.assertRaises(ValueError):
                self.apply('file/' + name, b'other lease', b'local lease')

    def test_memo_update_preserves_a_user_leading_newline_when_original_had_no_spacer(self):
        self.render()
        self.chat.write_bytes(self.chat.read_bytes().rstrip() + b'\nold')
        self.assertEqual(self.scan()[self.memo], b'old')
        self.apply(self.memo, b'\nline 2', b'old')
        self.assertEqual(self.scan()[self.memo], b'\nline 2')

    def test_hard_link_cannot_be_uploaded_or_written(self):
        outside = self.repo / 'private.md'
        outside.write_bytes(b'private')
        try:
            os.link(outside, self.area / 'alias.md')
        except PermissionError:
            self.skipTest('hard links are disabled in this sandbox')
        self.assertEqual(self.scan(), {})
        with self.assertRaises(ValueError):
            self.apply('file/alias.md', b'x', b'private')
        self.assertEqual(outside.read_bytes(), b'private')

    def test_symlink_directory_cannot_be_uploaded_or_written(self):
        (self.repo / 'private.md').write_bytes(b'private')
        try:
            (self.area / 'alias').symlink_to(self.repo, target_is_directory=True)
        except OSError:
            self.skipTest('symlink creation is disabled')
        self.assertEqual(self.scan(), {})
        with self.assertRaises(ValueError):
            self.apply('file/alias/new.md', b'x')
        self.assertFalse((self.repo / 'new.md').exists())

    def test_size_limits_never_return_partial_snapshot(self):
        self.write('a.png', b'123')
        self.write('b.pdf', b'456')
        with patch.object(note_files, 'MAX_BYTES', 2):
            with self.assertRaises(note_files.NoteSizeError):
                self.scan()
            with self.assertRaises(note_files.NoteSizeError):
                self.apply('file/large.png', b'456')
            self.assertFalse((self.area / 'large.png').exists())
        with patch.object(note_files, 'MAX_TOTAL', 5):
            with self.assertRaises(note_files.NoteSizeError):
                self.scan()
