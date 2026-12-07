import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from scripts import source_install as installer


class SourceInstallTests(unittest.TestCase):
    def test_python_probe_rejects_unsupported_and_32bit(self):
        for info in ([[3, 13], 64], [[3, 12], 32], [[3, 9], 64]):
            with self.subTest(info=info), patch.object(installer, 'execute', return_value=json.dumps(info)):
                self.assertFalse(installer.supported_python('python'))
        with patch.object(installer, 'execute', return_value='[[3,12],64]'):
            self.assertTrue(installer.supported_python('python'))

    def test_empty_launcher_and_store_alias_are_rejected(self):
        with patch.object(installer, 'execute', side_effect=RuntimeError('9009')):
            self.assertFalse(installer.supported_python('python'))
        with patch.object(installer, 'execute', return_value=''):
            self.assertFalse(installer.supported_python('py'))

    def test_existing_good_dependencies_are_not_reinstalled(self):
        with patch.object(installer, 'requirements_satisfied', return_value=True), patch.object(installer, 'execute') as run:
            installer.ensure_dependencies(Path('/project'), 'python')
        run.assert_not_called()

    def test_install_never_falls_back_to_compiling(self):
        with patch.object(installer, 'requirements_satisfied', side_effect=[False, True]), patch.object(installer, 'execute') as run:
            installer.ensure_dependencies(Path('/project'), 'python')
        self.assertIn('--only-binary=:all:', run.call_args.args[0])
        self.assertEqual(run.call_args.kwargs['timeout'], 900)

    def test_post_install_validation_is_required(self):
        with patch.object(installer, 'requirements_satisfied', return_value=False), patch.object(installer, 'execute'):
            with self.assertRaisesRegex(RuntimeError, '检查未通过'):
                installer.ensure_dependencies(Path('/project'), 'python')

    def test_subprocess_timeout_has_actionable_error(self):
        with patch.object(installer.subprocess, 'run', side_effect=subprocess.TimeoutExpired('python', 1)):
            with self.assertRaisesRegex(RuntimeError, '超时'):
                installer.execute(['python'])

    def test_import_validation_includes_timezone_and_actual_metadata(self):
        with patch.object(installer, 'execute', return_value='') as run:
            self.assertTrue(installer.requirements_satisfied(Path('/project'), 'python'))
        code = run.call_args_list[0].args[0][2]
        self.assertIn("ZoneInfo('Asia/Shanghai')", code)
        self.assertIn('m.version', code)
        self.assertEqual(run.call_args_list[1].args[0][-2:], ['pip', 'check'])

    def test_health_validation_rejects_http_success_with_bad_plugins(self):
        import io
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'VERSION').write_text('0.1.38')
            state = dict(registered=True, running=True, pageAccessible=True, enabled=True, project=str(root))
            health = dict(status='ok', downloadDirWritable=True, runningVersion={'version':'0.1.38'}, plugins={'ok':False})
            from unittest.mock import Mock
            opener = Mock()
            opener.open.return_value = io.BytesIO(json.dumps(health).encode())
            with patch.object(installer, 'execute', return_value=json.dumps(state)), patch.object(installer.urllib.request, 'build_opener', return_value=opener):
                with self.assertRaisesRegex(RuntimeError, '健康检查未通过'):
                    installer.verify_service(root, 'python')

    def test_health_validation_rejects_other_project(self):
        state = dict(registered=True, running=True, pageAccessible=True, enabled=True, project='/other')
        with patch.object(installer, 'execute', return_value=json.dumps(state)):
            with self.assertRaisesRegex(RuntimeError, '不属于'):
                installer.verify_service(Path('/project'), 'python')

    def test_register_only_keeps_environment_and_never_downloads(self):
        import argparse
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'.venv/bin').mkdir(parents=True)
            (root/'.venv/bin/python').write_text('existing')
            (root/'.env').write_text('KEEP=1')
            args = argparse.Namespace(check=False, chrome_only=False, register_only=True, skip_chrome=True, relocate=False)
            adapter = Mock()
            adapter.owner.return_value = None
            with patch.object(installer, 'validate_platform'), patch.object(installer, 'state_dir', return_value=root/'state'), patch('scripts.service.MacService', return_value=adapter), patch('scripts.service.check_port'), patch.object(installer, 'supported_python', return_value=True), patch.object(installer, 'requirements_satisfied', return_value=True), patch('scripts.source_runtime.prepare_runtime') as prepare, patch.object(installer, 'execute') as execute, patch.object(installer, 'verify_service', return_value={}), patch.object(installer, 'verify_capabilities', return_value={'ok':False,'dependencies':{}}):
                self.assertEqual(installer.install(args, root), 0)
            prepare.assert_not_called()
            self.assertEqual((root/'.env').read_text(), 'KEEP=1')
            self.assertEqual((root/'.venv/bin/python').read_text(), 'existing')
            self.assertEqual(execute.call_args.args[0][-1], 'install')
            self.assertEqual(json.loads((root/'workspace/install/state.json').read_text())['status'], 'degraded')

    def test_disabled_service_stops_before_dependency_changes(self):
        import argparse
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            args=argparse.Namespace(check=False,chrome_only=False,register_only=False,skip_chrome=False,relocate=False)
            adapter=Mock()
            adapter.owner.return_value=str(root)
            adapter.enabled.return_value=False
            with patch.object(installer,'validate_platform'), patch.object(installer,'state_dir',return_value=root/'state'), patch('scripts.service.MacService',return_value=adapter), patch('scripts.source_runtime.prepare_runtime') as prepare:
                with self.assertRaisesRegex(RuntimeError,'已停用'):
                    installer.install(args,root)
            prepare.assert_not_called()
            self.assertEqual(json.loads((root/'workspace/install/state.json').read_text())['status'],'failed')

    def test_running_service_dependency_change_stops_before_pip_or_download(self):
        import argparse
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'.venv/bin').mkdir(parents=True)
            (root/'.venv/bin/python').write_text('existing')
            args=argparse.Namespace(check=False,chrome_only=False,register_only=False,skip_chrome=True,relocate=False)
            adapter=Mock()
            adapter.owner.return_value=str(root)
            adapter.enabled.return_value=True
            with patch.object(installer,'validate_platform'), patch.object(installer,'state_dir',return_value=root/'state'), patch('scripts.service.MacService',return_value=adapter), patch.object(installer,'supported_python',return_value=True), patch.object(installer,'requirements_satisfied',return_value=False), patch.object(installer,'execute',return_value='{"running":true}'), patch('scripts.source_runtime.prepare_runtime') as prepare, patch.object(installer,'ensure_dependencies') as pip:
                with self.assertRaisesRegex(RuntimeError,'未修改环境'):
                    installer.install(args,root)
            prepare.assert_not_called()
            pip.assert_not_called()

    def test_healthy_install_needs_no_runtime_download(self):
        import argparse
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'.venv/bin').mkdir(parents=True)
            (root/'.venv/bin/python').write_text('existing')
            (root/'.env').write_text('KEEP=1')
            args=argparse.Namespace(check=False,chrome_only=False,register_only=False,skip_chrome=True,relocate=False)
            adapter=Mock()
            adapter.owner.return_value=str(root)
            adapter.enabled.return_value=True
            report={'ok':True,'dependencies':{'ffmpeg':{'ok':True},'ffprobe':{'ok':True}}}
            with patch.object(installer,'validate_platform'), patch.object(installer,'state_dir',return_value=root/'state'), patch('scripts.service.MacService',return_value=adapter), patch.object(installer,'supported_python',return_value=True), patch.object(installer,'requirements_satisfied',return_value=True), patch.object(installer,'execute',return_value='{"running":true}'), patch('app.dependency_diagnostics.collect',return_value=report), patch('scripts.source_runtime.prepare_runtime') as prepare, patch.object(installer,'verify_service',return_value={}), patch.object(installer,'verify_capabilities',return_value=report):
                self.assertEqual(installer.install(args,root),0)
            prepare.assert_not_called()
            self.assertEqual((root/'.env').read_text(),'KEEP=1')
