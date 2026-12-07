"""Launchers must reject aliases/versions before any environment mutation."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform == 'darwin', 'macOS launcher')
class ServiceInstallTest(unittest.TestCase):
    def run_install(self, fail=False, existing=True, args=(), bootstrap=None):
        with tempfile.TemporaryDirectory(prefix='工作台 install ') as temp:
            root = Path(temp)
            shutil.copyfile(Path(__file__).resolve().parents[1] / 'install.sh', root / 'install.sh')
            (root / '.env').write_text('KEEP=1')
            (root / 'scripts').mkdir()
            shutil.copyfile(Path(__file__).resolve().parents[1] / 'scripts/source-runtime.sh', root / 'scripts/source-runtime.sh')
            if bootstrap is not None:
                (root / 'scripts/source-runtime.sh').write_text(bootstrap)
            (root / 'distribution').mkdir()
            (root / 'distribution/source-runtime.json').write_text('{"schemaVersion":1,"platforms":{}}')
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            python = bin_dir / 'python3.12'
            python.write_text('#!' + sys.executable + '''
import os,pathlib,sys
root=pathlib.Path.cwd()
with (root/'calls').open('a') as f: f.write(' '.join(sys.argv[1:])+'\\n')
if '-c' in sys.argv and os.environ.get('FAIL_PROBE'): sys.exit(1)
''')
            python.chmod(0o755)
            if existing:
                (root / '.venv/bin').mkdir(parents=True)
                if existing != 'broken':
                    (root / '.venv/bin/python').symlink_to(python)
            env = dict(os.environ, PATH=str(bin_dir) + ':/usr/bin:/bin')
            if fail:
                env['FAIL_PROBE'] = '1'
            result = subprocess.run(['/bin/bash', str(root / 'install.sh'), *args], env=env,
                                    capture_output=True, text=True)
            return result, (root / 'calls').read_text() if (root / 'calls').exists() else '', (root / '.env').read_text()

    def test_supported_existing_environment_is_reused(self):
        result, calls, config = self.run_install(args=['--resume'])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(config, 'KEEP=1')
        self.assertIn('scripts/source_install.py --resume', calls)
        self.assertNotIn('-m venv', calls)
        self.assertNotIn('-m pip', calls)

    def test_invalid_existing_environment_is_preserved(self):
        result, calls, config = self.run_install(fail=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('已保留', result.stderr)
        self.assertNotIn('source_install.py', calls)
        self.assertEqual(config, 'KEEP=1')

    def test_fresh_install_selects_supported_minor(self):
        result, calls, _ = self.run_install(existing=False, args=['--register-only'])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('scripts/source_install.py --register-only', calls)

    def test_published_bootstrap_precedes_system_python(self):
        result, calls, _ = self.run_install(existing=False, bootstrap='#!/bin/bash\nprintf "%s\\n" "$PWD/bin/python3.12"\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('scripts/source_install.py', calls)
        self.assertNotIn('-c ', calls, 'published bootstrap must run before probing system Python')

    def test_published_bootstrap_failure_never_falls_back(self):
        result, calls, _ = self.run_install(existing=False, bootstrap='#!/bin/bash\necho invalid-bundle >&2\nexit 1\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, '')
        self.assertIn('invalid-bundle', result.stderr)

    def test_broken_venv_directory_is_preserved(self):
        result, calls, _ = self.run_install(existing='broken')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('已保留', result.stderr)
        self.assertEqual(calls, '')
