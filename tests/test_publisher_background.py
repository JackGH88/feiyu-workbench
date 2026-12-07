"""后台复盘会话与可见发布会话的资源、账号隔离。"""
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from app.publisher import PublisherService, PublisherError, _PlaywrightSession


class BackgroundSessionTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.factory = Mock(side_effect=lambda *a, **kw: Mock(page=object()))
        self.service = PublisherService(Path(self.temp.name), browser_factory=self.factory)
        self.addCleanup(self.service.close)

    def test_headless_profile_is_account_scoped_and_closed_on_worker(self):
        caller_thread = threading.get_ident()
        threads = []
        def create(*args, **kwargs):
            threads.append(threading.get_ident())
            session = Mock(page=object())
            session.close.side_effect = lambda: threads.append(threading.get_ident())
            return session
        self.factory.side_effect = create
        for account in ('one', 'two'):
            result = self.service.run_on_account_background_page(
                account, 'douyin', lambda page: (threads.append(threading.get_ident()), page)[1])
            self.assertIsNotNone(result)
        self.assertEqual([c.kwargs for c in self.factory.call_args_list], [{'headless': True}] * 2)
        self.assertNotEqual(self.factory.call_args_list[0].args[0], self.factory.call_args_list[1].args[0])
        self.assertEqual(threads[0:3], [threads[0]] * 3)
        self.assertEqual(threads[3:6], [threads[3]] * 3)
        self.assertNotIn(caller_thread, threads)
        self.assertEqual(self.service._account_sessions, {})

    def test_existing_window_is_untouched_and_background_closed(self):
        original = Mock()
        background = original.new_headless_session.return_value
        self.service._account_sessions['one'] = original
        result = self.service.run_on_account_background_page('one', 'douyin', lambda page: page)
        self.assertIs(result, background.page)
        original.new_headless_session.assert_called_once_with()
        original.new_page.assert_not_called()
        original.close.assert_not_called()
        self.assertIs(self.service._account_sessions['one'], original)
        background.close.assert_called_once_with()
        self.factory.assert_not_called()

    def test_callback_failure_is_preserved_and_browser_closed(self):
        session = Mock()
        session.close.side_effect = RuntimeError('cleanup failure')
        self.factory.side_effect = None
        self.factory.return_value = session
        error = PublisherError('login_required', '请登录')
        with self.assertRaises(PublisherError) as raised:
            self.service.run_on_account_background_page('one', 'douyin', Mock(side_effect=error))
        self.assertIs(raised.exception, error)
        session.close.assert_called_once_with()

    def test_existing_session_export_failure_does_not_fallback_or_close_window(self):
        original = Mock()
        original.new_headless_session.side_effect = RuntimeError('closed context')
        self.service._account_sessions['one'] = original
        with self.assertRaises(PublisherError) as raised:
            self.service.run_on_account_background_page('one', 'douyin', Mock())
        self.assertEqual(raised.exception.code, 'browser_unavailable')
        self.factory.assert_not_called()
        original.close.assert_not_called()


class PlaywrightBackgroundSessionTest(unittest.TestCase):
    def test_state_transfer_and_resource_ownership(self):
        runtime, context = Mock(), Mock()
        context.pages = [Mock()]
        state = {'cookies': [], 'origins': []}
        context.storage_state.return_value = state
        browser = runtime.chromium.launch.return_value
        child_context = browser.new_context.return_value
        child_context.pages = []
        original = _PlaywrightSession(runtime, context)
        child = original.new_headless_session()
        context.storage_state.assert_called_once_with()
        runtime.chromium.launch.assert_called_once_with(
            channel='chrome', headless=True, args=['--no-proxy-server'])
        browser.new_context.assert_called_once_with(storage_state=state)
        context.new_page.assert_not_called()
        child.close()
        child_context.close.assert_called_once_with()
        browser.close.assert_called_once_with()
        context.close.assert_not_called()
        runtime.stop.assert_not_called()
        original.close()
        runtime.stop.assert_called_once_with()

    def test_partial_creation_failure_closes_child_browser_only(self):
        runtime, context = Mock(), Mock()
        context.pages = [Mock()]
        browser = runtime.chromium.launch.return_value
        browser.new_context.side_effect = RuntimeError('context failed')
        original = _PlaywrightSession(runtime, context)
        with self.assertRaisesRegex(RuntimeError, 'context failed'):
            original.new_headless_session()
        browser.close.assert_called_once_with()
        runtime.stop.assert_not_called()
        context.close.assert_not_called()
