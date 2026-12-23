"""Build using synthetic files only. Never bootstrap Python, sign in or access the network."""
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import build_windows_setup as setup


class WindowsSetupTests(unittest.TestCase):
    public = '123456789-desktop.apps.googleusercontent.com'

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name) / '한글 folder'
        self.root.mkdir()
        self.app = self.root / 'obsidian_agent'
        self.app.mkdir()
        self.client = self.root / 'desktop client.json'
        self.data = {'installed': {
            'client_id': 'fake-id.apps.googleusercontent.com',
            'client_secret': 'fake-desktop-secret',
            'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
            'token_uri': 'https://oauth2.googleapis.com/token',
            'project_id': 'unneeded-metadata',
            'redirect_uris': ['http://localhost'],
        }}
        self.client.write_text(json.dumps(self.data), encoding='utf8')
        for name in ('server.py', 'pilot_hook.py', 'pyproject.toml', 'README.md',
                     'docs/mcp-chat.md', 'docs/claude-project-instructions.md',
                     'obsidian_agent/__init__.py', 'obsidian_agent/claude_title_reader.ps1',
                     'obsidian_agent/sync_drive.py', 'obsidian_agent/drive_restore.py',
                     'obsidian_agent/group_drive.py', 'obsidian_agent/desktop_ui.py',
                     'obsidian_agent/client_setup.py', 'obsidian_agent/record_layout.py',
                     'obsidian_agent/workflows.py',
                     'obsidian_agent/drive_sync.py', 'obsidian_agent/new_pc.py'):
            file = self.root / name
            file.parent.mkdir(exist_ok=True)
            file.write_text('# synthetic', encoding='utf8')
        (self.root / 'server.py').write_text('from obsidian_agent import project_note\n')
        (self.app / 'project_note.py').write_text('from obsidian_agent.record_io import checked\n')
        (self.app / 'record_io.py').write_text('def checked(): pass\n')
        self.output = self.root / '설치 파일.exe'

    def test_includes_runtime_dependencies_only_and_sanitizes_oauth_metadata(self):
        for name in ('secret.py', 'obsidian_agent.toml', 'obsidian_agent/local_debug.py',
                     'obsidian_agent/tokens.json', 'obsidian_agent/unsafe.ps1', 'docs/private.md'):
            (self.root / name).write_text('private-data', encoding='utf8')
        raw = setup.payload(self.root, self.client)
        self.assertEqual(raw, setup.payload(self.root, self.client))
        with zipfile.ZipFile(BytesIO(raw)) as z:
            self.assertTrue({'app/pilot_hook.py', 'app/server.py', 'app/obsidian_agent/new_pc.py',
                             'app/obsidian_agent/project_note.py', 'app/obsidian_agent/record_io.py',
                             'app/obsidian_agent/group_drive.py', 'app/obsidian_agent/desktop_ui.py',
                             'app/obsidian_agent/client_setup.py', 'app/obsidian_agent/record_layout.py',
                             'app/obsidian_agent/workflows.py',
                             'app/obsidian_agent/claude_title_reader.ps1'} <= set(z.namelist()))
            for name in z.namelist():
                self.assertNotIn(b'private-data', z.read(name))
                self.assertNotIn(b'unneeded-metadata', z.read(name))
            oauth = json.loads(z.read('desktop-client.json'))
            self.assertEqual(oauth['installed']['client_id'], self.data['installed']['client_id'])

    def test_rejects_tokens_non_google_clients_and_duplicate_keys(self):
        installed = self.data['installed']
        for data in ({'refresh_token': 'private'},
                     {**self.data, 'access_token': 'private'},
                     {'installed': dict(installed, refresh_token='private')},
                     {'installed': dict(installed, redirect_uris=[{'refresh_token': 'private'}])},
                     {'installed': dict(installed, token_uri='https://example.org')},
                     {'installed': dict(installed, client_id='private')},
                     {'installed': dict(installed, client_secret=None)}):
            self.client.write_text(json.dumps(data))
            with self.subTest(data=data), self.assertRaises(ValueError):
                setup.payload(self.root, self.client)
        self.client.write_text('{"installed":{"token":"private"},' + json.dumps(self.data)[1:])
        with self.assertRaises(ValueError):
            setup.payload(self.root, self.client)

    def test_public_payload_never_reads_desktop_credentials(self):
        (self.root / 'sync-token.json').write_bytes(b'secret-token')
        with patch.object(setup, '_desktop_client', side_effect=AssertionError('private file access')):
            raw = setup.payload(self.root, public_client_id=self.public)
        with zipfile.ZipFile(BytesIO(raw)) as z:
            self.assertEqual([n for n in z.namelist() if not n.startswith('app/')], ['public-client-id.txt'])
            self.assertEqual(z.read('public-client-id.txt'), self.public.encode('ascii'))
            for name in z.namelist():
                self.assertNotIn(b'fake-desktop-secret', z.read(name))
                self.assertNotIn(b'secret-token', z.read(name))
        with zipfile.ZipFile(BytesIO(setup.payload(self.root, self.client))) as personal:
            self.assertNotIn('public-client-id.txt', personal.namelist())

    def test_public_payload_rejects_ambiguous_or_invalid_identity(self):
        with self.assertRaises(ValueError):
            setup.payload(self.root, self.client, public_client_id=self.public)
        for value in (None, '', True, self.client, str(self.client), 'fake', '-' + self.public,
                      self.public + '\n', self.public + '.invalid', self.public + ' --client test',
                      '../' + self.public, 'ü' + self.public, '" & ' + self.public, 'x' * 260 + self.public):
            with self.subTest(value=value), self.assertRaises(ValueError):
                setup.payload(self.root, public_client_id=value)

    @unittest.skipUnless(os.name == 'nt', 'Requires the Windows .NET Framework compiler')
    def test_only_public_installer_passes_release_check(self):
        setup.build(None, self.output, root=self.root, public_client_id=self.public)
        personal = self.root / 'personal.exe'
        setup.build(self.client, personal, root=self.root)
        for file, opt, allowed in ((self.output, '--verify-public', True),
                                   (self.output, '--verify', True),
                                   (personal, '--verify-public', False),
                                   (personal, '--verify', True)):
            with self.subTest(file=file, opt=opt):
                proc = subprocess.run([file, opt], capture_output=True, timeout=30)
                self.assertEqual(proc.returncode == 0, allowed, proc.stderr)
                self.assertNotIn(b'fake-desktop-secret', proc.stdout + proc.stderr)
                self.assertNotIn(self.public.encode('ascii'), proc.stdout + proc.stderr)

    def test_existing_files_are_never_replaced_and_incomplete_sources_fail(self):
        self.output.write_bytes(b'keep')
        with self.assertRaises(FileExistsError):
            setup.build(self.client, self.output, root=self.root)
        self.assertEqual(self.output.read_bytes(), b'keep')
        (self.app / 'record_io.py').unlink()
        with self.assertRaises((FileNotFoundError, ValueError)):
            setup.payload(self.root, self.client)

    def test_release_only_builds_an_id_only_draft_from_main(self):
        text = (setup.ROOT / '.github/workflows/public-windows.yml').read_text(encoding='utf8')
        self.assertIn('workflow_dispatch:', text)
        self.assertIn("github.ref == 'refs/heads/main'", text)
        self.assertIn('persist-credentials: false', text)
        self.assertIn('vars.OBSIDIAN_AGENT_PUBLIC_CLIENT_ID', text)
        self.assertIn('--public-client-id', text)
        self.assertNotIn('--client ', text)
        self.assertNotIn('secrets.', text)
        self.assertLess(text.index('--verify-public'), text.index('gh release create'))
        self.assertIn('--draft', text)
        self.assertNotIn('gh release edit', text)
        self.assertNotIn('pull_request', text)

    @unittest.skipUnless(os.name == 'nt', 'Requires the Windows .NET Framework compiler')
    def test_compiled_installer_verifies_embedded_payload_offline(self):
        setup.build(self.client, self.output, root=self.root)
        self.assertEqual(self.output.read_bytes()[:2], b'MZ')
        verified = subprocess.run([self.output, '--verify'], capture_output=True, timeout=30)
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertIn(b'OK', verified.stdout)
        self.assertNotIn(b'fake-desktop-secret', verified.stdout + verified.stderr)
        # Corrupt a ZIP entry in the embedded resource. Verification must stop before any setup.
        image = bytearray(self.output.read_bytes())
        image[image.index(b'PK\x03\x04') + 30] ^= 1
        self.output.write_bytes(image)
        corrupt = subprocess.run([self.output, '--verify'], capture_output=True, timeout=30)
        self.assertNotEqual(corrupt.returncode, 0)
        self.assertNotIn(b'fake-desktop-secret', corrupt.stdout + corrupt.stderr)
