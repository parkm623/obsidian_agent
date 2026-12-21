import stat
from pathlib import Path
from unittest.mock import patch
import warnings
import zipfile

from obsidian_agent.record_io import digest, encoded, now
from obsidian_agent.restore_archive import extract_project
from tests.record_helpers import RecordCase


PROJECT = 'vault/projects/demo/'
REGISTRY = 'vault/.obsidian_agent/projects.json'
REFERENCE = 'setup-reference/docs/mcp-chat.md'


class RestoreArchiveTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.stage = self.root / 'stage'
        self.neighbor = self.stage / 'projects/other/note.md'
        self.neighbor.parent.mkdir(parents=True)
        self.neighbor.write_bytes(b'keep')
        self.archive = self.root / 'project.zip'
        self.created = now()
        self.files = {
            REGISTRY: encoded(dict(schema=1, projects=[self.reg])),
            PROJECT + '대화.md': '원문\r\n'.encode(),
            PROJECT + '.obsidian_agent/records/raw/1.json': b'{"source":"original"}\n',
            PROJECT + '.obsidian_agent/records/client-setup.json': b'{}',
            PROJECT + '.obsidian_agent/records/live-verification.json': b'{}',
            PROJECT + '.obsidian_agent/records/desktop-chat-binding.json': b'{}',
            PROJECT + '.obsidian_agent/records/desktop-chat-collector.json': b'{}',
            PROJECT + '.obsidian_agent/records/pending-title-move.json': b'{}',
            'vault/.obsidian/app.json': b'{}',
            REFERENCE: b'local-only',
        }

    def pack(self, extra=None, **changes):
        files = {k: dict(size=len(v), sha256=digest(v)) for k, v in self.files.items()}
        manifest = dict(schema=1, project_id=self.reg['project_id'], project_name='demo',
                        created_at=self.created, files=files)
        manifest.update(changes)
        with zipfile.ZipFile(self.archive, 'w', zipfile.ZIP_DEFLATED) as z:
            for name, data in self.files.items():
                z.writestr(name, data)
            if extra:
                z.writestr(extra, b'')
            z.writestr('manifest.json', encoded(manifest))

    def reject(self):
        with self.assertRaises(ValueError):
            extract_project(self.archive, self.stage)
        self.assertEqual([p for p in self.stage.rglob('*') if p.is_file()], [self.neighbor])
        self.assertEqual(self.neighbor.read_bytes(), b'keep')

    def test_restore_preserves_bytes_without_local_setup(self):
        self.pack()
        original = self.archive.read_bytes()
        result = extract_project(self.archive, self.stage)
        self.assertEqual(result, dict(registration=self.reg, daily=None, drive=None, created_at=self.created))
        restored = {'vault/' + p.relative_to(self.stage).as_posix(): p.read_bytes()
                    for p in self.stage.rglob('*') if p.is_file() and p != self.neighbor}
        self.assertEqual(restored, {k: v for k, v in self.files.items() if '/raw/' in k or k.endswith('대화.md')})
        self.assertEqual(original, self.archive.read_bytes())
        with self.assertRaises(ValueError):
            extract_project(self.archive, self.stage)

    def test_root_settings_are_returned_only(self):
        self.files['vault/.obsidian_agent/daily-chat.json'] = encoded({'daily': True})
        self.files['vault/.obsidian_agent/drive-backup.json'] = encoded({'drive': True})
        self.pack()
        result = extract_project(self.archive, self.stage)
        self.assertEqual(result['daily'], {'daily': True})
        self.assertEqual(result['drive'], {'drive': True})
        self.assertFalse((self.stage / '.obsidian_agent').exists())

    def test_temporary_windows_sharing_violation_is_retried_only_for_missing_directory(self):
        self.pack()
        rename = Path.rename
        attempts = []

        def immediate_lock(path, destination):
            attempts.append(destination)
            if len(attempts) == 1:
                raise PermissionError('temporary sharing violation')
            return rename(path, destination)

        with patch.object(Path, 'rename', immediate_lock):
            extract_project(self.archive, self.stage)
        self.assertEqual(len(attempts), 2)

    def test_check_manifest_and_registration(self):
        for changes in (dict(project_id='other'), dict(project_name='other'), dict(schema=2),
                        dict(files={}), dict(created_at=None)):
            with self.subTest(changes=changes):
                self.pack(**changes)
                self.reject()
        for rows in ([], [self.reg, self.reg], [dict(self.reg, project_name='other')]):
            self.files[REGISTRY] = encoded(dict(schema=1, projects=rows))
            self.pack()
            self.reject()

    def test_validate_even_discarded_files(self):
        for changes in (dict(size=1), dict(sha256='0' * 64)):
            files = {k: dict(size=len(v), sha256=digest(v)) for k, v in self.files.items()}
            files[REFERENCE].update(changes)
            self.pack(files=files)
            self.reject()
        for data in (b'{"a":1,"a":2}', b'{"a": NaN}', b'{"a": 1e999}'):
            with self.subTest(data=data):
                self.files['vault/.obsidian_agent/daily-chat.json'] = data
                self.pack()
                self.reject()

    def test_invalid_zip_and_excessive_depth(self):
        self.archive.write_bytes(b'broken')
        self.reject()
        self.files[PROJECT + 'a/' * 150 + 'deep'] = b'x'
        self.pack()
        self.reject()

    def test_invalid_paths_and_collisions(self):
        for name in ['vault/projects/other/write.md', 'vault/.obsidian/plugins/bad.js', '/a', 'C:/a',
                     *(PROJECT + item for item in ('../other/test', r'..\test', 'b//b', 'b/./x', 'nul.md',
                                                   'text:stream', 'dir./x', '대화.MD', '대화.md/file'))]:
            with self.subTest(name=name):
                self.files[name] = b'x'
                self.pack()
                self.reject()
                del self.files[name]

    def test_duplicate_unlisted_and_link_entries(self):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            self.pack(extra=REFERENCE)
        self.reject()
        self.pack(extra=PROJECT + 'unknown')
        self.reject()
        link = zipfile.ZipInfo(PROJECT + 'link')
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        files = {k: dict(size=len(v), sha256=digest(v)) for k, v in self.files.items()}
        files[link.filename] = dict(size=0, sha256=digest(b''))
        self.pack(extra=link, files=files)
        self.reject()

    def test_excessive_compression(self):
        self.files[PROJECT + 'huge'] = b'\0' * (2 << 20)
        self.pack()
        self.reject()
