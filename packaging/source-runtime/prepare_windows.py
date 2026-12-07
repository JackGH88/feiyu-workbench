"""Prepare pinned native Windows inputs; build_source_runtime validates offline."""
from pathlib import Path
import argparse
import email
import json
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import source_runtime as runtime

PYTHON = {
    'url': 'https://github.com/astral-sh/python-build-standalone/releases/download/20261021/cpython-3.12.15%2B20261021-x86_64-pc-windows-msvc-install_only_stripped.tar.gz',
    'sha256': 'aac5d331fc3307343f95928fdbea4583f0d53973d08c7e1d081884fbd229a0e1',
    'bytes': 21990627,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--media', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if runtime.platform_key() != 'windows-x64':
        raise SystemExit('Native Windows x64 required')
    base, media = args.output.resolve(), args.media.resolve()
    base.mkdir(parents=True, exist_ok=True)
    license_dir = base / 'python-licenses'
    subprocess.run([sys.executable, str(Path(__file__).with_name('fetch_python_licenses.py')),
                    '--output', str(license_dir)], check=True, timeout=600)
    req = runtime.sha256(ROOT / 'requirements.txt')
    archive = runtime.download(dict(PYTHON, urls=[PYTHON['url']], requirementsSha256=req), base / 'downloads')
    extracted = base / 'interpreter'
    if extracted.exists():
        shutil.rmtree(extracted)
    runtime.safe_extract(archive, extracted)
    python = extracted / 'python/python.exe'
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1')
    wheels = base / 'wheels'
    wheels.mkdir(exist_ok=True)
    subprocess.run([str(python), '-I', '-B', '-X', 'utf8', '-m', 'pip', '--isolated', 'download',
                    '--only-binary=:all:', '--disable-pip-version-check', '--timeout', '30', '--retries', '2',
                    '--index-url', 'https://pypi.org/simple', '-r', str(ROOT / 'requirements.txt'),
                    '--dest', str(wheels)], check=True, env=env, timeout=900)

    def pin(path, version, **extra):
        return dict(path=str(path), version=version, sha256=runtime.sha256(path), bytes=path.stat().st_size, **extra)

    wheel_pins = []
    for path in sorted(wheels.glob('*.whl')):
        with zipfile.ZipFile(path) as z:
            info = email.message_from_bytes(z.read(next(n for n in z.namelist() if n.endswith('.dist-info/METADATA'))))
        wheel_pins.append(pin(path, info['Version'], package=info['Name']))
    licenses = [pin(p, '7.1.1-build', name=p.relative_to(media / 'licenses').as_posix())
                for p in sorted((media / 'licenses').rglob('*')) if p.is_file()]
    licenses += [pin(p, 'python-build-standalone-20261021', name='python-components/' + p.name)
                 for p in sorted(license_dir.iterdir()) if p.is_file()]
    licenses.append(pin(Path(__file__).with_name('python-licenses.json'), '20261021', name='python-components/manifest.json'))
    spec = dict(version='2026.11.05.1', requirementsSha256=req,
                python=pin(archive, '3.12.15', upstream=PYTHON),
                tools={n: pin(media / 'bin' / (n + '.exe'), '7.1.1') for n in ('ffmpeg', 'ffprobe')},
                wheels=wheel_pins, licenses=licenses,
                licensing={'python': 'PSF and component texts retained inside python/ and licenses/python-components/',
                           'media': 'GPL-enabled FFmpeg with static x264 and LAME; complete sources and recipe included',
                           'mediaSources': json.loads((ROOT / 'packaging/macos/media-sources.json').read_text()),
                           'wheels': 'Original wheel metadata and license files retained'})
    lock = base / 'inputs.json'
    lock.write_text(json.dumps({'schemaVersion': 1, 'platforms': {'windows-x64': spec}}, indent=2), encoding='utf-8')
    print(lock)


if __name__ == '__main__':
    main()
