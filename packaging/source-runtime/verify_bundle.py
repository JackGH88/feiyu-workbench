"""Native no-system-Python bootstrap, offline dependencies and public-source smoke."""
from pathlib import Path
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import source_runtime as runtime


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle-dir', type=Path, required=True)
    parser.add_argument('--online', action='store_true', help='Use published manifest URLs without seeding the archive cache')
    args = parser.parse_args()
    key = runtime.platform_key()
    bundles = list(args.bundle_dir.glob('source-runtime-' + key + '-*.zip'))
    if len(bundles) != 1:
        raise SystemExit('Supply a directory containing exactly one platform candidate')
    archive = bundles[0].resolve()
    meta = json.loads(archive.with_suffix('.json').read_text(encoding='utf-8'))
    assert runtime.sha256(archive) == meta['sha256'] and archive.stat().st_size == meta['bytes']
    # A CI fixture nested under TEMP must not masquerade as LOCALAPPDATA: that
    # adds an artificial 60+ characters beyond the normal user's cache base.
    temp_parent = archive.anchor if key == 'windows-x64' else None
    with tempfile.TemporaryDirectory(prefix='feiyu-acceptance-', dir=temp_parent) as temp:
        base = Path(temp)
        project = base / '飞鱼 source with spaces'
        project.mkdir()
        files = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode().split('\0')
        for name in filter(None, files):
            target = project / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, target)
        entry = {n: meta[n] for n in ('sha256', 'bytes', 'requirementsSha256')}
        # Candidate verification is offline; no unpublished URL is consumed.
        entry['urls'] = ['https://example.invalid/verified-candidate.zip']
        if args.online:
            entry = json.loads((ROOT / 'distribution/source-runtime.json').read_text(encoding='utf-8'))['platforms'][key]
            assert all(entry[n] == meta[n] for n in ('sha256', 'bytes', 'requirementsSha256')), 'Published candidate differs'
        (project / 'distribution/source-runtime.json').write_text(json.dumps({'schemaVersion': 1, 'platforms': {key: entry}}), encoding='utf-8')
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1')
        if key == 'windows-x64':
            env['LOCALAPPDATA'] = str(base / 'local-appdata')
            cache = Path(env['LOCALAPPDATA']) / 'Feiyu/source-runtime'
            system = Path(os.environ['SYSTEMROOT']) / 'System32'
            env['PATH'] = str(system)
            command = [str(system / 'WindowsPowerShell/v1.0/powershell.exe'), '-NoProfile', '-ExecutionPolicy', 'Bypass',
                       '-File', str(project / 'scripts/source-runtime.ps1'), '-Root', str(project)]
        else:
            cache = runtime.cache_root(project)
            env['PATH'] = '/usr/bin:/bin:/usr/sbin:/sbin'
            command = ['/bin/bash', str(project / 'scripts/source-runtime.sh'), '--root', str(project)]
        cached = cache / 'archives' / (entry['sha256'] + '.bundle')
        cached.parent.mkdir(parents=True, exist_ok=True)
        cache_existed = cached.exists()
        if not args.online and not cache_existed:
            shutil.copyfile(archive, cached)
        result = subprocess.run(command, env=env, cwd=project, capture_output=True, text=True, encoding='utf-8', timeout=900)
        print(result.stderr, flush=True)
        result.check_returncode()
        python = Path(result.stdout.strip())
        assert python.is_file(), repr(result.stdout)
        installed = python.parent.parent if key == 'macos-arm64' else python.parent
        installed = installed.parent
        before = runtime.inventory(installed)
        subprocess.run([str(python), '-I', '-B', '-X', 'utf8', '-m', 'venv', str(project / '.venv')], check=True, env=env, timeout=180)
        vpython = project / ('.venv/Scripts/python.exe' if key == 'windows-x64' else '.venv/bin/python')
        if key == 'windows-x64':
            marker = project / 'background-python.txt'
            subprocess.run([str(vpython.with_name('pythonw.exe')), '-I', '-B', '-X', 'utf8', '-c',
                            'from pathlib import Path; import sys; Path(sys.argv[1]).write_text("ok")',
                            str(marker)], check=True, env=env, timeout=60)
            assert marker.read_text() == 'ok', 'Background service interpreter failed'
        subprocess.run([str(vpython), '-I', '-B', '-X', 'utf8', '-m', 'pip', '--isolated', 'install', '--no-index',
                        '--only-binary=:all:', '--no-compile', '--find-links', str(installed / 'wheelhouse'),
                        '-r', str(project / 'requirements.txt')], env=env, check=True, timeout=300)
        subprocess.run([str(vpython), '-I', '-B', '-X', 'utf8', '-m', 'pip', 'check'], env=env, check=True, timeout=60)
        suffix = '.exe' if key == 'windows-x64' else ''
        tools = {n: str(installed / 'tools' / (n + suffix)) for n in ('ffmpeg', 'ffprobe')}
        state = project / 'workspace/install/state.json'
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({'tools': tools}), encoding='utf-8')
        smoke = '''
import json,socket
from zoneinfo import ZoneInfo
from unittest.mock import patch
assert ZoneInfo('Asia/Shanghai')
from app.plugins import credentials
credentials.default_credential_store=credentials.InMemoryCredentialStore
original_connect=socket.socket.connect
def local_connect(sock,address):
 if isinstance(address,tuple) and address[0] in ('127.0.0.1','::1'):
  return original_connect(sock,address)
 if sock.family==getattr(socket,'AF_UNIX',None):
  return original_connect(sock,address)
 raise OSError('External network forbidden')
# Windows asyncio uses loopback TCP for its internal socketpair.
with patch.object(socket.socket,'connect',new=local_connect):
 from app.main import app
 from fastapi.testclient import TestClient
 with TestClient(app) as client:
  response=client.get('/api/health'); assert response.status_code==200,response.text
  health=response.json(); assert health['status']=='ok' and health['plugins']['ok'] and health['downloadDirWritable'],health
  assert client.get('/').status_code==200
  result=client.get('/api/diagnostics/dependencies'); assert result.status_code==200,result.text
  assert result.json()['dependencies']['python']['ok'],result.text
print('Exported source health, plugins, diagnostics, timezone: PASS')
'''
        subprocess.run([str(vpython), '-B', '-c', smoke], cwd=project, env=env, check=True, timeout=120)
        subprocess.run([str(vpython), '-B', '-m', 'app.dependency_diagnostics', '--verify-media', '--verify-browser'], cwd=project, env=env, check=True, timeout=120)
        assert before == runtime.inventory(installed), 'Runtime files changed during acceptance'
        report = {'platform': key, 'sha256': meta['sha256'], 'nativeBootstrapWithoutSystemPython': True,
                  'nativeDownloadVerified': bool(args.online and not cache_existed),
                  'offlineDependencies': True, 'relocatedPublicSource': True, 'unicodeAndSpacePath': True,
                  'timezone': True, 'mediaSmoke': True, 'immutableRuntime': True,
                  'serviceRegistrationTested': False, 'browserTested': True}
        if key == 'windows-x64':
            report['backgroundPythonVerified'] = True
        (args.bundle_dir / 'verification.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
