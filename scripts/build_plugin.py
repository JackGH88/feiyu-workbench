"""Build a reproducible ZIP from explicit manifest file allowlist. No runtime data."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.plugins.packages import validate_package


def build(source, output):
    source, output = Path(source), Path(output)
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    names = manifest.pop('include')
    files = {}
    for name in names:
        path = source / name
        if not path.resolve().is_relative_to(source.resolve()) or path.is_symlink():
            raise ValueError('invalid source path')
        files[name] = path.read_bytes()
    manifest['files'] = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}
    import io
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(dict(files, **{'manifest.json': json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2).encode()}).items()):
            info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    validate_package(buffer.getvalue())
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(buffer.getvalue())
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(build(args.source, args.output))
