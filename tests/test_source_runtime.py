"""Standalone unittest suite: no app imports, network or third-party dependencies."""
import hashlib
import io
import json
import os
import shutil
import shlex
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import source_runtime as sr
import build_source_runtime as builder


class RuntimeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('git'), 'Git required for checkout encoding regression')
    def test_windows_autocrlf_preserves_pinned_requirements_bytes(self):
        project = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            for name in ('.gitattributes', 'requirements.txt'):
                shutil.copyfile(project / name, repo / name)
            subprocess.run(['git', 'init', '-q'], cwd=repo, check=True)
            subprocess.run(['git', '-c', 'core.autocrlf=true', 'add', '.gitattributes', 'requirements.txt'], cwd=repo, check=True)
            (repo / 'requirements.txt').unlink()
            subprocess.run(['git', '-c', 'core.autocrlf=true', 'checkout-index', 'requirements.txt'], cwd=repo, check=True)
            self.assertEqual(sr.sha256(repo / 'requirements.txt'), sr.sha256(project / 'requirements.txt'))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / 'repo'
        (self.root / 'distribution').mkdir(parents=True)
        (self.root / 'requirements.txt').write_text('example==1.0\n')
        self.archive = self.base / 'bundle.zip'
        self.bundle()
        self.entry = {'urls': ['https://example.invalid/runtime.zip'],
                      'sha256': sr.sha256(self.archive), 'bytes': self.archive.stat().st_size,
                      'requirementsSha256': sr.sha256(self.root / 'requirements.txt')}
        self.manifest({'macos-arm64': self.entry})

    def manifest(self, entries):
        (self.root / 'distribution/source-runtime.json').write_text(json.dumps({'schemaVersion': 1, 'platforms': entries}))

    def bundle(self):
        with zipfile.ZipFile(self.archive, 'w') as z:
            for name in ['python/bin/python3', 'tools/ffmpeg', 'tools/ffprobe', 'wheelhouse/tzdata-1-py3-none-any.whl']:
                z.writestr(name, 'fixture only')

    def response(self, data):
        response = io.BytesIO(data)
        response.geturl = lambda: self.entry['urls'][0]
        response.status = 200
        response.headers = {}
        return response

    def prepare(self):
        with patch.object(sr, 'platform_key', return_value='macos-arm64'), patch.object(sr, 'cache_root', return_value=self.base / 'cache'), patch.object(sr, 'download', return_value=self.archive):
            return sr.prepare_runtime(self.root)

    def test_no_release(self):
        self.manifest({})
        with patch.object(sr, 'download', side_effect=AssertionError('must not download')):
            self.assertIsNone(sr.prepare_runtime(self.root))

    def test_requirements_mismatch(self):
        (self.root / 'requirements.txt').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'fingerprint'):
            self.prepare()

    def test_cache_reuse_and_corruption_preserved(self):
        target = self.prepare()
        with patch.object(sr, 'safe_extract', side_effect=AssertionError('must reuse')):
            self.assertEqual(self.prepare(), target)
        (target / 'tools/ffmpeg').write_text('corrupt')
        (target / 'unexpected').write_text('extra')
        with self.assertRaisesRegex(RuntimeError, 'preserved'):
            self.prepare()
        self.assertEqual((target / 'tools/ffmpeg').read_text(), 'corrupt')
        self.assertTrue((target / 'unexpected').exists())

    def test_missing_seal_preserves_existing_runtime(self):
        target = self.prepare()
        target.with_suffix('.json').unlink()
        with self.assertRaisesRegex(RuntimeError, 'preserved'):
            self.prepare()
        self.assertTrue(target.is_dir())

    def test_download_retry_and_corrupt_cache(self):
        cache = self.base / 'downloads'
        cache.mkdir()
        (cache / (self.entry['sha256'] + '.bundle')).write_bytes(b'corrupt')
        data = self.archive.read_bytes()
        with patch.object(sr.urllib.request.OpenerDirector, 'open', side_effect=[self.response(b'bad'), self.response(data)]) as opened, patch.object(sr.time, 'sleep'):
            path = sr.download(self.entry, cache)
            self.assertEqual(opened.call_count, 2)
        with patch.object(sr.urllib.request.OpenerDirector, 'open', side_effect=AssertionError('cached')):
            self.assertEqual(sr.download(self.entry, cache), path)
        self.assertFalse(list(cache.glob('.download-*')))

    def test_resume_validated_range_and_progress_stderr(self):
        cache = self.base / 'downloads'
        cache.mkdir()
        data = self.archive.read_bytes()
        part = cache / (self.entry['sha256'] + '.part')
        part.write_bytes(data[:20])
        part.with_suffix('.part.json').write_text(json.dumps({'url': self.entry['urls'][0], 'validator': '"test-etag"'}))
        response = self.response(data[20:])
        response.status = 206
        response.headers = {'Content-Range': 'bytes 20-%d/%d' % (len(data)-1, len(data)), 'ETag': '"test-etag"'}
        with patch.object(sr.urllib.request.OpenerDirector, 'open', return_value=response) as opened, patch.object(sr.sys, 'stderr', new_callable=io.StringIO) as progress:
            self.assertEqual(sr.download(self.entry, cache).read_bytes(), data)
            request = opened.call_args.args[0]
            self.assertEqual(request.get_header('Range'), 'bytes=20-')
            self.assertEqual(request.get_header('If-range'), '"test-etag"')
            self.assertIn('/%d bytes' % len(data), progress.getvalue())

    def test_resume_200_restart_and_invalid_range(self):
        cache = self.base / 'downloads'
        cache.mkdir()
        data = self.archive.read_bytes()
        def partial():
            (cache / (self.entry['sha256'] + '.part')).write_bytes(b'wrong prefix')
            (cache / (self.entry['sha256'] + '.part.json')).write_text(json.dumps({'url': self.entry['urls'][0], 'validator': '"old"'}))
        partial()
        bad = self.response(data)
        bad.status = 206
        bad.headers = {'Content-Range': 'bytes 0-1/2'}
        with patch.object(sr.urllib.request.OpenerDirector, 'open', side_effect=[bad, self.response(data)]), patch.object(sr.time, 'sleep'):
            result = sr.download(self.entry, cache)
        result.unlink()
        partial()
        with patch.object(sr.urllib.request.OpenerDirector, 'open', return_value=self.response(data)):
            self.assertEqual(sr.download(self.entry, cache).read_bytes(), data)

    def test_download_size_bound_and_exhaustion(self):
        with patch.object(sr.urllib.request.OpenerDirector, 'open', side_effect=lambda *a, **k: self.response(b'x' * (self.entry['bytes'] + 1))) as opened, patch.object(sr.time, 'sleep'):
            with self.assertRaises(RuntimeError):
                sr.download(self.entry, self.base / 'downloads')
            self.assertEqual(opened.call_count, 3)
        self.assertEqual(list((self.base / 'downloads').iterdir()), [])

    def test_client_rejects_local_and_http_urls(self):
        for url in ['file:///tmp/runtime.zip', 'http://example.invalid/a', 'https://u:p@example.invalid/a']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                sr.validate_entry(dict(self.entry, urls=[url]))
        with self.assertRaises(ValueError):
            sr._HTTPSRedirect().redirect_request(None, None, 302, '', {}, 'http://example.invalid')

    def test_zip_bad_paths_and_links(self):
        for name in ['../escape', '/absolute', 'C:/bad', 'a\\b', 'a/../../bad', 'a/CON.txt', 'a./b', 'a//b']:
            with self.subTest(name=name):
                with zipfile.ZipFile(self.archive, 'w') as z:
                    z.writestr(name, b'bad')
                with self.assertRaises(ValueError):
                    sr.safe_extract(self.archive, self.base / 'out')
                self.assertFalse((self.base / 'out').exists())
        with zipfile.ZipFile(self.archive, 'w') as z:
            info = zipfile.ZipInfo('link')
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(info, '../outside')
        with self.assertRaises(ValueError):
            sr.safe_extract(self.archive, self.base / 'out')

    def test_zip_duplicate_and_expansion_limit(self):
        with zipfile.ZipFile(self.archive, 'w') as z:
            z.writestr('A', b'x')
            z.writestr('a', b'x')
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            sr.safe_extract(self.archive, self.base / 'out')
        self.bundle()
        with patch.object(sr, 'MAX_EXPANDED', 1), self.assertRaisesRegex(ValueError, 'expansion'):
            sr.safe_extract(self.archive, self.base / 'out')
        with patch.object(sr, 'MAX_FILES', 1), self.assertRaisesRegex(ValueError, 'entries'):
            sr.safe_extract(self.archive, self.base / 'out')

    def test_tar_links_special_and_traversal(self):
        for kind, name in [(tarfile.SYMTYPE, 'link'), (tarfile.LNKTYPE, 'hardlink'), (tarfile.FIFOTYPE, 'fifo'), (tarfile.REGTYPE, '../escape')]:
            archive = self.base / 'bad.tar'
            with tarfile.open(archive, 'w') as tar:
                info = tarfile.TarInfo(name)
                info.type = kind
                info.linkname = '../outside'
                tar.addfile(info)
            with self.assertRaises(ValueError):
                sr.safe_extract(archive, self.base / 'out')

    @unittest.skipIf(os.name == 'nt', 'POSIX lock test')
    def test_cache_lock_wait_is_bounded(self):
        import fcntl
        with patch.object(fcntl, 'flock', side_effect=BlockingIOError), patch.object(sr.time, 'monotonic', side_effect=[0, 31]):
            with self.assertRaisesRegex(TimeoutError, '30 seconds'):
                with sr._cache_lock(self.base / 'locked'):
                    self.fail('must not acquire')

    def test_download_global_budget(self):
        with patch.object(sr.time, 'monotonic', side_effect=[0, 901]):
            with self.assertRaisesRegex(TimeoutError, '900-second'):
                sr.download(self.entry, self.base / 'downloads')

    def test_low_disk_rejects_extract_and_download_before_writing(self):
        from types import SimpleNamespace
        with patch.object(sr.shutil, 'disk_usage', return_value=SimpleNamespace(free=1)):
            with self.assertRaisesRegex(OSError, 'Insufficient free disk'):
                sr.safe_extract(self.archive, self.base / 'out')
            self.assertFalse((self.base / 'out').exists())
            with patch.object(sr.urllib.request.OpenerDirector, 'open', side_effect=AssertionError('no network')):
                with self.assertRaisesRegex(OSError, 'Insufficient free disk'):
                    sr.download(self.entry, self.base / 'downloads')
            archive = self.base / 'disk.tar'
            with tarfile.open(archive, 'w') as tar:
                info = tarfile.TarInfo('file')
                info.size = 1
                tar.addfile(info, io.BytesIO(b'x'))
            with self.assertRaisesRegex(OSError, 'Insufficient free disk'):
                sr.safe_extract(archive, self.base / 'out')

    def test_windows_requires_base_and_venv_pythonw(self):
        runtime = self.base / 'windows'
        (runtime / 'python').mkdir(parents=True)
        (runtime / 'tools').mkdir()
        (runtime / 'wheelhouse').mkdir()
        for name in ['python/python.exe', 'tools/ffmpeg.exe', 'tools/ffprobe.exe', 'wheelhouse/tzdata-2025.2-py3-none-any.whl']:
            (runtime / name).write_text('fixture')
        with self.assertRaisesRegex(ValueError, 'pythonw'):
            sr.validate_layout(runtime, 'windows-x64')
        (runtime / 'python/pythonw.exe').write_text('fixture')
        sr.validate_layout(runtime, 'windows-x64')
        with patch.object(builder.subprocess, 'run'), self.assertRaisesRegex(ValueError, 'Scripts/pythonw.exe'):
            builder._validate_native(self.root, runtime, 'windows-x64', {}, self.base / 'venv')

    def test_partial_persists_after_network_failure_then_resumes(self):
        cache = self.base / 'downloads'
        data = self.archive.read_bytes()
        first = self.response(data[:20])
        first.headers = {'ETag': '"persist"'}
        with patch.object(sr.urllib.request.OpenerDirector, 'open', side_effect=[first, OSError('offline'), OSError('offline')]), patch.object(sr.time, 'sleep'):
            with self.assertRaises(RuntimeError):
                sr.download(self.entry, cache)
        self.assertEqual((cache / (self.entry['sha256'] + '.part')).read_bytes(), data[:20])
        resumed = self.response(data[20:])
        resumed.status = 206
        resumed.headers = {'Content-Range': 'bytes 20-%d/%d' % (len(data)-1, len(data)), 'ETag': '"persist"'}
        with patch.object(sr.urllib.request.OpenerDirector, 'open', return_value=resumed):
            self.assertEqual(sr.download(self.entry, cache).read_bytes(), data)

    def test_tar_regular_executable(self):
        archive = self.base / 'good.tar.gz'
        with tarfile.open(archive, 'w:gz') as tar:
            info = tarfile.TarInfo('python/bin/python3')
            info.size = 2
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(b'ok'))
        sr.safe_extract(archive, self.base / 'out')
        self.assertEqual((self.base / 'out/python/bin/python3').read_bytes(), b'ok')
        if os.name != 'nt':
            self.assertTrue((self.base / 'out/python/bin/python3').stat().st_mode & 0o111)

    def test_corrupt_archive_cleanup(self):
        self.archive.write_bytes(b'not an archive')
        with self.assertRaises(tarfile.ReadError):
            sr.safe_extract(self.archive, self.base / 'out')
        self.assertFalse((self.base / 'out').exists())

    def test_cache_must_be_outside_repo(self):
        with patch.object(sr.platform, 'system', return_value='Linux'), patch.dict(os.environ, {'XDG_CACHE_HOME': str(self.root)}):
            if os.name != 'nt':
                with self.assertRaises(ValueError):
                    sr.cache_root(self.root)

    def test_install_offline_and_immutable(self):
        runtime = self.prepare()
        with patch.object(sr, 'prepare_runtime', return_value=runtime), patch.object(sr.subprocess, 'run') as run:
            sr.install_wheels(self.root, self.base / 'venv/bin/python', runtime)
            self.assertEqual(run.call_args.kwargs['timeout'], 900)
            args = run.call_args.args[0]
            self.assertEqual(args[args.index('-X') + 1], 'utf8')
            self.assertIn('--no-index', args)
            self.assertIn('--only-binary=:all:', args)
            self.assertIn('tzdata==2025.2', args)
            with self.assertRaises(ValueError):
                sr.install_wheels(self.root, runtime / 'python/bin/python3', runtime)

    def test_build_input_pinning_and_file_uri(self):
        entry = {'path': self.archive.as_uri(), 'sha256': sr.sha256(self.archive), 'bytes': self.archive.stat().st_size, 'version': 'fixture'}
        self.assertEqual(builder.local_input(entry, self.base), self.archive)
        with self.assertRaises(ValueError):
            builder.local_input(dict(entry, sha256='0' * 64), self.base)
        with self.assertRaises(ValueError):
            builder.local_input(dict(entry, path='https://example.invalid/a'), self.base)

    def test_builder_refuses_cross_platform(self):
        with patch.object(sr, 'platform_key', return_value='macos-arm64'), self.assertRaisesRegex(ValueError, 'target OS'):
            builder.build(self.root, self.base / 'missing.json', 'windows-x64', self.base / 'output')

    def test_requirements_forbid_offline_bypass(self):
        for requirement in ['https://example.invalid/a.whl', 'pkg @ file:///tmp/a.whl', '-e .', '--extra-index-url https://example.invalid']:
            (self.root / 'requirements.txt').write_text(requirement)
            with self.assertRaises(ValueError):
                sr.validate_requirements(self.root / 'requirements.txt')

    def test_build_archive_and_metadata_with_stubbed_native_execution(self):
        # Packaging integration only; supplied binaries are fixtures, never executed.
        python_archive = self.base / 'python.zip'
        with zipfile.ZipFile(python_archive, 'w') as z:
            z.writestr('python/bin/python3', 'fixture')
        tool = self.base / 'tool'
        tool.write_text('fixture')
        wheel = self.base / 'tzdata-1-py3-none-any.whl'
        wheel.write_text('fixture')
        def pin(path):
            return {'path': path.as_uri(), 'version': 'fixture', 'sha256': sr.sha256(path), 'bytes': path.stat().st_size}
        spec = {'version': 'fixture', 'requirementsSha256': sr.sha256(self.root / 'requirements.txt'),
                'python': pin(python_archive), 'tools': {'ffmpeg': pin(tool), 'ffprobe': pin(tool)}, 'wheels': [pin(wheel)]}
        license_file = self.base / 'LICENSE.txt'
        license_file.write_text('test license')
        spec['licenses'] = [pin(license_file)]
        spec['licensing'] = {'mediaSources': {'test': 'local test fixture'}}
        lock = self.base / 'inputs.json'
        lock.write_text(json.dumps({'schemaVersion': 1, 'platforms': {'macos-arm64': spec}}))
        with patch.object(sr, 'platform_key', return_value='macos-arm64'), patch.object(builder.subprocess, 'run') as run:
            archive = builder.build(self.root, lock, 'macos-arm64', self.base / 'output')
            self.assertEqual(run.call_count, 14)
        record = json.loads(archive.with_suffix('.json').read_text())
        self.assertEqual(record['sha256'], sr.sha256(archive))
        self.assertEqual(record['bytes'], archive.stat().st_size)
        self.assertFalse(record['published'])
        self.assertNotIn('urls', record)
        sr.safe_extract(archive, self.base / 'built')
        sr.validate_layout(self.base / 'built', 'macos-arm64')
        self.assertEqual((self.base / 'built/licenses/LICENSE.txt').read_text(), 'test license')



class NativeOfflineBuildTests(unittest.TestCase):
    """Real pip/venv test with tiny local wheels; wrapper is NOT a standalone release."""
    @unittest.skipUnless(sr.platform_key() == 'macos-arm64' and shutil.which('python3.11'),
                         'Native sample build requires mac arm64 and Python 3.11')
    def test_real_offline_closure_and_target_tag_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / 'source'
            root.mkdir()
            (root / 'requirements.txt').write_text('samplepkg==1.0\ntzdata==2025.2\n')
            # Actual execution delegates to the installed official interpreter only
            # for this fixture; a product build must supply standalone Python.
            python_archive = base / 'python.zip'
            with zipfile.ZipFile(python_archive, 'w') as z:
                info = zipfile.ZipInfo('python/bin/python3')
                info.create_system = 3
                info.external_attr = 0o100755 << 16
                z.writestr(info, '#!/bin/sh\nexec ' + shlex.quote(shutil.which('python3.11')) + ' "$@"\n')
            tool = base / 'tool'
            tool.write_text('#!/bin/sh\nexit 0\n')
            def wheel(name, version, requires='', tag='py3-none-any'):
                path = base / (name + '-' + version + '-' + tag + '.whl')
                dist = name + '-' + version + '.dist-info/'
                with zipfile.ZipFile(path, 'w') as z:
                    z.writestr(name + '/__init__.py', '')
                    z.writestr(dist + 'METADATA', 'Metadata-Version: 2.1\nName: ' + name + '\nVersion: ' + version + '\n' + requires + '\n')
                    z.writestr(dist + 'WHEEL', 'Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: ' + tag + '\n')
                    z.writestr(dist + 'RECORD', '')
                return path
            def pin(path, version):
                return {'path': path.as_uri(), 'version': version, 'sha256': sr.sha256(path), 'bytes': path.stat().st_size}
            package = wheel('samplepkg', '1.0', 'Requires-Dist: sampledep==2.0\n')
            dependency = wheel('sampledep', '2.0')
            tzdata = wheel('tzdata', '2025.2')
            spec = {'version': 'test-only', 'requirementsSha256': sr.sha256(root / 'requirements.txt'),
                    'python': pin(python_archive, '3.11'), 'tools': {'ffmpeg': pin(tool, 'test'), 'ffprobe': pin(tool, 'test')},
                    'wheels': [pin(package, '1.0'), pin(dependency, '2.0'), pin(tzdata, '2025.2')]}
            license_file = base / 'LICENSE.txt'
            license_file.write_text('test fixture license')
            spec['licenses'] = [pin(license_file, 'test')]
            spec['licensing'] = {'mediaSources': {'test': 'local test fixture'}}
            lock = base / 'inputs.json'
            def build():
                lock.write_text(json.dumps({'schemaVersion': 1, 'platforms': {'macos-arm64': spec}}))
                return builder.build(root, lock, 'macos-arm64', base / 'output')
            archive = build()
            self.assertLess(archive.stat().st_size, 20000)
            sr.safe_extract(archive, base / 'extracted')
            sr.validate_layout(base / 'extracted', 'macos-arm64')
            # Remove a transitive dependency: real pip must fail offline.
            spec['wheels'] = [pin(package, '1.0'), pin(tzdata, '2025.2')]
            with self.assertRaises(subprocess.CalledProcessError):
                build()
            # Even an unused wheel with Windows-only tags must fail on macOS.
            incompatible = wheel('unused', '1.0', tag='cp311-cp311-win_amd64')
            spec['wheels'] += [pin(dependency, '2.0'), pin(incompatible, '1.0')]
            with self.assertRaises(subprocess.CalledProcessError):
                build()


if __name__ == '__main__':
    unittest.main()
