import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from app.publisher_identity import IdentityCache
from app.publisher import PublisherService


class IdentityCacheTest(unittest.TestCase):
    def test_persistence_isolation_failures_and_rebinding(self):
        with TemporaryDirectory() as directory:
            cache = IdentityCache(Path(directory))
            self.assertTrue(cache.get('a', 'douyin')['needsInitialRead'])
            cache.record('a', 'douyin', {'status':'logged_in', 'nickname':'甲', 'uniqueId':'one', 'avatarUrl':'https://example.com/one.jpg'})
            cache = IdentityCache(Path(directory))
            self.assertEqual(cache.get('a', 'douyin')['nickname'], '甲')
            self.assertTrue(cache.get('b', 'douyin')['needsInitialRead'])
            self.assertTrue(cache.get('a', 'channels')['needsInitialRead'])
            cache.record('a', 'douyin', {'status':'unknown'})
            self.assertEqual(cache.get('a', 'douyin')['uniqueId'], 'one')
            cache.record('a', 'douyin', {'status':'login_required'})
            self.assertEqual(cache.get('a', 'douyin')['nickname'], '甲')
            self.assertEqual(cache.get('a', 'douyin')['status'], 'login_required')
            cache.record('a', 'douyin', {'status':'logged_in','uniqueId':'one'})
            self.assertEqual(cache.get('a', 'douyin')['nickname'], '甲')
            cache.record('a', 'douyin', {'status':'logged_in','uniqueId':'two'})
            changed = cache.get('a', 'douyin')
            self.assertEqual(changed['uniqueId'], 'two')
            self.assertEqual(changed['nickname'], '')
            self.assertEqual(changed['avatarUrl'], '')
            cache.delete('a')
            cache.record('a', 'douyin', {'status':'logged_in','nickname':'late','uniqueId':'one'})
            self.assertEqual(IdentityCache(Path(directory)).get('a','douyin')['nickname'], '')

    def test_failed_first_attempt_survives_restart(self):
        with TemporaryDirectory() as directory:
            cache = IdentityCache(Path(directory))
            cache.record('a', 'douyin', {'status':'unknown'})
            self.assertFalse(IdentityCache(Path(directory)).get('a','douyin')['needsInitialRead'])

    def test_cached_reads_never_launch_browser_and_initial_requests_coalesce(self):
        with TemporaryDirectory() as directory:
            page = Mock()
            page.evaluate.return_value = {'nickname':'真实', 'uniqueId':'real'}
            adapter = Mock(platform='douyin', check_url='https://creator.douyin.com/')
            adapter.login_state.return_value = 'logged_in'
            factory = Mock(return_value=Mock(page=page))
            service = PublisherService(Path(directory), browser_factory=factory, adapters={'douyin':adapter})
            try:
                (service._profile_path('a') / 'Default').mkdir()
                self.assertTrue(service.account_identity('a','douyin')['needsInitialRead'])
                factory.assert_not_called()
                with ThreadPoolExecutor(max_workers=4) as pool:
                    results = list(pool.map(lambda _: service.refresh_account_identity('a','douyin',initial=True), range(4)))
                self.assertTrue(all(item['nickname']=='真实' for item in results))
                factory.assert_called_once()
                service.account_identity('a','douyin')
                factory.assert_called_once()
            finally:
                service.close()
            restarted = PublisherService(Path(directory), browser_factory=factory)
            try:
                self.assertEqual(restarted.account_identity('a','douyin')['nickname'],'真实')
                restarted.refresh_account_identity('a','douyin',initial=True)
                factory.assert_called_once()
            finally:
                restarted.close()

    def test_login_check_updates_identity_without_second_browser(self):
        with TemporaryDirectory() as directory:
            page = Mock()
            page.evaluate.return_value = {'nickname':'登录账号', 'uniqueId':'login-self'}
            adapter = Mock(platform='douyin', check_url='https://creator.douyin.com/')
            adapter.login_state.return_value = 'logged_in'
            factory = Mock(return_value=Mock(page=page))
            service = PublisherService(Path(directory), browser_factory=factory, adapters={'douyin':adapter})
            try:
                self.assertEqual(service.check_login('a','douyin')['status'],'logged_in')
                self.assertEqual(service.account_identity('a','douyin')['uniqueId'],'login-self')
                factory.assert_called_once()
                adapter.login_state.assert_called_once_with(page)
                adapter.login_state.return_value = 'login_required'
                service.check_login('a','douyin')
                self.assertEqual(service.account_identity('a','douyin')['nickname'],'登录账号')
                self.assertEqual(service.account_identity('a','douyin')['status'],'login_required')
            finally:
                service.close()


class IdentityApiTest(unittest.TestCase):
    def test_get_and_overview_are_local_post_bootstraps_once(self):
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from app import main
        from app.workspace import WorkspaceStore
        from app.review import ReviewStore
        with TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = WorkspaceStore(root/'workspace', root/'downloads')
            account = workspace.create_account('账号','douyin')['id']
            page = Mock()
            page.evaluate.return_value = {'nickname':'真实昵称','uniqueId':'real'}
            adapter = Mock(platform='douyin', check_url='https://creator.douyin.com/')
            adapter.login_state.return_value = 'logged_in'
            factory = Mock(return_value=Mock(page=page))
            service = PublisherService(root/'workspace', browser_factory=factory, adapters={'douyin':adapter})
            try:
                (service._profile_path(account)/'Default').mkdir()
                with patch.object(main,'workspace_store',workspace), patch.object(main,'review_store',ReviewStore(root/'workspace')), patch.object(main,'publisher_service',service):
                    client = TestClient(main.app)
                    url = f'/api/accounts/{account}/publish-identity'
                    self.assertTrue(client.get(url).json()['needsInitialRead'])
                    self.assertTrue(client.get(f'/api/accounts/{account}/review').json()['identity']['needsInitialRead'])
                    factory.assert_not_called()
                    response = client.post(url,json={'reason':'initial'})
                    self.assertEqual(response.status_code,200)
                    self.assertEqual(response.json()['nickname'],'真实昵称')
                    client.post(url,json={'reason':'initial'})
                    self.assertEqual(client.get(f'/api/accounts/{account}/review').json()['identity']['nickname'],'真实昵称')
                    factory.assert_called_once()
                    self.assertEqual(client.post(url,json={'reason':'invalid'}).status_code,422)
                    self.assertEqual(client.post('/api/accounts/missing/publish-identity',json={'reason':'manual'}).status_code,400)
            finally:
                service.close()

    def test_collection_reuses_background_page_for_identity(self):
        from unittest.mock import patch
        from app import main
        page = Mock()
        service = Mock()
        service.run_on_account_background_page.side_effect = lambda account, platform, callback: callback(page)
        outcome = {'works':[], 'truncated':False}
        with patch.object(main,'publisher_service',service), patch.object(main,'collect_douyin_works',return_value=outcome):
            self.assertEqual(main._review_collect_blocking('a','douyin','recent30'),outcome)
        service.capture_account_identity.assert_called_once_with('a','douyin',page)
        service.run_on_account_background_page.assert_called_once()
        self.assertEqual(service.run_on_account_background_page.call_args.args[:2], ('a', 'douyin'))
        service.run_on_account_page.assert_not_called()

    def test_collection_login_failure_updates_status_without_clearing_identity(self):
        from unittest.mock import patch
        from app import main
        from app.review import ReviewCollectionError
        page = Mock()
        service = Mock()
        service.run_on_account_background_page.side_effect = lambda account, platform, callback: callback(page)
        with patch.object(main,'publisher_service',service), patch.object(main,'collect_douyin_works',side_effect=ReviewCollectionError('login_required','需要登录')):
            with self.assertRaises(ReviewCollectionError):
                main._review_collect_blocking('a','douyin','recent30')
        service.capture_account_identity.assert_called_once_with('a','douyin',page,status='login_required')
        service.run_on_account_background_page.assert_called_once()
        self.assertEqual(service.run_on_account_background_page.call_args.args[:2], ('a', 'douyin'))
        service.run_on_account_page.assert_not_called()
