"""Revalidate a pre-LF Windows candidate against canonical requirements bytes.

Reuses only the already built binaries. Full native build/relocation validation
runs again; an unrelated dependency change is rejected, never relabeled.
"""
from pathlib import Path
import argparse
import email
import hashlib
import json
import shutil
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import source_runtime as runtime
import build_source_runtime as builder


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle-dir', type=Path, required=True)
    args = parser.parse_args()
    if runtime.platform_key() != 'windows-x64':
        raise SystemExit('Native Windows x64 required')
    archives = list(args.bundle_dir.glob('source-runtime-windows-x64-*.zip'))
    if len(archives) != 1:
        raise ValueError('Expected exactly one candidate')
    archive = archives[0].resolve()
    meta_path = archive.with_suffix('.json')
    meta = json.loads(meta_path.read_text(encoding='utf-8'))
    assert archive.stat().st_size == meta['bytes'] and runtime.sha256(archive) == meta['sha256']
    raw = (ROOT / 'requirements.txt').read_bytes()
    if b'\r' in raw:
        raise ValueError('Source checkout must use canonical LF requirements')
    wanted = hashlib.sha256(raw).hexdigest()
    if meta['requirementsSha256'] == wanted:
        print('Candidate already targets canonical requirements')
        return
    if meta['requirementsSha256'] != hashlib.sha256(raw.replace(b'\n', b'\r\n')).hexdigest():
        raise ValueError('Candidate dependency change is not a line-ending-only change')
    with tempfile.TemporaryDirectory(prefix='feiyu-repin-', dir=archive.parent.parent) as temporary:
        work = Path(temporary)
        extracted = work / 'runtime'
        runtime.safe_extract(archive, extracted)
        original = json.loads((extracted / 'build-inputs.json').read_text(encoding='utf-8'))
        if original['requirementsSha256'] != meta['requirementsSha256']:
            raise ValueError('Candidate embedded provenance mismatch')
        python_archive = work / 'python.tar.gz'
        with tarfile.open(python_archive, 'w:gz') as output:
            output.add(extracted / 'python', arcname='python')

        def pin(path, version, **extra):
            return dict(path=str(path), version=version, bytes=path.stat().st_size,
                        sha256=runtime.sha256(path), **extra)

        wheels = []
        for path in sorted((extracted / 'wheelhouse').glob('*.whl')):
            with zipfile.ZipFile(path) as z:
                info = email.message_from_bytes(z.read(next(n for n in z.namelist() if n.endswith('.dist-info/METADATA'))))
            wheels.append(pin(path, info['Version'], package=info['Name']))
        spec = dict(version=meta['version'], requirementsSha256=wanted,
                    python=pin(python_archive, original['artifacts'][0]['version'],
                               originalArchive=original['artifacts'][0]),
                    tools={n: pin(extracted / 'tools' / (n + '.exe'), '7.1.1') for n in ('ffmpeg', 'ffprobe')},
                    wheels=wheels,
                    licenses=[pin(p, '2026.11.05.1', name=p.relative_to(extracted / 'licenses').as_posix())
                              for p in sorted((extracted / 'licenses').rglob('*')) if p.is_file()],
                    licensing=original['licensing'])
        lock = work / 'inputs.json'
        lock.write_text(json.dumps({'schemaVersion': 1, 'platforms': {'windows-x64': spec}}, indent=2), encoding='utf-8')
        result = builder.build(ROOT, lock, 'windows-x64', work / 'output')
        for source in (result, result.with_suffix('.json')):
            target = archive.parent / source.name
            if target.exists():
                raise ValueError('New candidate output already exists')
            shutil.copyfile(source, target)
        archive.unlink()
        meta_path.unlink()
        print('Revalidated canonical candidate: ' + result.name)


if __name__ == '__main__':
    main()
