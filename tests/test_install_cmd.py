"""The downloaded CMD must work by itself. Never contact Google or install Python."""
import base64
import hashlib
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import build_install_cmd as setup
from scripts import build_windows_setup as windows


class InstallCommandTests(unittest.TestCase):
    settings = ("HOST = 'fixture.test.workers.dev'\n"
                f"CLIENT_SHA256 = '{hashlib.sha256(b'test-only').hexdigest()}'\n")

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / '새 PC & 테스트'
        self.root.mkdir()
        for name in windows._RESOURCES + windows._ENTRY_POINTS:
            target = self.root / name
            target.parent.mkdir(exist_ok=True)
            target.write_text('# sample\n', encoding='utf-8')
        self.entry = self.root / 'obsidian_agent/personal_pc.py'
        self.entry.write_text(self.settings + 'from obsidian_agent import personal_login\n', encoding='utf-8')
        (self.entry.parent / 'personal_login.py').write_text('# login\n', encoding='utf-8')
        self.download = self.root / 'download'
        self.download.mkdir()
        self.profile = self.root / 'user'
        self.profile.mkdir()
        self.out = self.download / 'Install-Obsidian-Agent.cmd'

    def test_deterministic_source_only_payload_and_no_existing_file_replacement(self):
        for name in ('oauth-personal-client.json', 'sync-token.json', 'obsidian_agent.toml',
                     'obsidian_agent/unrelated.py', 'setup.exe', 'private.md'):
            (self.root / name).write_bytes(b'must-not-ship')
        setup.build(self.out, root=self.root)
        with self.assertRaises(FileExistsError):
            setup.build(self.out, root=self.root)
        other = self.root / 'other.cmd'
        setup.build(other, root=self.root)
        self.assertEqual(other.read_bytes(), self.out.read_bytes())
        head, tail = self.out.read_bytes().split(b'::OA19-ZIP\r\n')
        raw = base64.b64decode(tail)
        self.assertIn(hashlib.sha256(raw).hexdigest().encode(), head)
        self.assertIn(b'obsidian_agent.personal_pc', head)
        self.assertLess(len(head), 7600)
        with zipfile.ZipFile(BytesIO(raw)) as z:
            self.assertIn('obsidian_agent/personal_pc.py', z.namelist())
            self.assertIn('obsidian_agent/personal_login.py', z.namelist())
            self.assertIn('server.py', z.namelist())
            self.assertIsNone(z.testzip())
            for name in z.namelist():
                self.assertNotIn(b'must-not-ship', z.read(name))
                self.assertNotIn(Path(name).suffix, ('.exe', '.json', '.dpapi'))

    def test_missing_private_entrypoint_does_not_create_a_partial_build(self):
        self.entry.unlink()
        with self.assertRaises((OSError, ValueError)):
            setup.build(self.out, root=self.root)
        self.assertFalse(self.out.exists())

    def test_release_requires_a_fixed_relay_and_client_fingerprint(self):
        for text in ("HOST = ''\nCLIENT_SHA256 = ''\n", self.settings.replace('workers.dev', 'example.org'),
                     self.settings.replace('CLIENT_SHA256', 'OLD_HASH'),
                     self.settings + "HOST = 'second.test.workers.dev'\n"):
            self.entry.write_text(text, encoding='utf-8')
            with self.assertRaises(ValueError):
                setup.build(self.out, root=self.root)
            self.assertFalse(self.out.exists())

    def test_build_blocks_login_values_even_inside_an_included_resource(self):
        for value in ('GOCSPX-' + 'x' * 24, 'ya29.' + 'x' * 32, '1//' + 'x' * 64):
            (self.root / 'README.md').write_text(value)
            with self.assertRaisesRegex(ValueError, 'README.md') as error:
                setup.build(self.out, root=self.root)
            self.assertNotIn(value, str(error.exception))
            self.assertFalse(self.out.exists())

    def launch(self, *args):
        return subprocess.run([os.environ['COMSPEC'], '/d', '/c', self.out.name, *args],
                              cwd=self.download, capture_output=True, timeout=25, stdin=subprocess.DEVNULL,
                              env=dict(os.environ, LOCALAPPDATA=str(self.profile), USERPROFILE=str(self.profile)))

    @unittest.skipUnless(os.name == 'nt', 'Windows CMD only')
    def test_verify_runs_offline_in_an_empty_folder_and_detects_tampering(self):
        setup.build(self.out, root=self.root)
        proc = self.launch('--verify')
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn(b'OK', proc.stdout)
        self.assertEqual(list(self.download.iterdir()), [self.out])
        data = self.out.read_bytes()
        self.out.write_bytes(data.replace(b'\r\n', b'\n'))
        proc = self.launch('--verify')
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.out.write_bytes(data.replace(b'::OA19-ZIP\r\nUEsD', b'::OA19-ZIP\r\nVEsD'))
        self.assertNotEqual(data, self.out.read_bytes())
        proc = self.launch('--verify')
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(b'SHA256', proc.stdout + proc.stderr)
        self.assertEqual(list(self.download.iterdir()), [self.out])
        self.assertFalse((self.profile / 'ObsidianAgent').exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows CMD only')
    def test_extract_and_launch_using_a_private_venv_without_network(self):
        self.entry.write_text(self.settings + 'import sys\nassert sys.prefix != sys.base_prefix\nprint("App ready")\n')
        launcher = setup._PS.replace('$python=FindPython;', "$python='" + sys.executable.replace("'", "''") + "';")
        launcher = launcher.replace("-m pip --isolated --disable-pip-version-check install --no-input "
                                    "--quiet '.[drive,desktop]'", "-c 'import tkinter'")
        self.assertNotIn('pip ', launcher)
        with patch.object(setup, '_PS', launcher):
            setup.build(self.out, root=self.root)
        proc = self.launch()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn(b'App ready', proc.stdout)
        self.assertEqual(list(self.download.iterdir()), [self.out])
