"""Pinned downloads and immutable, content-checked packaging caches (Python 3.9+)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
CACHE = ROOT / '.cache/macos-runtime'


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def fetch_locked(name, entry, cache=None):
    cache = Path(cache or CACHE)
    cache.mkdir(parents=True, exist_ok=True)
    expected = entry.get('sha256', '')
    if len(expected) != 64 or any(c not in '0123456789abcdef' for c in expected):
        raise ValueError('缺少有效的固定校验值：' + name)
    if Path(name).name != name:
        raise ValueError('非法下载文件名')
    target = cache / name
    if target.exists():
        if sha(target) != expected:
            raise ValueError('缓存校验失败，请移走损坏文件后重试：' + str(target))
        return target
    fd, temporary = tempfile.mkstemp(prefix=name + '.', suffix='.part', dir=cache)
    os.close(fd)
    temporary = Path(temporary)
    try:
        with urllib.request.urlopen(entry['url'], timeout=60) as response, temporary.open('wb') as output:
            shutil.copyfileobj(response, output)
        if sha(temporary) != expected:
            raise ValueError('下载校验失败：' + name)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def safe_extract(archive, destination):
    destination = Path(destination).resolve()
    with tarfile.open(archive) as tar:
        for item in tar.getmembers():
            path = (destination / item.name).resolve()
            if not path.is_relative_to(destination) or not (item.isfile() or item.isdir() or item.issym() or item.islnk()):
                raise ValueError('压缩包包含不安全路径：' + item.name)
            if item.issym() or item.islnk():
                link = ((path.parent if item.issym() else destination) / item.linkname).resolve()
                if not link.is_relative_to(destination):
                    raise ValueError('压缩包包含外部链接：' + item.name)
        # The bootstrap Python may be 3.9; validate before extracting there too.
        if hasattr(tarfile, 'data_filter'):
            tar.extractall(destination, filter='data')
        else:
            tar.extractall(destination)


def inventory(directory):
    result = {}
    for p in sorted(Path(directory).rglob('*')):
        if p.name == '.cache-manifest.json':
            continue
        key = str(p.relative_to(directory))
        if p.is_symlink():
            result[key] = {'link': os.readlink(p)}
        elif p.is_file():
            result[key] = {'sha256': sha(p), 'mode': p.stat().st_mode & 0o777}
    return result


def cache_valid(directory, key):
    try:
        record = json.loads((Path(directory) / '.cache-manifest.json').read_text())
        return record['key'] == key and bool(record['files']) and record['files'] == inventory(directory)
    except (OSError, ValueError, KeyError):
        return False


def seal_cache(directory, key):
    (Path(directory) / '.cache-manifest.json').write_text(json.dumps({'key': key, 'files': inventory(directory)}, sort_keys=True))


def clean_env():
    env = dict(os.environ)
    for key in ['PYTHONPATH', 'PYTHONHOME', 'DYLD_LIBRARY_PATH', 'DYLD_INSERT_LIBRARIES']:
        env.pop(key, None)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    return env


def ensure_runtime(arch):
    lock = json.loads((HERE / 'downloads.json').read_text())
    name = 'python-' + arch + '.tar.gz'
    archive = fetch_locked(name, lock[name])
    key = fingerprint({'arch': arch, 'archive': lock[name], 'requirements': sha(HERE / 'requirements.lock'), 'recipe': sha(Path(__file__))})
    target = CACHE / 'runtimes' / arch / key
    if cache_valid(target, key):
        print('复用 Python 与依赖缓存：' + arch, flush=True)
        return target / 'python', key
    print('准备独立 Python 与依赖：' + arch, flush=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.prepare-', dir=target.parent) as tmp:
        stage = Path(tmp) / 'payload'
        stage.mkdir()
        safe_extract(archive, stage)
        subprocess.run([str(stage/'python/bin/python3.12'), '-I', '-B', '-m', 'pip', 'install', '--no-compile', '-r', str(HERE/'requirements.lock')], env=clean_env(), check=True)
        seal_cache(stage, key)
        if target.exists():
            shutil.rmtree(target)
        stage.rename(target)
    return target / 'python', key


def main():
    parser = argparse.ArgumentParser(description='下载并校验固定 Python 运行时，不修改锁定清单')
    parser.add_argument('--arch', choices=['both', 'arm64', 'x86_64'], default='both')
    args = parser.parse_args()
    lock = json.loads((HERE/'downloads.json').read_text())
    for arch in (['arm64', 'x86_64'] if args.arch == 'both' else [args.arch]):
        print(fetch_locked('python-'+arch+'.tar.gz', lock['python-'+arch+'.tar.gz']))

if __name__ == '__main__':
    main()
