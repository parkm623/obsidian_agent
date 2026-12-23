"""Run the personal Windows entry point without connecting to Google or editing a PC profile."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import build_windows_setup as setup


@unittest.skipUnless(os.name == 'nt', 'Windows setup only')
class PersonalCommand(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'new PC & 한글'
        self.folder.mkdir()
        self.entry = self.folder / 'Install-Personal.cmd'
        shutil.copyfile(setup.ROOT / self.entry.name, self.entry)
        self.exe = self.folder / 'ObsidianAgent-Setup-17.exe'

    def run_check(self):
        return subprocess.run([os.environ['COMSPEC'], '/d', '/c', self.entry.name, '--verify'],
                              cwd=self.folder, capture_output=True, timeout=20,
                              env=dict(os.environ, LOCALAPPDATA=str(self.folder), USERPROFILE=str(self.folder)))

    def test_corrupt_executable_is_not_started(self):
        self.exe.write_bytes(b'not a private installer')
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'SHA256', result.stdout + result.stderr)

    def test_check_matching_file_without_launch(self):
        data = b'no program'
        self.exe.write_bytes(data)
        src = self.entry.read_text('ascii')
        replaced, n = re.subn('[a-f0-9]{64}', hashlib.sha256(data).hexdigest(), src)
        self.assertEqual(n, 1)
        self.entry.write_text(replaced, encoding='ascii')
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(b'OK', result.stdout)

    def test_clean_download_never_opens_browser_during_check(self):
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'personal',result.stdout.lower() + result.stderr.lower())

    def test_source_mode_removes_local_build_and_never_starts_on_check(self):
        from scripts import install_personal as personal
        client = self.folder / 'private.json'
        client.write_text('{}')
        def build(_path, dest):
            dest.write_bytes(b'test')
        with patch.object(setup, 'build', side_effect=build) as builder, patch.object(subprocess, 'run') as run:
            run.return_value.returncode = 0
            self.assertEqual(personal.install(client, verify=True), 0)
            output = builder.call_args.args[1]
            self.assertFalse(output.exists())
            self.assertEqual(run.call_count,1)
            self.assertEqual(run.call_args.args[0][-1], '--verify')
            self.assertEqual(personal.install(client, verify=False), 0)
            self.assertEqual(run.call_count,3)
            self.assertEqual(len(run.call_args.args[0]),1)
