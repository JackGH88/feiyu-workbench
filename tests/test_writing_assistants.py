"""Local assistant configuration and immutable, credential-free launch prompts."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from app import writing_assistants as wa


class AssistantTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manager = wa.AssistantManager(self.root / 'workspace', home=self.root / 'user', platform='darwin')
        self.app = self.root / 'WorkBuddy.app'
        (self.app / 'Contents').mkdir(parents=True)
        import plistlib
        (self.app / 'Contents/Info.plist').write_bytes(plistlib.dumps({
            'CFBundleIdentifier': 'com.tencent.workbuddy.mac', 'CFBundleShortVersionString': '5.5.3',
            'CFBundleURLTypes': [{'CFBundleURLSchemes': ['workbuddy']}],
        }))

    def tearDown(self):
        self.tmp.cleanup()

    def configure(self):
        return self.manager.configure('workbuddy', str(self.app))

    def test_unconfigured_and_missing_app_never_installs(self):
        self.assertIsNone(self.manager.settings().get('selected'))
        with self.assertRaises(wa.AssistantError):
            self.manager.configure('workbuddy', str(self.root / 'missing.app'))
        self.assertFalse((self.root / 'user/.workbuddy/skills').exists())

    def test_configuration_is_persistent_and_skill_is_portable(self):
        self.configure()
        self.assertEqual(self.manager.settings()['selected'], 'workbuddy')
        skill = self.manager.skill_directory('workbuddy')
        text = (skill / 'SKILL.md').read_text()
        self.assertNotIn('~/.codex', text)
        self.assertNotIn(str(self.root), text)
        self.assertTrue((skill / 'scripts/return_to_workbench.py').is_file())
        self.configure()  # idempotent
        self.assertEqual(self.manager.status()['items'][1]['skillStatus'], 'installed')

    def test_real_return_stays_verified_across_app_updates(self):
        import plistlib
        self.configure()
        self.manager.record_return('workbuddy')
        item = next(item for item in self.manager.status()['items'] if item['id'] == 'workbuddy')
        self.assertTrue(item['verification']['returnedAt'])
        self.assertEqual(item['verification']['source'], 'return')
        (self.app / 'Contents/Info.plist').write_bytes(plistlib.dumps({
            'CFBundleIdentifier': 'com.tencent.workbuddy.mac',
            'CFBundleShortVersionString': '6.0.0',
            'CFBundleURLTypes': [{'CFBundleURLSchemes': ['workbuddy']}],
        }))
        item = next(item for item in self.manager.status()['items'] if item['id'] == 'workbuddy')
        self.assertEqual(item['version'], '6.0.0')
        self.assertTrue(item['verification']['returnedAt'], 'app auto-update must not erase return evidence')

    def test_changed_return_skill_invalidates_verification(self):
        self.configure()
        self.manager.record_return('workbuddy')
        script = self.manager.skill_directory('workbuddy') / 'scripts/return_to_workbench.py'
        script.write_text(script.read_text() + '\n# changed\n')
        item = next(item for item in self.manager.status()['items'] if item['id'] == 'workbuddy')
        self.assertFalse(item['verification'])

    def test_user_skill_is_not_overwritten(self):
        self.configure()
        skill = self.manager.skill_directory('workbuddy') / 'SKILL.md'
        skill.write_text('custom user skill')
        with self.assertRaisesRegex(wa.AssistantError, '修改|冲突'):
            self.configure()
        self.assertEqual(skill.read_text(), 'custom user skill')

    def test_identity_checked_before_installation(self):
        with self.assertRaises(wa.AssistantError):
            self.manager.configure('codex', str(self.app))
        self.assertIsNone(self.manager.settings().get('selected'))

    def test_long_context_file_and_launch_never_leak_token(self):
        self.configure()
        descriptor = self.root / 'workspace/writing-agent-tasks/test.json'
        descriptor.parent.mkdir(parents=True)
        descriptor.write_text(json.dumps({'id': 'test', 'token': 'PRIVATE', 'accountId': 'a', 'scriptId': 's'}))
        context = '完整上下文\n' + '长文参考。' * 4000 + '\nEND-MARKER'
        prepared = self.manager.prepare(descriptor, context)
        self.assertEqual(Path(prepared['contextPath']).read_text(), context)
        self.assertLess(len(prepared['prompt']), 8000)
        self.assertNotIn('PRIVATE', prepared['prompt'])
        with patch.object(wa.subprocess, 'run') as run:
            self.manager.launch(prepared)
        url = run.call_args.args[0][-1]
        self.assertEqual(parse_qs(urlparse(url).query)['action'], ['start'])
        self.assertEqual(parse_qs(urlparse(url).query)['prompt'], [prepared['prompt']])

    def test_partial_context_write_does_not_poison_retry(self):
        self.configure()
        descriptor = self.root / 'workspace/writing-agent-tasks/interrupted.json'
        descriptor.parent.mkdir(parents=True)
        descriptor.write_text('{}')
        original = Path.write_text
        def interrupted(path, data, *args, **kwargs):
            if path.name == 'context.md' or path.name.startswith('context.md.'):
                original(path, data[:20], *args, **kwargs)
                raise OSError('disk full')
            return original(path, data, *args, **kwargs)
        with patch.object(Path, 'write_text', interrupted):
            with self.assertRaises(OSError):
                self.manager.prepare(descriptor, '长上下文。' * 100)
        prepared = self.manager.prepare(descriptor, '长上下文。' * 100)
        self.assertEqual(Path(prepared['contextPath']).read_text(), '长上下文。' * 100)

    def test_tasks_share_project_directory_but_keep_separate_context(self):
        for agent, parameter in [('codex', 'path'), ('workbuddy', 'cwd')]:
            with self.subTest(agent=agent):
                app = {'id': agent, 'name': agent, 'path': '/test/app'}
                prepared = []
                with patch.object(self.manager, 'ready', return_value=app):
                    for index in range(2):
                        descriptor = self.manager.workspace / 'writing-agent-tasks' / f'{agent}-{index}.json'
                        descriptor.parent.mkdir(parents=True, exist_ok=True)
                        descriptor.write_text('{}')
                        prepared.append(self.manager.prepare(descriptor, f'context-{index}'))
                paths = [parse_qs(urlparse(item['uri']).query)[parameter][0] for item in prepared]
                self.assertEqual(paths[0], paths[1])
                self.assertEqual(Path(paths[0]), self.manager.workspace / 'writing-agent-tasks')
                self.assertNotEqual(prepared[0]['contextPath'], prepared[1]['contextPath'])
                for index, item in enumerate(prepared):
                    self.assertEqual(Path(item['contextPath']).read_text(), f'context-{index}')
                    self.assertIn(item['descriptorPath'], item['prompt'])
                    self.assertIn(str(Path(item['contextPath']).parent / 'payload.json'), item['prompt'])

    def test_first_reply_requests_complete_script_without_early_return(self):
        self.configure()
        descriptor = self.manager.workspace / 'writing-agent-tasks/direct.json'
        descriptor.parent.mkdir(parents=True)
        descriptor.write_text('{}')
        prepared = self.manager.prepare(descriptor, '写一篇口播稿')
        self.assertIn('直接输出一版完整脚本正文', prepared['prompt'])
        self.assertIn('不要先给选题建议、提纲或询问创作方向', prepared['prompt'])
        self.assertIn('不要编造个人经历', prepared['prompt'])
        self.assertIn('用户明确说“定稿，回传工作台”后', prepared['prompt'])
        self.assertNotIn('先与用户讨论', prepared['prompt'])
        probe = self.manager.prepare(descriptor, '写一篇口播稿', probe=True)
        self.assertNotIn('直接输出一版完整脚本正文', probe['prompt'])
        self.assertIn('请直接执行 context.md 中的合成回传测试', probe['prompt'])

    def test_windows_uri_uses_os_protocol_without_shell(self):
        with patch.object(wa.os, 'startfile', create=True) as start:
            wa.open_assistant_uri('workbuddy', 'workbuddy://task?action=start&prompt=test', '', 'win32')
        start.assert_called_once_with('workbuddy://task?action=start&prompt=test')

    def test_link_too_long_does_not_truncate_or_launch(self):
        with self.assertRaises(wa.AssistantError):
            wa.launch_uri('workbuddy', '中' * 18427, self.root)

    def test_corrupt_settings_does_not_silently_reset(self):
        self.manager.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.manager.config_path.write_text('{broken')
        with self.assertRaisesRegex(wa.AssistantError, '配置'):
            self.manager.settings()
