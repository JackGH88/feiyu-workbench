#!/usr/bin/env python3
"""Rehearse migration on disposable copies; never start workers or read keychain.

Copies package records and runtime metadata. Media files are represented by an
inventory because migration must preserve their existing references, not render
or move them. All symlinks into the source data root are redirected to the copy.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.plugins.packages import PackageManager
from app.plugins.registry import PluginRegistry
from app.plugins.state import PluginStateStore
from app.plugins.credentials import InMemoryCredentialStore

SKIP_DIRS = {'node_modules', '__pycache__', '.npm-cache', '.uv-cache', '.cache', '.venv'}
MEDIA = {'.mp4','.mov','.webm','.mp3','.wav','.m4a','.png','.jpg','.jpeg','.webp'}


def fingerprint(root):
    result = {}
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = [name for name in dirs if name not in SKIP_DIRS and not name.startswith(('.venv', '.uv-', '.npm-'))]
        for name in names:
            p = Path(folder)/name
            if p.is_file() and not p.is_symlink() and p.suffix not in MEDIA and p.suffix not in {'.pyc', '.lock'}:
                result[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return result


def rehearse(source):
    source = source.resolve()
    package_root = source/'workspace/plugin-packages'
    runtime_root = source/'workspace/plugins'
    before = fingerprint(runtime_root)
    state_before = (source/'workspace/plugins.json').read_bytes()
    with tempfile.TemporaryDirectory(prefix='plugin-migration-rehearsal-') as temporary:
        dest = Path(temporary)
        workspace = dest/'workspace'; workspace.mkdir()
        shutil.copytree(package_root, workspace/'plugin-packages', symlinks=True)
        shutil.copy2(source/'workspace/plugins.json', workspace/'plugins.json')
        def ignore(folder, names):
            return [n for n in names if Path(n).suffix in MEDIA or n in SKIP_DIRS or n.startswith(('.venv', '.uv-', '.npm-'))]
        shutil.copytree(runtime_root, workspace/'plugins', symlinks=True, ignore=ignore)
        for path in (workspace/'plugins').rglob('*'):
            if path.is_symlink():
                target = path.resolve()
                if target.is_relative_to(source):
                    path.unlink(); path.symlink_to(dest/target.relative_to(source), target_is_directory=True)
                elif target.is_relative_to(dest):
                    continue
                else:
                    # Referenced fonts/assets may live outside the workspace. Copy
                    # regular files into the sandbox; never retain a writable link.
                    replacement = dest/'external-assets'/hashlib.sha256(str(target).encode()).hexdigest()
                    if target.is_dir():
                        raise RuntimeError('External directory requires explicit handling: '+str(path))
                    replacement.parent.mkdir(parents=True, exist_ok=True)
                    if target.is_file() and not replacement.exists(): shutil.copyfile(target, replacement)
                    path.unlink(); path.symlink_to(replacement)
        # Development data may already have undergone a rehearsal: use retained
        # legacy records to exercise migration again, only inside this copy.
        copied_packages = workspace/'plugin-packages'
        for name in ['global-format.json','global-migration-journal.json']:
            (copied_packages/name).unlink(missing_ok=True)
        for name in ['global','global-migration-backup']:
            if (copied_packages/name).exists(): shutil.rmtree(copied_packages/name)
        registry = PluginRegistry(PluginStateStore(workspace/'plugins.json'), InMemoryCredentialStore(),
                                  media_root=workspace/'plugins')
        manager = PackageManager(copied_packages, registry)
        old = registry._state.read_all()
        copied_before = fingerprint(workspace/'plugins')
        manager.activate()
        after = registry._state.read_all()
        assert all(after.get(k) == v for k,v in old.items()), 'Existing account state changed'
        copied_after = fingerprint(workspace/'plugins')
        assert all(copied_after.get(k) == v for k,v in copied_before.items()), 'Existing runtime metadata changed'
        report = {'source':str(source), 'committed':manager.marker.exists(),
                  'waiting':manager.migration_pending, 'errors':manager.migration_errors,
                  'existingStatePreserved':True, 'existingRuntimeMetadataPreserved':True,
                  'metadataFilesChecked':len(copied_before),
                  'versions': {pid: record.get('active',{}).get('manifest',{}).get('version')
                               for pid,record in manager.shared.state.read_all().items()}}
    assert fingerprint(runtime_root) == before, 'Source runtime metadata changed'
    assert (source/'workspace/plugins.json').read_bytes() == state_before, 'Source state changed'
    return report


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    args=parser.parse_args()
    print(json.dumps(rehearse(args.source),ensure_ascii=False,indent=2))
