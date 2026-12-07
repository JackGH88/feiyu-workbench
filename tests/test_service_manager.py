import importlib.util
import io
import json
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('workbench_service', Path(__file__).resolve().parents[1] / 'scripts/service.py')
service = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(service)


class ServiceManagerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='工作台 space ')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_lock_excludes_second_instance_and_releases(self):
        path = self.root / 'instance.lock'
        first = service.InstanceLock(path)
        self.assertTrue(first.acquire())
        second = service.InstanceLock(path)
        self.assertFalse(second.acquire())
        first.release()
        self.assertTrue(second.acquire())
        second.release()

    def test_registration_refuses_other_project(self):
        with self.assertRaisesRegex(RuntimeError, '其他目录'):
            service.check_owner('/another/workbench', self.root)
        service.check_owner(str(self.root), self.root)

    def test_relocation_requires_explicit_flag_and_missing_old_directory(self):
        with self.assertRaises(RuntimeError):
            service.check_owner(str(self.root), self.root / 'new', relocate=True)
        service.check_owner(str(self.root / 'missing'), self.root, relocate=True)

    def test_mac_config_preserves_paths_and_restarts(self):
        doc = plistlib.loads(service.mac_plist(self.root, self.root / 'logs', 'test.workbench'))
        self.assertEqual(doc['WorkingDirectory'], str(self.root))
        self.assertEqual(doc['ProgramArguments'][0], str(self.root / '.venv/bin/python'))
        self.assertTrue(doc['RunAtLoad'])
        self.assertTrue(doc['KeepAlive'])
        self.assertGreaterEqual(doc['ThrottleInterval'], 10)

    def test_windows_config_is_offline_battery_safe_and_interactive(self):
        import xml.etree.ElementTree as ET
        doc = ET.fromstring(service.windows_xml(self.root, 'S-1-5-21-test'))
        ns = {'t': 'http://schemas.microsoft.com/windows/2004/02/mit/task'}
        def value(name):
            return doc.find('.//t:' + name, ns).text
        self.assertEqual(value('LogonType'), 'InteractiveToken')
        self.assertEqual(value('MultipleInstancesPolicy'), 'IgnoreNew')
        self.assertEqual(value('RunOnlyIfNetworkAvailable'), 'false')
        self.assertEqual(value('StopIfGoingOnBatteries'), 'false')
        self.assertEqual(value('DisallowStartIfOnBatteries'), 'false')
        self.assertEqual(value('ExecutionTimeLimit'), 'PT0S')
        self.assertEqual(value('Interval'), 'PT1M')
        self.assertEqual(value('Command'), str(self.root / '.venv/Scripts/pythonw.exe'))
        self.assertEqual(json.loads(value('Description'))['project'], str(self.root))

    def test_pause_only_applies_to_same_login(self):
        path = self.root / 'pause.json'
        service.write_json(path, {'session': 'login-A'})
        self.assertTrue(service.is_paused(path, 'login-A'))
        self.assertFalse(service.is_paused(path, 'login-B'))

    def test_port_conflict_does_not_stop_any_process(self):
        with patch.object(service.socket, 'socket') as sock:
            sock.return_value.__enter__.return_value.bind.side_effect = OSError('occupied')
            with self.assertRaisesRegex(RuntimeError, '18427'):
                service.check_port(18427)

    def test_port_probe_allows_recently_closed_connections(self):
        with patch.object(service.sys, 'platform', 'darwin'), patch.object(service.socket, 'socket') as sock:
            service.check_port(18427)
            sock.return_value.__enter__.return_value.setsockopt.assert_called_with(
                service.socket.SOL_SOCKET, service.socket.SO_REUSEADDR, 1)

    @unittest.skipUnless(service.sys.platform == 'darwin', 'macOS adapter')
    def test_mac_disabled_status_supports_current_and_legacy_launchctl(self):
        adapter = service.MacService(self.root)
        for value in ('disabled', 'true'):
            result = type('Result', (), {'stdout': f'"{service.LABEL}" => {value}\n'})()
            with patch.object(service, 'command', return_value=result):
                self.assertFalse(adapter.enabled())

    @unittest.skipUnless(service.sys.platform == 'darwin', 'macOS adapter')
    def test_legacy_listener_in_other_directory_is_never_killed(self):
        adapter = service.MacService(self.root)
        results = [type('R', (), {'stdout': '123\n'})(),
                   type('R', (), {'stdout': 'p123\nn/another/project\n'})()]
        with patch.object(service, 'command', side_effect=results), \
             patch.object(service.os, 'kill') as kill:
            with self.assertRaisesRegex(RuntimeError, '其他'):
                adapter.stop_legacy_listener()
            kill.assert_not_called()

    def test_windows_stop_waits_for_managed_shutdown_and_preserves_pause(self):
        adapter = service.WindowsService(self.root)
        adapter.state = self.root / 'state'
        with patch.object(service, 'login_session', return_value='login-A'), \
             patch.object(service, 'runtime_locked', side_effect=[True, False, False]), \
             patch.object(service.time, 'sleep'):
            adapter.stop()
        self.assertTrue(service.is_paused(adapter.state / 'pause.json', 'login-A'))

    def test_windows_disabled_start_does_not_remove_pause(self):
        adapter = service.WindowsService(self.root)
        adapter.state = self.root / 'state'
        service.write_json(adapter.state / 'pause.json', {'session': 'login-A'})
        with patch.object(adapter, 'enabled', return_value=False), \
             patch.object(adapter, 'invoke') as invoke:
            with self.assertRaises(RuntimeError):
                adapter.start()
            invoke.assert_not_called()
        self.assertTrue(service.is_paused(adapter.state / 'pause.json', 'login-A'))

    def test_status_does_not_claim_foreign_http_server_is_managed(self):
        with patch.object(service, 'page_accessible', return_value=True):
            result = service.runtime_status(self.root / 'state', 18427)
        self.assertFalse(result['running'])
        self.assertTrue(result['pageAccessible'])


class ForcedRestartTest(unittest.TestCase):
    def setUp(self):
        ServiceManagerTest.setUp(self)
        from types import SimpleNamespace
        self.result = lambda stdout='', returncode=0: SimpleNamespace(stdout=stdout, stderr='', returncode=returncode)
        self.adapter = service.MacService(self.root)
        self.adapter.path = self.root / 'agent.plist'
        self.adapter.path.write_bytes(service.mac_plist(self.root, self.root / 'logs'))
        self.argv = [str(self.root / '.venv/bin/python'), str(self.root / 'scripts/service.py'), 'run']
        self.loaded = '\n'.join([
            f'path = {self.adapter.path}', f'program = {self.argv[0]}',
            f'working directory = {self.root}', 'arguments = {', *self.argv, '}', 'pid = 123'])
        self.state = self.root / 'state'
        service.write_json(self.state / 'runtime.json', {'pid': 123, 'project': str(self.root)})
        self.calls = []

    def fake_command(self, args, allow_failure=False):
        self.calls.append(args)
        if args[1:2] == ['print-disabled']:
            return self.result('')
        if args[1:2] == ['print']:
            return self.result(self.loaded)
        if args[0] == 'ps':
            return self.result(' '.join(self.argv))
        if args[0] == 'lsof':
            return self.result(f'p123\nn{self.root}\n' if '-d' in args else '123\n')
        return self.result()

    def force(self):
        with patch.object(service, 'command', side_effect=self.fake_command), \
             patch.object(service, 'state_dir', return_value=self.state), \
             patch.object(service, 'runtime_locked', return_value=True):
            self.adapter.restart_forced()

    def test_force_keeps_registration_and_only_kickstarts_owned_job(self):
        original = self.adapter.path.read_bytes()
        self.force()
        self.assertEqual(self.adapter.path.read_bytes(), original)
        self.assertEqual(self.calls[-1], ['launchctl', 'kickstart', '-k', self.adapter.target])
        self.assertFalse(any(c[1] in ('bootout', 'bootstrap', 'enable') for c in self.calls))

    def test_force_rejects_missing_disabled_foreign_and_legacy_registration(self):
        for mode in ('missing', 'disabled', 'foreign', 'legacy'):
            with self.subTest(mode=mode):
                config = plistlib.loads(service.mac_plist(self.root, self.root / 'logs'))
                if mode == 'foreign':
                    config['WorkingDirectory'] = '/other'
                if mode == 'legacy':
                    config['ProgramArguments'] = ['python', '-m', 'uvicorn', 'app.main:app']
                self.adapter.path.write_bytes(plistlib.dumps(config))
                if mode == 'missing':
                    self.adapter.path.unlink()
                with patch.object(self.adapter, 'enabled', return_value=mode != 'disabled'), \
                     patch.object(service, 'command') as cmd:
                    with self.assertRaises(RuntimeError):
                        self.adapter.restart_forced()
                    cmd.assert_not_called()

    def test_force_rejects_loaded_config_mismatch_or_missing_pid(self):
        original = self.loaded
        for loaded in (original.replace(str(self.root), '/foreign'), original.replace('pid = 123', ''),
                       original.replace('\nrun\n', '\nstart\n')):
            self.loaded = loaded
            self.calls.clear()
            with self.assertRaises(RuntimeError):
                self.force()
            self.assertFalse(any('kickstart' in c for c in self.calls))

    def test_force_rejects_unloaded_job(self):
        with patch.object(self.adapter, 'enabled', return_value=True), \
             patch.object(service, 'command', return_value=self.result('not found', 113)) as cmd:
            with self.assertRaises(RuntimeError):
                self.adapter.restart_forced()
            self.assertEqual(cmd.call_count, 1)

    def test_force_rejects_foreign_pid_port_and_stale_runtime(self):
        original = self.fake_command
        for mode in ('cwd', 'command', 'port', 'runtime'):
            with self.subTest(mode=mode):
                self.calls.clear()
                def fake(args, allow_failure=False):
                    if mode == 'cwd' and '-d' in args:
                        return self.result('p123\nn/foreign\n')
                    if mode == 'command' and args[0] == 'ps':
                        return self.result('python foreign.py run')
                    if mode == 'port' and args[0] == 'lsof' and '-d' not in args:
                        return self.result('999\n')
                    return original(args, allow_failure)
                service.write_json(self.state / 'runtime.json', {'pid': 999 if mode == 'runtime' else 123, 'project': str(self.root)})
                with patch.object(service, 'command', side_effect=fake), \
                     patch.object(service, 'state_dir', return_value=self.state), \
                     patch.object(service, 'runtime_locked', return_value=True), \
                     patch.object(service.os, 'kill') as kill:
                    with self.assertRaises(RuntimeError):
                        self.adapter.restart_forced()
                    kill.assert_not_called()
                self.assertFalse(any('kickstart' in c for c in self.calls))

    def test_command_timeout_is_bounded_even_when_failure_allowed(self):
        for allowed in (False, True):
            with patch.object(service.subprocess, 'run', side_effect=service.subprocess.TimeoutExpired(['launchctl'], 10)) as run:
                with self.assertRaisesRegex(RuntimeError, 'launchctl.*超时'):
                    service.command(['launchctl', 'print', 'test'], allowed)
                self.assertGreater(run.call_args.kwargs['timeout'], 0)
                self.assertLessEqual(run.call_args.kwargs['timeout'], 15)

    def test_bootout_has_graceful_timeout_but_probes_and_kickstart_stay_short(self):
        with patch.object(service.subprocess, 'run', return_value=self.result()) as run, \
             patch.object(service, 'runtime_locked', return_value=False):
            self.adapter.stop()
            self.assertEqual([(c.args[0][1], c.kwargs['timeout']) for c in run.call_args_list],
                             [('print', 10), ('bootout', 40)])
            service.command(['launchctl', 'kickstart', '-k', self.adapter.target])
            self.assertEqual(run.call_args.kwargs['timeout'], 10)

    def test_bootout_timeout_reports_40_seconds_and_aborts(self):
        with patch.object(self.adapter, 'loaded', return_value=True), \
             patch.object(service.subprocess, 'run', side_effect=service.subprocess.TimeoutExpired(['launchctl'], 40)) as run, \
             patch.object(service, 'runtime_locked') as locked:
            with self.assertRaisesRegex(RuntimeError, 'bootout.*40 秒'):
                self.adapter.stop()
            self.assertEqual(run.call_args.kwargs['timeout'], 40)
            locked.assert_not_called()

    def test_framework_python_alias_preserves_strict_script_and_run_validation(self):
        framework = '/Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework/Versions/3.9/Resources/Python.app/Contents/MacOS/Python'
        original = self.fake_command
        for tail, accepted in ((f'{self.argv[1]} run', True),
                               (f'{self.root}/foreign.py run', False),
                               (f'{self.argv[1]} stop', False),
                               (f'{self.argv[1]} run --extra', False),
                               (f'{self.root}/foreign.py {self.argv[1]} run', False)):
            with self.subTest(tail=tail):
                self.calls.clear()
                def fake(args, allow_failure=False):
                    if args[0] == 'ps':
                        return self.result(framework + ' ' + tail)
                    return original(args, allow_failure)
                with patch.object(service, 'command', side_effect=fake), \
                     patch.object(service, 'state_dir', return_value=self.state), \
                     patch.object(service, 'runtime_locked', return_value=True):
                    if accepted:
                        self.adapter.restart_forced()
                    else:
                        with self.assertRaises(RuntimeError):
                            self.adapter.restart_forced()
                self.assertEqual(any('kickstart' in c for c in self.calls), accepted)

    def test_restart_dispatch_and_skip_ready(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        for platform in ('darwin', 'win32'):
            for force in (False, True):
                for no_wait in (False, True):
                    with self.subTest(platform=platform, force=force, no_wait=no_wait):
                        adapter = Mock()
                        adapter.owner.return_value = str(service.ROOT)
                        adapter.config.return_value = {'ProgramArguments': ['run']}
                        with patch.object(service.sys, 'platform', platform), \
                             patch.object(service, 'MacService', return_value=adapter), \
                             patch.object(service, 'WindowsService', return_value=adapter), \
                             patch.object(service, 'state_dir', return_value=self.state), \
                             patch.object(service, 'wait_ready') as ready:
                            service.manage(SimpleNamespace(action='restart', relocate=False, force=force, no_wait=no_wait))
                        self.assertEqual(ready.call_count, int(not no_wait))
                        fast = platform == 'darwin' and force
                        self.assertEqual(adapter.restart_forced.call_count, int(fast))
                        self.assertEqual(adapter.stop.call_count, int(not fast))
                        self.assertEqual(adapter.start.call_count, int(not fast))

    def test_restart_flags_rejected_for_other_actions_before_lock(self):
        for action in ('install', 'run', 'start', 'stop', 'status', 'enable', 'disable', 'uninstall'):
            for flag in ('--force', '--no-wait'):
                with patch.object(service.sys, 'argv', ['service.py', action, flag]), \
                     patch.object(service, 'InstanceLock') as lock, \
                     patch.object(service, 'run') as run, \
                     patch.object(service.sys, 'stderr', new_callable=io.StringIO):
                    with self.assertRaises(SystemExit):
                        service.main()
                    lock.assert_not_called()
                    run.assert_not_called()


    def test_failed_stop_never_starts_competing_instance_even_with_no_wait(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        adapter = Mock()
        adapter.owner.return_value = str(service.ROOT)
        adapter.config.return_value = {'ProgramArguments': ['run']}
        adapter.stop.side_effect = RuntimeError('still running')
        with patch.object(service.sys, 'platform', 'darwin'), \
             patch.object(service, 'MacService', return_value=adapter), \
             patch.object(service, 'wait_ready') as ready:
            with self.assertRaisesRegex(RuntimeError, 'still running'):
                service.manage(SimpleNamespace(action='restart', relocate=False, no_wait=True))
        adapter.start.assert_not_called()
        ready.assert_not_called()

    def test_force_failure_never_falls_back_to_stop_start(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        adapter = Mock()
        adapter.owner.return_value = str(service.ROOT)
        adapter.restart_forced.side_effect = RuntimeError('kickstart timeout')
        with patch.object(service.sys, 'platform', 'darwin'), \
             patch.object(service, 'MacService', return_value=adapter), \
             patch.object(service, 'wait_ready') as ready:
            with self.assertRaisesRegex(RuntimeError, 'timeout'):
                service.manage(SimpleNamespace(action='restart', relocate=False, force=True, no_wait=True))
        adapter.stop.assert_not_called()
        adapter.start.assert_not_called()
        ready.assert_not_called()

    def test_runtime_rejects_duplicate_instance_and_shared_port_lock(self):
        for lock_path, expected in ((self.state / 'instance.lock', 0),
                                    (self.state.parent / 'port-18427.lock', 1)):
            lock = service.InstanceLock(lock_path)
            self.assertTrue(lock.acquire())
            try:
                with patch.object(service.sys, 'platform', 'darwin'), \
                     patch.object(service, 'state_dir', return_value=self.state), \
                     patch.object(service, 'check_port') as port:
                    self.assertEqual(service.run(self.root), expected)
                    port.assert_not_called()
            finally:
                lock.release()

    def test_force_without_listener_checks_bind_before_signal(self):
        original = self.fake_command
        def fake(args, allow_failure=False):
            if args[0] == 'lsof' and '-d' not in args:
                return self.result('', 1)
            return original(args, allow_failure)
        with patch.object(service, 'command', side_effect=fake), \
             patch.object(service, 'state_dir', return_value=self.state), \
             patch.object(service, 'runtime_locked', return_value=True), \
             patch.object(service, 'check_port', side_effect=RuntimeError('occupied')) as port:
            with self.assertRaisesRegex(RuntimeError, 'occupied'):
                self.adapter.restart_forced()
            port.assert_called_once_with(service.PORT)
        self.assertFalse(any('kickstart' in c for c in self.calls))


    def test_cli_passes_restart_flags_under_management_lock(self):
        for flags in ([], ['--no-wait'], ['--force', '--no-wait']):
            with patch.object(service.sys, 'argv', ['service.py', 'restart', *flags]), \
                 patch.object(service, 'state_dir', return_value=self.state), \
                 patch.object(service, 'manage', return_value=0) as manage:
                self.assertEqual(service.main(), 0)
                args = manage.call_args.args[0]
                self.assertEqual(args.force, '--force' in flags)
                self.assertEqual(args.no_wait, '--no-wait' in flags)
            lock = service.InstanceLock(self.state.parent / 'management.lock')
            self.assertTrue(lock.acquire())
            try:
                with patch.object(service.sys, 'argv', ['service.py', 'restart', *flags]), \
                     patch.object(service, 'state_dir', return_value=self.state), \
                     patch.object(service, 'manage') as manage:
                    with self.assertRaisesRegex(RuntimeError, '另一个'):
                        service.main()
                    manage.assert_not_called()
            finally:
                lock.release()

    def test_manage_rejects_missing_foreign_disabled_before_stopping(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        for owner, enabled in ((None, True), ('/foreign', True), (str(service.ROOT), False)):
            adapter = Mock()
            adapter.owner.return_value = owner
            adapter.enabled.return_value = enabled
            with patch.object(service.sys, 'platform', 'darwin'), \
                 patch.object(service, 'MacService', return_value=adapter):
                with self.assertRaises(RuntimeError):
                    service.manage(SimpleNamespace(action='restart', relocate=False, force=True, no_wait=True))
            adapter.stop.assert_not_called()
            adapter.start.assert_not_called()
            adapter.restart_forced.assert_not_called()


if __name__ == '__main__':
    unittest.main()
