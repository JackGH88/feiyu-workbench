"""Build one native, pinned source runtime archive. Never downloads or publishes.

See docs/source-runtime.md for the input lock format and release procedure.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
import zipfile

try:
    from . import source_runtime as runtime
except ImportError:
    import source_runtime as runtime


def local_input(entry, lock_dir):
    """Accept local paths/file URIs ONLY on build side; require exact pinning."""
    if not isinstance(entry.get('version'), str) or not entry['version'].strip():
        raise ValueError('Every input needs an explicit version')
    runtime._digest(entry['sha256'])
    if type(entry['bytes']) is not int or not 0 < entry['bytes'] <= runtime.MAX_DOWNLOAD:
        raise ValueError('Invalid input size')
    source = entry['path']
    if source.startswith('file:'):
        parsed = urllib.parse.urlsplit(source)
        if parsed.netloc not in ('', 'localhost') or parsed.query or parsed.fragment:
            raise ValueError('Only local artifact file URIs are supported')
        path = Path(urllib.request.url2pathname(parsed.path))
    else:
        if '://' in source:
            raise ValueError('Build inputs must be local')
        path = Path(source)
        if not path.is_absolute():
            path = lock_dir / path
    if not path.is_file() or path.stat().st_size != entry['bytes'] or runtime.sha256(path) != entry['sha256']:
        raise ValueError('Input size/checksum mismatch: ' + str(path))
    return path


def _validate_native(root, stage, key, wheel_pins, venv):
    python = runtime.python_path(stage, key)
    env = dict(os.environ)
    for name in list(env):
        if name.startswith(('PIP_', 'PYTHON')):
            env.pop(name)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    expected_machine = 'AMD64' if key == 'windows-x64' else 'arm64'
    subprocess.run([str(python), '-I', '-B', '-X', 'utf8', '-c',
                    'import platform,struct,venv,ssl,sys; assert sys.version_info[:2] in ((3,11),(3,12)); assert struct.calcsize("P")==8; '
                    'assert platform.machine().lower() in ' + repr([expected_machine.lower(), 'x86_64'] if key == 'windows-x64' else ['arm64', 'aarch64'])], env=env, check=True, timeout=900)
    # Real disposable venv install verifies pip, dependency closure, platform tags,
    # requirements markers, and tzdata without network access or host packages.
    subprocess.run([str(python), '-I', '-B', '-X', 'utf8', '-m', 'venv', str(venv)], env=env, check=True, timeout=900)
    if key == 'windows-x64' and not (venv / 'Scripts/pythonw.exe').is_file():
        raise ValueError('Windows venv is missing Scripts/pythonw.exe required by service')
    check_python = venv / ('Scripts/python.exe' if key == 'windows-x64' else 'bin/python')
    # Validate EVERY supplied wheel, even optional/unselected ones, against the
    # actual target interpreter's tags. pip's vendored packaging needs no build dependency.
    subprocess.run([str(check_python), '-I', '-B', '-X', 'utf8', '-c',
                    'import json,sys; from pip._vendor.packaging.tags import sys_tags; '
                    'from pip._vendor.packaging.utils import parse_wheel_filename; '
                    'from pip._vendor.packaging.version import Version; '
                    'supported=set(sys_tags()); pins=json.loads(sys.argv[1]); '
                    '[(None if tags & supported and version == Version(pins[name]) else '
                    'sys.exit("Incompatible wheel tag/version: " + name)) '
                    'for name in pins for _,version,_,tags in [parse_wheel_filename(name)]]',
                    json.dumps(wheel_pins)], env=env, check=True, timeout=900)
    subprocess.run([str(check_python), '-I', '-B', '-X', 'utf8', '-m', 'pip', '--isolated', 'install',
                    '--no-index', '--only-binary=:all:', '--no-compile', '--disable-pip-version-check',
                    '--find-links', str(stage / 'wheelhouse'), '-r', str(root / 'requirements.txt'), 'tzdata==2025.2'], env=env, check=True, timeout=900)
    subprocess.run([str(check_python), '-I', '-B', '-X', 'utf8', '-m', 'pip', 'check'], env=env, check=True, timeout=900)
    for name in ('ffmpeg', 'ffprobe'):
        subprocess.run([str(stage / 'tools' / (name + ('.exe' if key == 'windows-x64' else ''))), '-version'], env=env, check=True, stdout=subprocess.DEVNULL, timeout=60)


def build(root, lock_path, key, output):
    root, lock_path, output = Path(root), Path(lock_path), Path(output)
    if runtime.platform_key() != key:
        raise ValueError('Build on the target OS/architecture to validate executable and wheel compatibility')
    runtime.validate_requirements(root / 'requirements.txt')
    lock = json.loads(lock_path.read_text(encoding='utf-8'))
    if lock.get('schemaVersion') != 1:
        raise ValueError('Unsupported input lock schema')
    spec = lock['platforms'][key]
    if runtime.sha256(root / 'requirements.txt') != spec['requirementsSha256']:
        raise ValueError('Input lock requirements fingerprint mismatch')
    if not isinstance(spec.get('version'), str) or not spec['version'].strip():
        raise ValueError('Missing runtime version')
    # All inputs verified before executing any supplied binary.
    python_archive = local_input(spec['python'], lock_path.parent)
    tools = {name: local_input(spec['tools'][name], lock_path.parent) for name in ('ffmpeg', 'ffprobe')}
    wheels = [(item, local_input(item, lock_path.parent)) for item in spec['wheels']]
    if not spec.get('licenses') or not isinstance(spec.get('licensing'), dict) or not spec['licensing'].get('mediaSources'):
        raise ValueError('Pinned license files and licensing.mediaSources provenance are required')
    licenses = [(item, local_input(item, lock_path.parent)) for item in spec.get('licenses', [])]
    names = [p.name.casefold() for _, p in wheels]
    if not wheels or len(set(names)) != len(names) or any(p.suffix != '.whl' for _, p in wheels):
        raise ValueError('Supply unique pinned wheel files only')
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.source-runtime-', dir=output) as tmp:
        stage = Path(tmp) / 'runtime'
        runtime.safe_extract(python_archive, stage)
        # Python archive contains python/ at its root, no other components.
        if {p.name for p in stage.iterdir()} != {'python'}:
            raise ValueError('Python input archive must contain exactly python/')
        (stage / 'tools').mkdir()
        for name, source in tools.items():
            dest = stage / 'tools' / (name + ('.exe' if key == 'windows-x64' else ''))
            shutil.copyfile(source, dest)
            dest.chmod(0o755)
        (stage / 'wheelhouse').mkdir()
        for _, wheel in wheels:
            shutil.copyfile(wheel, stage / 'wheelhouse' / wheel.name)
        if licenses:
            (stage / 'licenses').mkdir()
            for item, source in licenses:
                name = str(runtime.safe_name(item.get('name', source.name)))
                destination = stage / 'licenses' / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                with destination.open('xb') as out, source.open('rb') as inp:
                    shutil.copyfileobj(inp, out)
        runtime.validate_layout(stage, key)
        wheel_pins = {path.name: item['version'] for item, path in wheels}
        _validate_native(root, stage, key, wheel_pins, Path(tmp) / 'check-venv')
        (stage / 'build-inputs.json').write_text(json.dumps({'schemaVersion': 1, 'platform': key, 'version': spec['version'], 'requirementsSha256': spec['requirementsSha256'], 'licensing': spec.get('licensing', {}), 'artifacts': [{k: v for k, v in item.items() if k != 'path'} for item in [spec['python'], *spec['tools'].values(), *spec['wheels'], *spec.get('licenses', [])]]}, ensure_ascii=False, indent=2), encoding='utf-8')
        archive = Path(tmp) / 'bundle.zip'
        with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for path in sorted(stage.rglob('*')):
                if path.is_file():
                    info = zipfile.ZipInfo(path.relative_to(stage).as_posix(), date_time=(2020, 1, 1, 0, 0, 0))
                    info.create_system = 3
                    info.external_attr = (0o100755 if path.stat().st_mode & 0o111 else 0o100644) << 16
                    info.compress_type = zipfile.ZIP_DEFLATED
                    with path.open('rb') as inp, z.open(info, 'w', force_zip64=True) as out:
                        shutil.copyfileobj(inp, out)
        # Exercise client extraction and ensure no oversized or unsupported payload ships.
        runtime.safe_extract(archive, Path(tmp) / 'roundtrip')
        runtime.validate_layout(Path(tmp) / 'roundtrip', key)
        # Hide the original runtime to detect hardcoded paths into the staging tree.
        hidden_stage = Path(tmp) / 'original-hidden'
        stage.rename(hidden_stage)
        _validate_native(root, Path(tmp) / 'roundtrip', key, wheel_pins, Path(tmp) / 'roundtrip-venv')
        digest = runtime.sha256(archive)
        if archive.stat().st_size > runtime.MAX_DOWNLOAD:
            raise ValueError('Built bundle exceeds client download limit')
        dest = output / ('source-runtime-' + key + '-' + digest[:16] + '.zip')
        metadata = {'schemaVersion': 1, 'platform': key, 'version': spec['version'],
                    'sha256': digest, 'bytes': archive.stat().st_size,
                    'requirementsSha256': spec['requirementsSha256'],
                    'published': False}
        archive.replace(dest)
        dest.with_suffix('.json').write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
        return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--inputs', required=True, type=Path, help='Local pinned input lock JSON')
    parser.add_argument('--platform', required=True, choices=sorted(runtime.PLATFORMS))
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    print(build(args.root.resolve(), args.inputs.resolve(), args.platform, args.output.resolve()))


if __name__ == '__main__':
    main()
