import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from app.updates import read_state, write_state
from app.versioning import VersionError

spec = importlib.util.spec_from_file_location('worker', Path(__file__).parents[1] / 'scripts/update_workbench.py')
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.state = self.root / 'workspace/system-update/job.json'
        self.install_lock = Mock()
        self.install_lock.acquire.return_value = True
        self.addCleanup(patch.stopall)
        patch.object(worker, 'InstanceLock', return_value=self.install_lock).start()
        patch.object(worker, 'state_dir', return_value=self.root / 'service-state').start()
        write_state(self.state, {'phase': 'starting', 'previous': 'a' * 40,
                                'target': {'tag': 'v0.2.0', 'version': '0.2.0', 'commit': 'b' * 40}})
        self.repo = Mock()
        self.repo.preflight.return_value = 'a' * 40
        self.repo.remote_tags.return_value = {'v0.2.0': {'commit': 'b' * 40}}
        self.repo.git.return_value = ''

    def test_success_only_after_health_verification(self):
        with patch.object(worker, 'Repository', return_value=self.repo), patch.object(worker, 'restart') as restart, patch.object(worker, 'verify_health') as health:
            worker.run(self.root)
            health.assert_called_once_with(self.root, 'b' * 40, '0.2.0')
            self.assertEqual(read_state(self.state)['phase'], 'succeeded')
            restart.assert_called_once()
            self.repo.install.assert_called_once_with('b' * 40)

    def test_dependency_failure_recovers_and_never_succeeds(self):
        self.repo.git.return_value = 'requirements.txt'
        with patch.object(worker, 'Repository', return_value=self.repo), patch.object(worker, 'restart'), patch.object(worker, 'verify_health'), patch.object(worker, 'dependency_preflight'), patch.object(worker.DependencyUpdate, 'prepare', side_effect=VersionError('安装失败')):
            worker.run(self.root)
        self.repo.rollback.assert_called_once_with('b' * 40, 'a' * 40)
        self.assertEqual(read_state(self.state)['phase'], 'failed')
        self.assertTrue(read_state(self.state)['recovered'])

    def test_health_failure_with_changed_checkout_does_not_force_rollback(self):
        self.repo.rollback.side_effect = VersionError('本地改动')
        with patch.object(worker, 'Repository', return_value=self.repo), patch.object(worker, 'restart'), patch.object(worker, 'verify_health', side_effect=VersionError('旧进程')):
            worker.run(self.root)
        result = read_state(self.state)
        self.assertEqual(result['phase'], 'failed')
        self.assertFalse(result['recovered'])
        self.assertIn('本地改动', result['recoveryError'])

    def test_retagged_remote_never_installed(self):
        self.repo.remote_tags.return_value = {'v0.2.0': {'commit': 'c' * 40}}
        with patch.object(worker, 'Repository', return_value=self.repo):
            worker.run(self.root)
        self.repo.install.assert_not_called()
        self.assertEqual(read_state(self.state)['phase'], 'failed')

    def test_health_rejects_old_process(self):
        import io
        with patch.object(worker, 'urlopen', return_value=io.BytesIO(b'{"status":"ok","runningVersion":{"commit":"old","version":"0.2.0"}}')), patch.object(worker.time, 'monotonic', side_effect=[0, 1, 61]), patch.object(worker.time, 'sleep'):
            with self.assertRaisesRegex(VersionError, '未能验证'):
                worker.verify_health(self.root, 'new', '0.2.0')


class DependencyTests(WorkerTests):
    def setUp(self):
        super().setUp()
        self.repo.git.return_value = 'requirements.txt'
        (self.root / '.venv/bin').mkdir(parents=True)
        (self.root / '.venv/bin/python').write_text('original')
        (self.root / 'requirements.txt').write_text('tzdata==2025.2\n')

    # WorkerTests scenarios expect no dependency change unless explicitly set.
    def test_success_only_after_health_verification(self):
        self.repo.git.return_value = ''
        super().test_success_only_after_health_verification()

    def test_health_failure_with_changed_checkout_does_not_force_rollback(self):
        self.repo.git.return_value = ''
        super().test_health_failure_with_changed_checkout_does_not_force_rollback()

    def run_transaction(self, *, failure=None, health_failure=False, rollback_failure=False):
        events = []
        def command(args, root, timeout):
            args = list(map(str, args))
            if 'venv' in args:
                location = Path(args[-1])
                events.append('create-final' if location == self.root / '.venv' else 'create-stage')
                if failure == 'interrupt-create' and location == self.root / '.venv':
                    raise KeyboardInterrupt()
                if failure == 'create' and location == self.root / '.venv':
                    raise VersionError('创建失败')
                (location / 'bin').mkdir(parents=True, exist_ok=True)
                (location / 'bin/python').write_text('new')
            elif '-c' in args:
                Path(args[-1]).write_text('null')
            elif 'download' in args:
                events.append('download')
                if failure == 'download':
                    raise VersionError('下载失败')
                wheel_dir = Path(args[args.index('--dest') + 1])
                (wheel_dir / 'tzdata-2025.2-py2.py3-none-any.whl').touch()
            elif 'install' in args:
                final = args[0] == str(self.root / '.venv/bin/python')
                events.append('install-final' if final else 'install-stage')
                if final and failure == 'install':
                    raise VersionError('安装失败')
            elif args[-1] == 'stop':
                events.append('stop')
                if failure == 'stop' or (failure == 'restore-stop' and events.count('stop') > 1):
                    raise VersionError('停止失败')
        def health(root, commit, *args):
            events.append('health-' + commit[0])
            if commit.startswith('b') and (health_failure or failure == 'restore-stop'):
                raise VersionError('健康检查失败')
            if commit.startswith('a') and failure == 'old-health':
                raise VersionError('旧版本仍不健康')
        def restart(root):
            events.append('restart')
            if failure in ('restart', 'old-health') and events.count('restart') == 1:
                raise VersionError('重启失败')
        if rollback_failure:
            self.repo.rollback.side_effect = VersionError('本地改动')
        with patch.object(worker, 'Repository', return_value=self.repo), \
             patch.object(worker, 'dependency_preflight', return_value=Path('/external/python3.12')), \
             patch.object(worker, 'command', side_effect=command), \
             patch.object(worker, 'restart', side_effect=restart), \
             patch.object(worker, 'verify_health', side_effect=health):
            worker.run(self.root)
        return read_state(self.state), events

    def test_transaction_order_and_final_path(self):
        result, events = self.run_transaction()
        self.assertEqual(result['phase'], 'succeeded')
        self.assertEqual(events, ['create-stage', 'download', 'install-stage', 'stop',
                                  'create-final', 'install-final', 'restart', 'health-b'])
        backup = Path(result['dependencyBackup'])
        self.assertTrue(backup.is_relative_to(self.root / 'workspace'))
        self.assertEqual((backup / 'bin/python').read_text(), 'original')
        self.assertEqual((self.root / '.venv/bin/python').read_text(), 'new')
        self.assertFalse((self.root / '.venv-update').exists())

    def test_failures_restore_original_without_pip_retry(self):
        for failure in ('download', 'stop', 'create', 'install', 'restart', 'old-health'):
            with self.subTest(failure=failure):
                # Each transaction needs its own starting job and original venv.
                write_state(self.state, {'phase': 'starting', 'previous': 'a' * 40,
                    'target': {'tag': 'v0.2.0', 'version': '0.2.0', 'commit': 'b' * 40}})
                result, events = self.run_transaction(failure=failure)
                self.assertEqual(result['phase'], 'failed')
                self.assertEqual(result['recovered'], failure != 'old-health')
                self.assertEqual((self.root / '.venv/bin/python').read_text(), 'original')
                self.assertLessEqual(events.count('install-final'), 1)
                if failure == 'download':
                    self.assertNotIn('stop', events)

    def test_bad_target_health_restores_original(self):
        result, events = self.run_transaction(health_failure=True)
        self.assertTrue(result['recovered'])
        self.assertEqual(events[-3:], ['stop', 'restart', 'health-a'])
        self.assertEqual((self.root / '.venv/bin/python').read_text(), 'original')

    def test_failed_recovery_stop_preserves_backup_and_does_not_claim_recovery(self):
        result, events = self.run_transaction(failure='restore-stop')
        self.assertFalse(result['recovered'])
        self.assertTrue(Path(result['dependencyBackup']).is_dir())
        self.repo.rollback.assert_not_called()
        self.assertNotIn('health-a', events)

    def test_rollback_refusal_never_claims_recovery(self):
        result, events = self.run_transaction(health_failure=True, rollback_failure=True)
        self.assertFalse(result['recovered'])
        self.assertEqual((self.root / '.venv/bin/python').read_text(), 'original')
        self.assertNotIn('health-a', events)

    def test_windows_and_old_python_reject_before_checkout(self):
        for platform, version in [('win32', (3, 12)), ('darwin', (3, 9))]:
            with self.subTest(platform=platform):
                write_state(self.state, {'phase': 'starting', 'previous': 'a' * 40,
                    'target': {'tag': 'v0.2.0', 'version': '0.2.0', 'commit': 'b' * 40}})
                with patch.object(worker, 'Repository', return_value=self.repo), \
                     patch.object(worker.sys, 'platform', platform), \
                     patch.object(worker.sys, 'version_info', version), \
                     patch.object(worker, 'command') as command, patch.object(worker, 'restart') as restart:
                    worker.run(self.root)
                self.repo.install.assert_not_called()
                command.assert_not_called()
                restart.assert_not_called()
                self.assertIn('Agent', read_state(self.state)['error'])
                self.assertFalse(read_state(self.state)['recovered'])

    def test_windows_unchanged_dependencies_still_update(self):
        self.repo.git.return_value = 'app/main.py'
        with patch.object(worker.sys, 'platform', 'win32'):
            WorkerTests.test_success_only_after_health_verification(self)

    def test_manifest_and_recursive_constraint_changes(self):
        (self.root / 'requirements.txt').write_text('-r deps/prod.txt\n')
        (self.root / 'deps').mkdir()
        (self.root / 'deps/prod.txt').write_text('-c pins.txt\n')
        (self.root / 'deps/pins.txt').write_text('tzdata==2025.2\n')
        for name in ('requirements.txt', 'deps/prod.txt', 'deps/pins.txt', 'distribution/source-runtime.json'):
            self.assertTrue(worker.dependencies_changed(self.root, name), name)
        self.assertFalse(worker.dependencies_changed(self.root, 'app/main.py'))

    def test_binary_only_bounded_offline_install(self):
        tx = worker.DependencyUpdate(self.root, Path('/external/python'))
        tx.wheels.mkdir()
        wheel = tx.wheels / 'tzdata-2025.2-py2.py3-none-any.whl'
        wheel.touch()
        with patch.object(worker, 'command') as command:
            tx.install(self.root / '.venv/bin/python')
        args, root, timeout = command.call_args_list[0].args
        self.assertIn('--only-binary=:all:', args)
        self.assertIn('--no-index', args)
        self.assertIn(wheel, args)
        self.assertNotIn('-r', args)
        self.assertEqual(timeout, 600)

    def test_runtime_bundle_integration_is_bounded(self):
        tx = worker.DependencyUpdate(self.root, Path('/external/python'))
        runtime = self.root / 'cached-runtime'
        def command(args, root, timeout):
            if '-c' in args:
                self.assertIn('prepare_runtime(root)', args[args.index('-c') + 1])
                self.assertIn('install_wheels(root,Path(sys.executable),runtime)', args[args.index('-c') + 1])
                self.assertEqual(timeout, 900)
                Path(args[-1]).write_text(__import__('json').dumps(str(runtime)))
            if 'download' in args:
                self.assertIn('--no-index', args)
                self.assertIn(str(runtime / 'wheelhouse'), args)
                (tx.wheels / 'tzdata-2025.2-py2.py3-none-any.whl').touch()
        with patch.object(worker, 'command', side_effect=command):
            tx.prepare()

    def test_timeout_kills_installer_process_group(self):
        process = Mock(pid=12345)
        process.wait.side_effect = [worker.subprocess.TimeoutExpired('pip', 1), 0]
        context = Mock()
        context.__enter__ = Mock(return_value=process)
        context.__exit__ = Mock(return_value=False)
        with patch.object(worker.subprocess, 'Popen', return_value=context), \
             patch.object(worker.os, 'killpg', create=True) as killpg:
            with self.assertRaises(VersionError):
                worker.command(['python', 'installer'], self.root, 1)
        killpg.assert_called_once_with(12345, worker.signal.SIGKILL)

    def test_real_wheel_console_script_uses_final_venv_path(self):
        import shutil
        import subprocess
        import zipfile
        base = shutil.which('python3.11')
        if not base or worker.sys.platform != 'darwin':
            self.skipTest('Requires local macOS Python 3.11; no downloads')
        tx = worker.DependencyUpdate(self.root, Path(base))
        tx.wheels.mkdir()
        wheel = tx.wheels / 'update_probe-1.0-py3-none-any.whl'
        with zipfile.ZipFile(wheel, 'w') as archive:
            archive.writestr('update_probe.py', 'import sys\ndef main():\n    print(sys.prefix)\n')
            archive.writestr('update_probe-1.0.dist-info/METADATA',
                             'Metadata-Version: 2.1\nName: update-probe\nVersion: 1.0\n')
            archive.writestr('update_probe-1.0.dist-info/WHEEL',
                             'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
            archive.writestr('update_probe-1.0.dist-info/entry_points.txt',
                             '[console_scripts]\nupdate-probe = update_probe:main\n')
            archive.writestr('update_probe-1.0.dist-info/RECORD', '')
        worker.command([base, '-I', '-m', 'venv', tx.stage], self.root, 120)
        tx.install(tx.python)
        with patch.object(tx, 'stop'):
            tx.activate()
            output = subprocess.check_output([str(self.root / '.venv/bin/update-probe')], text=True, timeout=10)
            self.assertEqual(output.strip(), str(self.root / '.venv'))
            self.assertEqual((tx.backup / 'bin/python').read_text(), 'original')
            tx.restore()
        self.assertEqual((self.root / '.venv/bin/python').read_text(), 'original')

    def test_backup_rename_failure_leaves_original_environment(self):
        original_rename = Path.rename
        def rename(path, target):
            if path == self.root / '.venv':
                raise OSError('backup rename denied')
            return original_rename(path, target)
        with patch.object(Path, 'rename', rename):
            result, events = self.run_transaction()
        self.assertTrue(result['recovered'])
        self.assertNotIn('create-final', events)
        self.assertEqual((self.root / '.venv/bin/python').read_text(), 'original')

    def test_missing_backup_does_not_remove_live_environment(self):
        tx = worker.DependencyUpdate(self.root, Path('/external/python'))
        tx.moved = True
        with patch.object(tx, 'stop'):
            with self.assertRaisesRegex(VersionError, '备份丢失'):
                tx.restore()
        self.assertEqual((self.root / '.venv/bin/python').read_text(), 'original')

    def test_python39_unchanged_dependencies_still_update(self):
        self.repo.git.return_value = 'app/main.py'
        with patch.object(worker.sys, 'version_info', (3, 9)):
            WorkerTests.test_success_only_after_health_verification(self)


    def test_busy_install_lock_prevents_checkout_and_service_changes(self):
        from scripts.service import InstanceLock
        held = InstanceLock(self.root / 'service-state/install.lock')
        self.assertTrue(held.acquire())
        try:
            with patch.object(worker, 'InstanceLock', InstanceLock), \
                 patch.object(worker, 'Repository', return_value=self.repo), \
                 patch.object(worker, 'command') as command, patch.object(worker, 'restart') as restart:
                worker.run(self.root)
            self.repo.install.assert_not_called()
            self.repo.preflight.assert_not_called()
            command.assert_not_called()
            restart.assert_not_called()
            self.assertIn('安装或更新', read_state(self.state)['error'])
        finally:
            held.release()
        worker_lock = worker.FileLock(self.state.parent / 'worker.lock')
        self.assertTrue(worker_lock.acquire())
        worker_lock.release()

    def test_shared_lock_held_through_checkout_and_verified_recovery(self):
        from scripts.service import InstanceLock
        self.repo.git.return_value = ''
        observed = []
        def locked(label):
            probe = InstanceLock(self.root / 'service-state/install.lock')
            acquired = probe.acquire()
            probe.release()
            self.assertFalse(acquired, label)
            observed.append(label)
        self.repo.install.side_effect = lambda *args: locked('checkout')
        self.repo.rollback.side_effect = lambda *args: locked('rollback')
        def health(root, commit, *args):
            locked('health-' + commit[0])
            if commit.startswith('b'):
                raise VersionError('目标不健康')
        with patch.object(worker, 'InstanceLock', InstanceLock), \
             patch.object(worker, 'Repository', return_value=self.repo), \
             patch.object(worker, 'restart', side_effect=lambda root: locked('restart')), \
             patch.object(worker, 'verify_health', side_effect=health):
            worker.run(self.root)
        self.assertTrue(read_state(self.state)['recovered'])
        self.assertEqual(observed, ['checkout', 'restart', 'health-b', 'rollback', 'restart', 'health-a'])
        probe = InstanceLock(self.root / 'service-state/install.lock')
        self.assertTrue(probe.acquire())
        probe.release()
        self.assertFalse((self.state.parent / 'transaction.json').exists())

    def test_interrupted_environment_replacement_blocks_new_job(self):
        with self.assertRaises(KeyboardInterrupt):
            self.run_transaction(failure='interrupt-create')
        marker = self.state.parent / 'transaction.json'
        original_record = marker.read_bytes()
        record = read_state(marker)
        self.assertEqual(record['step'], 'creating-final-environment')
        self.assertEqual(record['previous'], 'a' * 40)
        self.assertEqual(record['target']['commit'], 'b' * 40)
        self.assertEqual((Path(record['backup']) / 'bin/python').read_text(), 'original')
        self.install_lock.release.assert_called()
        # UI may replace job.json entirely. The independent marker must survive.
        write_state(self.state, {'phase': 'starting', 'previous': 'b' * 40,
                                'target': {'tag': 'v0.3.0', 'commit': 'c' * 40}})
        self.repo.reset_mock()
        with patch.object(worker, 'Repository', return_value=self.repo), \
             patch.object(worker, 'command') as command, patch.object(worker, 'restart') as restart:
            worker.run(self.root)
        self.repo.install.assert_not_called()
        command.assert_not_called()
        restart.assert_not_called()
        self.assertEqual(marker.read_bytes(), original_record)
        result = read_state(self.state)
        self.assertTrue(result['needsManualRecovery'])
        self.assertFalse(result['recovered'])
        self.assertIn('Agent', result['error'])

    def test_unreadable_marker_blocks_even_nonstarting_job(self):
        marker = self.state.parent / 'transaction.json'
        marker.write_text('{broken')
        write_state(self.state, {'phase': 'dependencies'})
        with patch.object(worker, 'Repository', return_value=self.repo):
            worker.run(self.root)
        self.repo.install.assert_not_called()
        self.assertTrue(read_state(self.state)['needsManualRecovery'])
        self.assertEqual(marker.read_text(), '{broken')

    def test_marker_precedes_checkout_and_clears_only_after_health(self):
        self.repo.git.return_value = ''
        marker = self.state.parent / 'transaction.json'
        def checkout(*args):
            self.assertEqual(read_state(marker)['step'], 'checking-out-target')
        self.repo.install.side_effect = checkout
        def health(*args):
            self.assertTrue(marker.exists())
        with patch.object(worker, 'Repository', return_value=self.repo), \
             patch.object(worker, 'restart'), patch.object(worker, 'verify_health', side_effect=health):
            worker.run(self.root)
        self.assertEqual(read_state(self.state)['phase'], 'succeeded')
        self.assertFalse(marker.exists())
        self.install_lock.release.assert_called_once()

    def test_failed_recovery_retains_marker(self):
        result, events = self.run_transaction(failure='old-health')
        self.assertFalse(result['recovered'])
        self.assertTrue(result['needsManualRecovery'])
        self.assertTrue((self.state.parent / 'transaction.json').exists())
        self.assertIn('Agent', result['recoveryInstruction'])

    def test_health_request_ignores_loopback_proxy(self):
        import io
        opener = Mock()
        opener.open.return_value = io.BytesIO(b'ok')
        with patch.dict(worker.os.environ, {'http_proxy': 'http://127.0.0.1:1', 'no_proxy': ''}), \
             patch.object(worker, 'build_opener', return_value=opener) as build:
            with worker.urlopen('http://127.0.0.1:18427/api/health', timeout=2) as response:
                self.assertEqual(response.read(), b'ok')
        self.assertEqual(build.call_args.args[0].proxies, {})
        opener.open.assert_called_once_with('http://127.0.0.1:18427/api/health', timeout=2)
