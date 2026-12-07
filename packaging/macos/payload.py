"""Explicit runtime payload inventory; new files require a reviewed manifest edit."""
import json
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = Path(__file__).with_name('payload-files.json')


def local_scripts(root):
    class Scripts(HTMLParser):
        def __init__(self):
            super().__init__()
            self.paths = []

        def handle_starttag(self, tag, attrs):
            src = dict(attrs).get('src') if tag == 'script' else None
            if not src:
                return
            url = urlsplit(src)
            if url.scheme or url.netloc:
                return
            path = Path(unquote(url.path).lstrip('/'))
            if '..' in path.parts:
                raise ValueError('Unsafe entry script: ' + src)
            self.paths.append(path.as_posix())

    parser = Scripts()
    parser.feed((root/'static/index.html').read_text())
    return parser.paths


def validate_entry_scripts(root, files=None):
    for name in local_scripts(root):
        if files is not None and name not in files:
            raise ValueError('Entry script missing from runtime payload manifest: ' + name)
        if not (root/name).is_file():
            raise ValueError('Entry script missing from runtime payload: ' + name)


def payload_files():
    files = json.loads(MANIFEST.read_text())
    if not isinstance(files, list) or len(files) != len(set(files)):
        raise ValueError('Invalid runtime payload manifest')
    for name in files:
        path = Path(name)
        if path.is_absolute() or '..' in path.parts or path.parts[0] not in {'app', 'static', 'resources', 'ui-design-standard'}:
            raise ValueError('Invalid runtime payload path')
        if any(part in {'previews', '__pycache__', '.env', 'logs', 'tests'} for part in path.parts):
            raise ValueError('Non-runtime payload file')
        source = ROOT / path
        if source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(ROOT.resolve()):
            raise ValueError('Missing or unsafe runtime payload file: ' + name)
    validate_entry_scripts(ROOT, files)
    return files
