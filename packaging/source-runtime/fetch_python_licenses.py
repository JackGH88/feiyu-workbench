#!/usr/bin/env python3
"""Fetch pinned redistribution texts, preserving original bytes and existing notices.

Example (standard library only):
  python fetch_python_licenses.py --output .cache/source-runtime-build/python-licenses
  python fetch_python_licenses.py --output DEST --gh /path/to/gh

The optional gh transport uses the public Git blob API; credentials are managed
by gh and never read, logged, or written here. This additive license superset is
not a replacement for Python/pip/wheel LICENSE/NOTICE files already in a bundle.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

MAX_TEXT = 2 * 1024 * 1024


def validate(manifest):
    if manifest.get('schemaVersion') != 1 or not manifest.get('files'):
        raise ValueError('Unsupported/empty license manifest')
    seen = set()
    for item in manifest['files']:
        name = item['path']
        if (not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', name)
                or name.endswith('.') or name.lower() in seen
                or re.fullmatch(r'(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', name)):
            raise ValueError('Unsafe/duplicate output name')
        seen.add(name.lower())
        if not re.fullmatch(r'[0-9a-f]{64}', item['sha256']):
            raise ValueError('Invalid SHA-256')
        if type(item['bytes']) is not int or not 0 < item['bytes'] <= MAX_TEXT:
            raise ValueError('Invalid license size')
        raw = urllib.parse.urlsplit(item['url'])
        if (raw.scheme != 'https' or raw.netloc != 'raw.githubusercontent.com'
                or raw.query or raw.fragment or not re.fullmatch(
                    r'/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/[0-9a-f]{40}/[^\s]+', raw.path)):
            raise ValueError('Expected immutable upstream raw URL')
        if not re.fullmatch(r'repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/git/blobs/[0-9a-f]{40}', item['githubBlob']):
            raise ValueError('Expected immutable Git blob API path')


def verified(data, item):
    if len(data) != item['bytes'] or hashlib.sha256(data).hexdigest() != item['sha256']:
        raise ValueError('License bytes/SHA-256 mismatch: ' + item['path'])
    data.decode('utf-8')  # Do not accidentally archive an HTML/binary API response.
    return data


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Unexpected redirect for pinned license URL')


def fetch(item, gh=None):
    for attempt in range(3):
        try:
            if gh:
                result = subprocess.run([gh, 'api', item['githubBlob']], check=True,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)
                record = json.loads(result.stdout)
                if record.get('encoding') != 'base64' or record.get('size') != item['bytes']:
                    raise ValueError('Invalid Git blob response')
                data = base64.b64decode(record['content'].replace('\n', ''), validate=True)
            else:
                request = urllib.request.Request(item['url'], headers={'User-Agent': 'feiyu-license-fetch/1'})
                with urllib.request.build_opener(NoRedirect()).open(request, timeout=30) as response:
                    data = response.read(item['bytes'] + 1)
            return verified(data, item)
        except (OSError, ValueError, subprocess.SubprocessError, KeyError) as exc:
            if attempt == 2:
                # Avoid printing gh stderr, environment values, or authenticated URLs.
                raise RuntimeError('Cannot fetch/verify ' + item['path'] + ' (' + type(exc).__name__ + ')') from None
            time.sleep(attempt + 1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', '--dest', required=True, type=Path, help='Directory receiving original license/notice texts')
    parser.add_argument('--manifest', type=Path, default=Path(__file__).with_name('python-licenses.json'))
    parser.add_argument('--gh', help='Optional gh executable for public Git blob downloads')
    args = parser.parse_args(argv)
    manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
    validate(manifest)
    output = args.output.absolute()
    # A caller-owned output directory can contain unrelated notices: never prune it.
    for parent in (output, *output.parents):
        if parent.is_symlink():
            raise ValueError('License destination must not contain symlinks')
    output.mkdir(parents=True, exist_ok=True)
    pending = []
    for item in manifest['files']:
        path = output / item['path']
        if path.is_symlink():
            raise ValueError('Refusing license symlink: ' + item['path'])
        if path.exists():
            verified(path.read_bytes(), item)  # Preserve unexpected existing content.
        else:
            pending.append(item)
    with tempfile.TemporaryDirectory(prefix='.license-fetch-', dir=output) as temporary:
        stage = Path(temporary)
        def prepare(item):
            (stage / item['path']).write_bytes(fetch(item, args.gh))
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(prepare, pending))
        # All downloads verified before publishing any new text. No overwrites.
        for item in pending:
            target = output / item['path']
            try:
                with target.open('xb') as stream:
                    stream.write((stage / item['path']).read_bytes())
            except FileExistsError:
                if target.is_symlink():
                    raise ValueError('Refusing license symlink')
                verified(target.read_bytes(), item)
    print('Verified %d license/notice/record files in %s' % (len(manifest['files']), output))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, RuntimeError, OSError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
