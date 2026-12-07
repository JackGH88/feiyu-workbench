"""Native bootstrap integration: run with OS tools, never a Python downloader.

Windows CI should run this file with Python on PATH but invoke the PS5.1 helper;
fixtures supply verified archives so no network or published release is required.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import shlex
import subprocess
import sys
import tempfile
import unittest
import zipfile

REPO = Path(__file__).resolve().parents[1]

@unittest.skipUnless(sys.platform in ('darwin', 'win32'), 'native supported OS')
class NativeBootstrapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='native runtime 中文 ')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / 'repo'
        (self.root / 'distribution').mkdir(parents=True)
        (self.root / 'requirements.txt').write_bytes(b'tzdata==2025.2\n')
        self.key = 'windows-x64' if os.name == 'nt' else 'macos-arm64'
        self.env = dict(os.environ, HOME=str(self.base / 'home'), LOCALAPPDATA=str(self.base / 'local'))
        self.cache = (self.base / 'local' if os.name == 'nt' else self.base / 'home/Library/Caches') / 'Feiyu/source-runtime'
        self.manifest({})

    def manifest(self, platforms):
        (self.root / 'distribution/source-runtime.json').write_text(json.dumps({'schemaVersion': 1, 'platforms': platforms}))

    def run_helper(self, check=False):
        if os.name == 'nt':
            args = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(REPO / 'scripts/source-runtime.ps1'), '-Root', str(self.root)]
            if check: args += ['-Check']
        else:
            args = ['/bin/bash', str(REPO / 'scripts/source-runtime.sh'), '--root', str(self.root)]
            if check: args += ['--check']
        return subprocess.run(args, env=self.env, text=True, capture_output=True, timeout=30)

    def bundle(self, members):
        archive = self.base / 'test.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            for name, data, mode in members:
                # ZipInfo(name) normalizes backslashes on Windows; assign after
                # construction so the malicious fixture retains its raw name.
                info = zipfile.ZipInfo()
                info.filename = name
                info.orig_filename = name
                info.create_system = 3
                info.external_attr = mode << 16
                z.writestr(info, data)
        raw = archive.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        entry = {'urls': ['https://invalid.example/runtime.zip'], 'sha256': digest, 'bytes': len(raw), 'requirementsSha256': hashlib.sha256((self.root / 'requirements.txt').read_bytes()).hexdigest()}
        self.manifest({self.key: entry})
        (self.cache / 'archives').mkdir(parents=True, exist_ok=True)
        target = self.cache / 'archives' / (digest + '.bundle')
        target.write_bytes(raw)
        return target

    def test_no_release_is_explicit_fallback(self):
        r = self.run_helper()
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(r.stdout, '')
        self.assertFalse(self.cache.exists())

    def test_check_never_downloads_or_creates_cache(self):
        self.manifest({self.key: {'urls': ['https://invalid.example/runtime.zip'], 'sha256': 'a'*64, 'bytes': 100, 'requirementsSha256': hashlib.sha256((self.root / 'requirements.txt').read_bytes()).hexdigest()}})
        r = self.run_helper(check=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('check', r.stderr.lower())
        self.assertEqual(r.stdout, '')
        self.assertFalse(self.cache.exists())

    def test_unsafe_archives_never_reach_python(self):
        for members in [
            [('../escape', b'x', stat.S_IFREG | 0o644)],
            [('python/link', b'../../escape', stat.S_IFLNK | 0o777)],
            [('A', b'a', stat.S_IFREG), ('a', b'b', stat.S_IFREG)],
            [('CON.txt', b'x', stat.S_IFREG)],
            [('a/../b', b'x', stat.S_IFREG)],
            [('a\\b', b'x', stat.S_IFREG)],
            [('a', b'x', stat.S_IFREG), ('a/b', b'x', stat.S_IFREG)],
        ]:
            with self.subTest(members=members):
                self.bundle(members)
                r = self.run_helper()
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual(r.stdout, '')
                self.assertFalse((self.base / 'escape').exists())
                self.assertFalse((self.cache / 'runtimes').exists())
                self.assertRegex(r.stderr.lower(), 'unsafe|duplicate|links|conflicting')

    def test_requirements_mismatch_is_fatal(self):
        self.bundle([('python/file', b'x', stat.S_IFREG)])
        (self.root / 'requirements.txt').write_text('changed')
        r = self.run_helper()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('requirements', r.stderr.lower())

    def test_invalid_cache_is_preserved_without_download(self):
        archive = self.bundle([('file', b'x', stat.S_IFREG)])
        archive.write_bytes(b'tampered')
        r = self.run_helper()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('preserved', r.stderr.lower())
        self.assertEqual(archive.read_bytes(), b'tampered')
        self.assertNotIn('download attempt', r.stderr.lower())

    def test_invalid_manifest_does_not_fall_back(self):
        self.manifest({self.key: None})
        r = self.run_helper()
        self.assertNotIn(r.returncode, (0, 3))
        self.assertEqual(r.stdout, '')

    def test_declared_expansion_limit(self):
        archive = self.bundle([('one', b'x', stat.S_IFREG), ('two', b'x', stat.S_IFREG)])
        data = bytearray(archive.read_bytes())
        offset = 0
        for _ in range(2):
            offset = data.index(b'PK\x01\x02', offset)
            struct.pack_into('<I', data, offset + 24, 3500000000)
            offset += 46
        self.replace_archive(archive, data)
        r = self.run_helper()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('expansion', r.stderr.lower())
        self.assertEqual(r.stdout, '')

    def replace_archive(self, old, data):
        manifest = json.loads((self.root / 'distribution/source-runtime.json').read_text())
        entry = manifest['platforms'][self.key]
        entry['sha256'] = hashlib.sha256(data).hexdigest()
        entry['bytes'] = len(data)
        (old.parent / (entry['sha256'] + '.bundle')).write_bytes(data)
        self.manifest(manifest['platforms'])

    @unittest.skipUnless(sys.platform == 'darwin', 'real official handoff via a forwarding executable')
    def test_official_cache_and_seal_created_by_python(self):
        candidates = [sys.executable, '/opt/homebrew/bin/python3']
        usable = None
        for candidate in candidates:
            if Path(candidate).exists() and subprocess.run([candidate, '-c', 'import sys; sys.exit(sys.version_info < (3,10))']).returncode == 0:
                usable = candidate
                break
        if not usable:
            self.skipTest('Python >= 3.10 required to run the existing official helper')
        (self.root / 'scripts').mkdir()
        shutil.copyfile(REPO / 'scripts/source_runtime.py', self.root / 'scripts/source_runtime.py')
        stub = ('#!/bin/sh\nexec ' + shlex.quote(usable) + ' "$@"\n').encode()
        archive = self.bundle([('python/bin/python3', stub, stat.S_IFREG | 0o755), ('tools/ffmpeg', b'x', stat.S_IFREG | 0o755), ('tools/ffprobe', b'x', stat.S_IFREG | 0o755), ('wheelhouse/tzdata-2025.2.whl', b'x', stat.S_IFREG | 0o644)])
        r = self.run_helper()
        self.assertEqual(r.returncode, 0, r.stderr)
        target = (self.cache / 'runtimes' / archive.stem).resolve()
        self.assertEqual(r.stdout, str(target / 'python/bin/python3') + '\n')
        seal = json.loads(target.with_suffix('.json').read_text())
        self.assertTrue(seal['python/bin/python3']['executable'])
        self.assertEqual(list((self.cache / 'bootstrap').iterdir()), [])
        # Official cache inventory must also validate on a subsequent call.
        second = self.run_helper()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout, r.stdout)

    @unittest.skipUnless(sys.platform == 'darwin', 'executable mode and handoff on mac')
    def test_verified_archive_handoff_and_executable_bits(self):
        # Stub only the bundled executable: observe actual native extraction/handoff.
        stub = b'#!/bin/sh\necho "handoff $*" >&2\nprintf "%s\\n" "/verified/python"\n'
        self.bundle([('python/bin/python3', stub, stat.S_IFREG | 0o755), ('tools/ffmpeg', b'x', stat.S_IFREG | 0o755), ('tools/ffprobe', b'x', stat.S_IFREG | 0o755), ('wheelhouse/tzdata-2025.2.whl', b'x', stat.S_IFREG | 0o644)])
        r = self.run_helper()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), '/verified/python')
        self.assertIn('prepare_runtime', r.stderr)
        self.assertFalse((self.cache / 'runtimes').exists(), 'native code must not forge official seal')

if __name__ == '__main__':
    unittest.main()
