import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from app.publisher import PublisherService
from app.publisher_identity import normalize_identity


class IdentityTests(unittest.TestCase):
    def test_only_public_identity_fields_and_safe_avatar(self):
        result = normalize_identity({'nickname': '  真正的抖音昵称  ', 'uniqueId': 'douyin_1', 'avatarUrl': 'javascript:alert(1)', 'token': 'secret'})
        self.assertEqual(result, {'nickname': '真正的抖音昵称', 'uniqueId': 'douyin_1', 'avatarUrl': ''})
        self.assertEqual(normalize_identity(None)['nickname'], '')

    def test_account_scoped_headless_read_and_cleanup(self):
        with TemporaryDirectory() as directory:
            page = Mock()
            page.evaluate.return_value = {'nickname': '真实昵称', 'uniqueId': 'real_1', 'avatarUrl': 'https://example.com/a.jpg'}
            session = Mock(page=page)
            adapter = Mock(platform='douyin', check_url='https://creator.douyin.com/', login_url='https://creator.douyin.com/')
            adapter.login_state.return_value = 'logged_in'
            factory = Mock(return_value=session)
            service = PublisherService(Path(directory), browser_factory=factory, adapters={'douyin': adapter})
            try:
                # A brand new workspace must not launch a browser just to show an empty badge.
                self.assertEqual(service.refresh_account_identity('new-account', 'douyin')['status'], 'unbound')
                factory.assert_not_called()
                profile = service._profile_path('bound-account')
                (profile / 'Default').mkdir()
                result = service.refresh_account_identity('bound-account', 'douyin')
                self.assertEqual(result['nickname'], '真实昵称')
                self.assertEqual(result['accountId'], 'bound-account')
                factory.assert_called_once_with(profile, headless=True)
                session.close.assert_called_once()
                adapter.login_state.return_value = 'login_required'
                self.assertEqual(service.refresh_account_identity('bound-account', 'douyin')['nickname'], '真实昵称')
                self.assertEqual(service.account_identity('bound-account', 'douyin')['status'], 'login_required')
            finally:
                service.close()

    def test_existing_session_uses_separate_tab(self):
        with TemporaryDirectory() as directory:
            page = Mock()
            page.evaluate.return_value = {'nickname': '当前抖音', 'uniqueId': 'self'}
            session = Mock()
            session.new_page.return_value = page
            adapter = Mock(platform='douyin', check_url='https://creator.douyin.com/')
            adapter.login_state.return_value = 'logged_in'
            factory = Mock()
            service = PublisherService(Path(directory), browser_factory=factory, adapters={'douyin': adapter})
            try:
                (service._profile_path('account') / 'Default').mkdir()
                service._account_sessions['account'] = session
                self.assertEqual(service.refresh_account_identity('account', 'douyin')['nickname'], '当前抖音')
                factory.assert_not_called()
                page.close.assert_called_once()
                session.close.assert_not_called()
                session.page.goto.assert_not_called()
            finally:
                service.close()

    def test_logged_in_without_identity_is_not_unbound(self):
        with TemporaryDirectory() as directory:
            page = Mock()
            page.evaluate.return_value = {}
            adapter = Mock(platform='douyin', check_url='https://creator.douyin.com/')
            adapter.login_state.return_value = 'logged_in'
            service = PublisherService(Path(directory), browser_factory=Mock(return_value=Mock(page=page)), adapters={'douyin': adapter})
            try:
                (service._profile_path('account') / 'Default').mkdir()
                result = service.refresh_account_identity('account', 'douyin')
                self.assertEqual(result['status'], 'logged_in')
                self.assertEqual(result['nickname'], '')
            finally:
                service.close()


    def test_publish_status_returns_current_platform_identity_not_stale_cache(self):
        for platform in ('douyin', 'channels'):
            with self.subTest(platform=platform), TemporaryDirectory() as directory:
                page = Mock()
                page.evaluate.return_value = {'nickname': '真实账号 <&>', 'uniqueId': ''}
                adapter = Mock(platform=platform, check_url='https://example.com/', login_url='https://example.com/')
                adapter.login_state.return_value = 'logged_in'
                service = PublisherService(Path(directory), browser_factory=Mock(return_value=Mock(page=page)), adapters={platform: adapter})
                try:
                    result = service.check_login('account-a', platform)
                    self.assertEqual(result['nickname'], '真实账号 <&>')
                    if platform == 'channels':
                        self.assertIn('.finder-nickname', page.evaluate.call_args.args[0])
                    page.evaluate.return_value = {'nickname': '切换后的账号'}
                    self.assertEqual(service.check_login('account-a', platform)['nickname'], '切换后的账号')
                    page.evaluate.side_effect = RuntimeError('profile unavailable')
                    self.assertEqual(service.check_login('account-a', platform)['nickname'], '')
                    self.assertEqual(service.check_login('account-b', platform)['nickname'], '')
                    adapter.login_state.return_value = 'login_required'
                    self.assertEqual(service.check_login('account-a', platform)['nickname'], '')
                finally:
                    service.close()


    def test_login_response_keeps_nickname_only_when_logged_in(self):
        from app.main import _normalize_login_response
        self.assertEqual(_normalize_login_response({'status': 'logged_in', 'nickname': ' 真昵称 '}, 'channels')['nickname'], '真昵称')
        self.assertEqual(_normalize_login_response({'status': 'login_required', 'nickname': '旧昵称'}, 'douyin')['nickname'], '')
