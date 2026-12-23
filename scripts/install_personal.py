"""Build a one-use private installer from a checked-out copy of the repository."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

if __name__ == '__main__':
    # The launcher uses Python isolated mode. Import only the adjacent builder.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import build_windows_setup as setup
else:
    from scripts import build_windows_setup as setup


def install(client, *, verify):
    with tempfile.TemporaryDirectory(prefix='obsidian-personal-') as temp:
        output = Path(temp) / 'ObsidianAgent-Setup.exe'
        setup.build(client, output)
        subprocess.run([str(output), '--verify'], check=True, timeout=30)
        if verify:
            return 0
        return subprocess.run([str(output)]).returncode


def main():
    verify = os.environ.get('OA_CHECK') == '1'
    client = Path(os.environ['LOCALAPPDATA']) / 'ObsidianAgent/DriveSync/oauth-personal-client.json'
    if not client.is_file():
        if verify:
            print('Personal desktop registration missing.')
            return 1
        from tkinter import Tk, filedialog
        root = Tk()
        root.withdraw()
        try:
            path = filedialog.askopenfilename(parent=root, title='본인의 개인용 Google 앱 등록 파일 선택 (로그인 토큰 제외)',
                                              filetypes=[('Google desktop OAuth JSON', '*.json')])
        finally:
            root.destroy()
        if not path:
            return 0
        client = Path(path)
    try:
        return install(client, verify=verify)
    except (OSError, ValueError, subprocess.SubprocessError):
        print('개인용 앱 등록 JSON과 설치 소스, Windows .NET Framework를 확인하세요.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
