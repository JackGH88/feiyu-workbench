import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app.writing_assistants import AssistantManager, AssistantError, atomic_json


class DetectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.manager = AssistantManager(self.root / 'workspace', home=self.root, platform='darwin')
        self.app = self.root / 'Applications/Codex.app'
        (self.app / 'Contents').mkdir(parents=True)
        self.write_info()
        for method, result in [('_standard_app_paths', [self.app]), ('_registered_app_paths', [])]:
            mocked = patch.object(self.manager, method, return_value=result)
            mocked.start()
            self.addCleanup(mocked.stop)

    def write_info(self, **overrides):
        data = {'CFBundleIdentifier': 'com.openai.codex', 'CFBundleURLTypes': [{'CFBundleURLSchemes': ['codex']}]}
        data.update(overrides)
        (self.app / 'Contents/Info.plist').write_bytes(plistlib.dumps(data))

    def test_saved_missing_path_recovers(self):
        atomic_json(self.manager.config_path, {'selected': 'codex', 'apps': {'codex': {'path': str(self.root / 'gone.app')}}})
        with patch.object(self.manager, '_standard_app_paths', return_value=[self.app]):
            self.assertEqual(self.manager.status()['items'][0]['path'], str(self.app))

    def test_configure_and_ready_recover_moved_installation(self):
        self.manager.configure('codex', str(self.app))
        moved = self.root / 'Renamed Codex.app'
        self.app.rename(moved)
        with patch.object(self.manager, '_registered_app_paths', return_value=[moved]):
            self.assertEqual(self.manager.ready()['path'], str(moved))
            self.manager.configure('codex')
            self.assertEqual(self.manager.settings()['apps']['codex']['path'], str(moved))

    def test_non_mac_choose_preserves_manual_input_flow(self):
        self.manager.platform = 'win32'
        with self.assertRaises(AssistantError) as result:
            self.manager.choose_app('codex')
        self.assertEqual(result.exception.code, 'assistant_choose_unsupported')

    def test_manual_wrong_app_never_falls_back(self):
        self.write_info(CFBundleIdentifier='com.tencent.workbuddy.mac')
        self.assertFalse(self.manager.inspect_app('codex', str(self.app))['installed'])

    def test_registered_custom_app(self):
        with patch.object(self.manager, '_standard_app_paths', return_value=[]), patch.object(self.manager, '_registered_app_paths', return_value=[self.app, self.app]):
            self.assertTrue(self.manager.inspect_app('codex')['installed'])

    def test_broken_candidate_does_not_stop_search(self):
        bad = self.root / 'Bad.app'
        (bad / 'Contents').mkdir(parents=True)
        (bad / 'Contents/Info.plist').write_text('broken')
        with patch.object(self.manager, '_standard_app_paths', return_value=[bad, self.app]):
            self.assertTrue(self.manager.inspect_app('codex')['installed'])
        self.write_info(CFBundleURLTypes=[{'CFBundleURLSchemes': 123}])
        self.assertFalse(self.manager.inspect_app('codex', str(self.app))['installed'])

    def test_query_timeout_is_missing_not_error(self):
        with patch.object(self.manager, '_standard_app_paths', return_value=[]), patch.object(self.manager, '_registered_app_paths', side_effect=lambda agent: AssistantManager._registered_app_paths(self.manager, agent)), patch('app.writing_assistants.subprocess.run', side_effect=subprocess.TimeoutExpired('query', 3)) as run:
            self.assertFalse(self.manager.inspect_app('codex')['installed'])
            self.assertEqual(run.call_count, 2)

    def test_choose_valid_does_not_save(self):
        with patch('app.writing_assistants.subprocess.run', return_value=subprocess.CompletedProcess([], 0, str(self.app) + '\n', '')):
            self.assertEqual(self.manager.choose_app('codex'), {'cancelled': False, 'path': str(self.app)})
        self.assertFalse(self.manager.config_path.exists())
        self.assertFalse(self.manager.skill_directory('codex').exists())

    def test_choose_cancel_wrong_and_timeout(self):
        with patch('app.writing_assistants.subprocess.run', side_effect=subprocess.CalledProcessError(1, [], stderr='User canceled. (-128)')):
            self.assertEqual(self.manager.choose_app('codex'), {'cancelled': True})
        with patch('app.writing_assistants.subprocess.run', return_value=subprocess.CompletedProcess([], 0, str(self.app), '')):
            with self.assertRaises(AssistantError):
                self.manager.choose_app('workbuddy')
        with patch('app.writing_assistants.subprocess.run', side_effect=subprocess.TimeoutExpired('choose', 180)):
            with self.assertRaises(AssistantError):
                self.manager.choose_app('codex')
