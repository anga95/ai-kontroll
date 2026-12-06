"""Build distribution ZIPs from explicit source-file allowlists.

Run from any directory: python3 scripts/package.py
No external Python dependencies are required.
"""

from pathlib import Path
import re
import zipfile


ROOT = Path(__file__).resolve().parent.parent
ASSETS = (
    'index.html', 'style.css', 'app.mjs', 'api.mjs',
    'optimizer.mjs', 'history.mjs',
)
WINDOWS_FILES = ASSETS + (
    'agent.py', 'quality.py', 'reporting.py', 'telemetry.py', 'Start-Windows.cmd',
    'requirements.txt', 'checks.json', 'LAS-MIG.txt',
)
MAC_FILES = ASSETS + ('bridge.py', 'LAS-MIG.txt')


def archive(folder, names, target):
    """Package known program files, excluding runtime and personal data."""
    temporary = target.with_suffix('.zip.tmp')
    try:
        with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as out:
            for name in names:
                out.write(folder / name, name)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    dist = ROOT / 'dist'
    windows = ROOT / 'windows-agent'
    mac = ROOT / 'local-help'
    match = re.search(r'^AGENT_VERSION\s*=\s*(\d+\.\d+)\s*$',
                      (windows / 'agent.py').read_text(encoding='utf-8'), re.MULTILINE)
    if not match:
        raise SystemExit('Cannot determine AGENT_VERSION in windows-agent/agent.py')
    version = match.group(1)

    for folder, names in ((dist, ASSETS), (windows, WINDOWS_FILES), (mac, MAC_FILES)):
        for name in names:
            if not (folder / name).is_file():
                raise SystemExit(f'Missing source file: {folder / name}')

    for name in ASSETS:
        data = (dist / name).read_bytes()
        (windows / name).write_bytes(data)
        (mac / name).write_bytes(data)
    for name in WINDOWS_FILES:
        if name.endswith('.cmd'):
            cmd = windows / name
            cmd.write_bytes(cmd.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))

    for filename in ('windows-agent.zip', f'windows-agent-v{version}.zip',
                     f'windows-agent-v{version}-startfix.zip',
                     f'windows-agent-v{version}-wifi.zip'):
        archive(windows, WINDOWS_FILES, dist / filename)
        print(f'Built dist/{filename} ({len(WINDOWS_FILES)} files)')
    archive(windows, ('Start-Windows.cmd',), dist / f'startskript-v{version}-fix.zip')
    print(f'Built dist/startskript-v{version}-fix.zip (1 file)')
    archive(mac, MAC_FILES, dist / 'mac-anslutning.zip')
    print(f'Built dist/mac-anslutning.zip ({len(MAC_FILES)} files)')


if __name__ == '__main__':
    main()
