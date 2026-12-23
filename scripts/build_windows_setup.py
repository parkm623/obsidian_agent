"""Build a private desktop-client installer or a public ID-only Windows installer."""
import argparse
import ast
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import zipfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
_ENTRY_POINTS = ('server.py', 'pilot_hook.py', 'obsidian_agent/__init__.py',
                 'obsidian_agent/new_pc.py', 'obsidian_agent/drive_sync.py',
                 'obsidian_agent/drive_restore.py', 'obsidian_agent/sync_drive.py',
                 # Standalone backup tools and public migration helpers have no server imports.
                 'obsidian_agent/group_drive.py', 'obsidian_agent/desktop_ui.py',
                 'obsidian_agent/client_setup.py', 'obsidian_agent/record_layout.py',
                 'obsidian_agent/workflows.py')
_RESOURCES = ('pyproject.toml', 'README.md', 'obsidian_agent/claude_title_reader.ps1',
              'docs/mcp-chat.md', 'docs/claude-project-instructions.md')


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Duplicate OAuth field')
    return obj


def _desktop_client(path):
    # Only the original desktop client JSON can be used. Never import a PC's session.
    if path.stat().st_size > 32768:
        raise ValueError('Oversized OAuth client file')
    data = json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=_unique)
    required = {'client_id', 'client_secret', 'token_uri', 'auth_uri'}
    optional = {'project_id', 'redirect_uris', 'auth_provider_x509_cert_url'}
    info = data.get('installed') if isinstance(data, dict) else None
    if (not isinstance(info, dict) or set(data) != {'installed'}
            or not required <= info.keys() <= required | optional
            or any(not isinstance(info[k], str) for k in info if k != 'redirect_uris')
            or 'redirect_uris' in info and (not isinstance(info['redirect_uris'], list)
                                            or not all(isinstance(u, str) for u in info['redirect_uris']))
            or info['auth_uri'] not in ('https://accounts.google.com/o/oauth2/auth',
                                        'https://accounts.google.com/o/oauth2/v2/auth')
            or info['token_uri'] != 'https://oauth2.googleapis.com/token'
            or not re.fullmatch(r'[A-Za-z0-9_.-]+\.apps\.googleusercontent\.com', info['client_id'])
            or not re.fullmatch(r'[A-Za-z0-9_.-]+', info['client_secret'])):
        raise ValueError('Provide the original Google desktop client JSON without any tokens')
    clean = {k: info[k] for k in required}
    clean['redirect_uris'] = ['http://localhost']
    return json.dumps({'installed': clean}, sort_keys=True).encode()


def _imports(raw, name):
    """Follow the flat package's import graph without executing source or bundling local scripts."""
    for node in ast.walk(ast.parse(raw, filename=name)):
        if isinstance(node, ast.Import):
            modules = [item.name for item in node.names]
        elif isinstance(node, ast.ImportFrom):
            prefix = ('obsidian_agent.' if node.level else '') + (node.module or '')
            modules = ([f'obsidian_agent.{item.name}' for item in node.names]
                       if prefix.rstrip('.') == 'obsidian_agent' else [prefix])
        else:
            continue
        for module in modules:
            if module.startswith('obsidian_agent.'):
                if not re.fullmatch(r'obsidian_agent\.[a-zA-Z0-9_]+', module):
                    raise ValueError(f'Unsupported package import in {name}')
                yield module.replace('.', '/') + '.py'


def payload(root, client=None, *, public_client_id=None):
    root = Path(root).resolve(strict=True)
    if (client is None) == (public_client_id is None):
        raise ValueError('Choose one OAuth client mode')
    if client is not None:
        files = {'desktop-client.json': _desktop_client(Path(client))}
    else:
        if not isinstance(public_client_id, str) or not re.fullmatch(
                r'[A-Za-z0-9][A-Za-z0-9_-]{0,254}\.apps\.googleusercontent\.com', public_client_id):
            raise ValueError('Expected the public Google desktop client ID only')
        files = {'public-client-id.txt': public_client_id.encode('ascii')}
    pending = set(_ENTRY_POINTS + _RESOURCES)
    while pending:
        name = pending.pop()
        key = 'app/' + name
        if key in files:
            continue
        path = root / name
        if (path.resolve(strict=True) != path or not stat.S_ISREG(path.lstat().st_mode)
                or path.stat().st_nlink != 1):
            raise ValueError(f'Expected a regular source file at {name}')
        files[key] = raw = path.read_bytes()
        if name.endswith('.py'):
            pending.update(_imports(raw, name))
    buf = BytesIO()
    with zipfile.ZipFile(buf, 'w') as archive:
        for name, raw in sorted(files.items()):
            archive.writestr(zipfile.ZipInfo(name), raw, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def _compiler():
    net = Path(os.environ['SystemRoot']) / 'Microsoft.NET'
    for platform in ('Framework64', 'Framework'):
        compiler = net / platform / 'v4.0.30319/csc.exe'
        if compiler.is_file():
            return compiler
    raise ValueError('The Windows .NET Framework C# compiler is required to build the installer')


def build(client, output, *, root=ROOT, public_client_id=None):
    output = Path(output).absolute()
    if output.exists():
        raise FileExistsError('Use a new installer filename. Existing files will not be replaced.')
    if output.suffix.lower() != '.exe' or not output.parent.is_dir():
        raise ValueError('Choose an .exe path in an existing private directory')
    raw = payload(root, client, public_client_id=public_client_id)
    source = (HERE / 'WindowsSetup.cs').read_text(encoding='utf-8')
    source = source.replace('__PAYLOAD_SHA256__', hashlib.sha256(raw).hexdigest())
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        (stage / 'payload.zip').write_bytes(raw)
        (stage / 'setup.cs').write_text(source, encoding='utf-8-sig')
        subprocess.run([str(_compiler()), '/nologo', '/target:exe', '/optimize+',
                        '/reference:System.IO.Compression.dll', '/resource:payload.zip,payload',
                        '/out:setup.exe', 'setup.cs'], cwd=stage, check=True)
        with open(output, 'xb', opener=lambda p, flags: os.open(p, flags, 0o600)) as stream:
            stream.write((stage / 'setup.exe').read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--client', type=Path, help='Private builds only. Original desktop OAuth JSON.')
    mode.add_argument('--public-client-id', help='Public builds. External Google desktop OAuth client ID only.')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        build(args.client, args.output, public_client_id=args.public_client_id)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    if args.client is not None:
        print('Created a personal installer. Keep it private. Do not commit it or share it publicly.')
    else:
        print('Created a public installer. Run it with --verify-public before release.')


if __name__ == '__main__':
    main()
