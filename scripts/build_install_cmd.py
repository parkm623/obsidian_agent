"""Build Install-Obsidian-Agent.cmd for a GitHub download, without any OAuth inputs.

Run python scripts/build_install_cmd.py from a clean checkout. Distribute only the
resulting .test-tmp/Install-Obsidian-Agent.cmd. Check it offline with --verify.
"""
import argparse
import ast
import base64
import hashlib
from io import BytesIO
from pathlib import Path
import re
import stat
import zipfile

if __package__:
    from . import build_windows_setup as windows
else:
    import build_windows_setup as windows


_DEFAULT = windows.ROOT / '.test-tmp' / 'Install-Obsidian-Agent.cmd'
_ENTRY = 'obsidian_agent/personal_pc.py'
_GOOGLE_VALUES = re.compile(rb'GOCSPX-|ya29\.|1//[a-zA-Z0-9_-]{18}|[a-zA-Z0-9_-]\.apps\.googleusercontent\.com')

# Only the fixed launcher is executable by cmd.exe. The installer never evaluates
# shell source from a download. The checksum detects corruption, not publisher identity.
_HEADER = r"""@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "OA19_CMD=%~f0"
set "OA19_CHECK=0"
if /i "%~1"=="--verify" set "OA19_CHECK=1"
if not "%~1"=="" if "%OA19_CHECK%"=="0" exit /b 2
pushd "%SystemRoot%\System32" || exit /b 1
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -Command ^
__POWERSHELL__
set "OA19_RESULT=%ERRORLEVEL%"
popd
if not "%OA19_RESULT%"=="0" if "%OA19_CHECK%"=="0" pause
exit /b %OA19_RESULT%
::OA19-ZIP
"""

# PowerShell 5.1 is bundled with Windows. Keep paths outside command strings.
_PS = r"""
$ErrorActionPreference='Stop';
$content=[IO.File]::ReadAllText($env:OA19_CMD,[Text.Encoding]::ASCII);
$marker='::OA19-'+'ZIP';
$index=$content.IndexOf($marker,[StringComparison]::Ordinal);
if ($index -lt 0) { throw 'Incomplete installer' };
$bytes=[Convert]::FromBase64String($content.Substring($index+$marker.Length));
$sha=[Security.Cryptography.SHA256]::Create();
$hash=[BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-','');
$sha.Dispose();
if ($hash -ne '__HASH__') { throw 'SHA256 mismatch. Download the CMD again.' };
$null=[Reflection.Assembly]::Load('System.IO.Compression, Version=4.0.0.0, Culture=neutral, PublicKeyToken=b77a5c561934e089');
$zip=[IO.Compression.ZipArchive]::new([IO.MemoryStream]::new($bytes));
$seen=@{};
foreach ($file in $zip.Entries) {
  $name=$file.FullName;
  if ($seen.ContainsKey($name) -or $name -cnotmatch '\A(?:(?:obsidian_agent/)?[a-zA-Z0-9_]+\.py|README\.md|docs/[a-z-]+\.md|obsidian_agent/claude_title_reader\.ps1|pyproject\.toml)\z') { throw 'Invalid source path' };
  $seen[$name]=$true;
};
foreach ($name in @('server.py','pilot_hook.py','obsidian_agent/personal_pc.py','pyproject.toml')) {
  if (!$seen[$name]) { throw 'Incomplete package' };
};
if ($env:OA19_CHECK -eq '1') { $zip.Dispose(); Write-Host 'Obsidian Agent SHA256 OK'; exit 0 };
$local=$env:LOCALAPPDATA;
if ($local -notmatch '^[a-zA-Z]:\\') { throw 'Use a local Windows profile' };
function FindPython {
  $candidates=@();
  foreach ($base in @(($local+'\Python'), ($local+'\Programs\Python'))) {
    if ([IO.Directory]::Exists($base)) {
      foreach ($dir in [IO.Directory]::GetDirectories($base,'Python*')) { $candidates+=($dir+'\python.exe') };
    };
  };
  foreach ($hive in @([Microsoft.Win32.Registry]::CurrentUser,[Microsoft.Win32.Registry]::LocalMachine)) {
    $core=$hive.OpenSubKey('SOFTWARE\Python\PythonCore');
    if ($null -eq $core) { continue };
    foreach ($version in $core.GetSubKeyNames()) {
      $key=$core.OpenSubKey($version+'\InstallPath');
      if ($key) { $candidates+=($key.GetValue('')+'\python.exe'); $key.Dispose() };
    };
    $core.Dispose();
  };
  foreach ($candidate in $candidates) {
    if ($candidate -match '^[a-zA-Z]:\\' -and [IO.File]::Exists($candidate)) {
      try { & $candidate -I -c 'import sys,venv,tkinter;sys.exit(sys.version_info < (3,11))' 2>$null;
            if ($LASTEXITCODE -eq 0) { return $candidate } } catch {};
    };
  };
};
$python=FindPython;
if (!$python) {
  $winget=$local+'\Microsoft\WindowsApps\winget.exe';
  if ([IO.File]::Exists($winget)) {
    Write-Host 'Installing Python 3.13 for this Windows account...';
    & $winget install --id Python.Python.3.13 --exact --source winget --scope user --silent --disable-interactivity;
    $python=FindPython;
  };
};
if (!$python) { throw 'Install Python 3.11 or newer with Tk, then try again.' };
$base=$local;
foreach ($part in @('ObsidianAgent','runtime',('cmd-'+[Guid]::NewGuid().ToString('N')))) {
  $base+='\'+$part;
  $dir=[IO.Directory]::CreateDirectory($base);
  if ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked installation directory' };
};
$app=$base+'\app';
foreach ($file in $zip.Entries) {
  $path=$app+'\'+$file.FullName.Replace('/','\');
  $null=[IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($path));
  $source=$file.Open();
  $target=[IO.File]::Open($path,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write);
  try { $source.CopyTo($target) } finally { $source.Dispose(); $target.Dispose() };
};
$zip.Dispose();
Set-Location -LiteralPath $app;
Write-Host 'Preparing a private Python environment for Obsidian Agent...';
& $python -I -m venv ($base+'\venv');
if ($LASTEXITCODE -ne 0) { throw 'Python environment setup failed' };
$runner=$base+'\venv\Scripts\python.exe';
& $runner -I -m pip --isolated --disable-pip-version-check install --no-input --quiet '.[drive,desktop]';
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. Check your connection.' };
& $runner -E -s -B -X utf8 -m obsidian_agent.personal_pc;
exit $LASTEXITCODE;
"""


def _check_release(raw):
    """Check the actual packaged login module without executing it during a build."""
    values = {}
    for stmt in ast.parse(raw, filename=_ENTRY).body:
        if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
            continue
        target = stmt.targets[0]
        if not isinstance(target, ast.Name) or target.id not in ('HOST', 'CLIENT_SHA256'):
            continue
        if target.id in values or not isinstance(stmt.value, ast.Constant) or type(stmt.value.value) is not str:
            raise ValueError('Expected one fixed login endpoint and one application fingerprint')
        values[target.id] = stmt.value.value
    if (not re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+\.workers|\.pages|\.workers)\.dev', values.get('HOST', ''))
            or not re.fullmatch('[0-9a-f]{64}', values.get('CLIENT_SHA256', ''))):
        raise ValueError('Configure the personal login relay and application fingerprint before packaging')


def _archive(root):
    """Use the same reviewed source list as the Windows installer, plus personal login."""
    root = Path(root).resolve(strict=True)
    files = {}
    pending = set(windows._ENTRY_POINTS + windows._RESOURCES + (_ENTRY,))
    while pending:
        name = pending.pop()
        if name in files:
            continue
        path = root / name
        if (path.resolve(strict=True) != path or not stat.S_ISREG(path.lstat().st_mode)
                or path.stat().st_nlink != 1):
            raise ValueError(f'Expected a regular source file at {name}')
        files[name] = data = path.read_bytes().replace(b'\r\n', b'\n')
        if _GOOGLE_VALUES.search(data):
            raise ValueError(f'Unexpected Google application or token value in {name}')
        if name == _ENTRY:
            _check_release(data)
        if name.endswith('.py'):
            pending.update(windows._imports(data, name))
    buf = BytesIO()
    with zipfile.ZipFile(buf, 'w') as archive:
        for name in sorted(files):
            archive.writestr(zipfile.ZipInfo(name), files[name], compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def build(output, *, root=windows.ROOT):
    output = Path(output)
    if output.suffix.lower() != '.cmd':
        raise ValueError('Use a .cmd output path')
    raw = _archive(root)
    ps = _PS.replace('__HASH__', hashlib.sha256(raw).hexdigest()).strip()
    if '"' in ps or '%' in ps:
        raise ValueError('Unexpected shell expansion in launcher')
    command = ' ^\n'.join(f' "{line.strip()}"' for line in ps.splitlines())
    header = _HEADER.replace('__POWERSHELL__', command)
    if len(header) > 7600:
        raise ValueError('Installer exceeds Windows cmd.exe command length')
    encoded = base64.b64encode(raw).decode('ascii')
    body = header + '\n'.join(encoded[i:i + 120] for i in range(0, len(encoded), 120)) + '\n'
    with output.open('xb') as f:
        f.write(body.replace('\n', '\r\n').encode('ascii'))
    return hashlib.sha256(output.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--output', type=Path, default=_DEFAULT)
    args = parser.parse_args()
    if args.output == _DEFAULT:
        _DEFAULT.parent.mkdir(exist_ok=True)
    try:
        sha = build(args.output)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f'{sha}  {args.output}')


if __name__ == '__main__':
    main()
