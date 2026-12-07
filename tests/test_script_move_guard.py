import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import unittest

from app.plugins.move_guard import MoveGuard, move_guard
from app.plugins.package_routes import PluginRequestGuard
from app.plugins.registry import PluginError


class MoveGuardTests(unittest.TestCase):
    def test_requests_counted_and_exclusive_is_atomic(self):
        guard = MoveGuard()
        with guard.lease('a'):
            with guard.lease('a'):
                with self.assertRaises(PluginError):
                    with guard.exclusive(['b', 'a']):
                        self.fail('busy request admitted migration')
            with self.assertRaises(PluginError):
                with guard.exclusive(['a']):
                    pass
            with guard.exclusive(['b']):
                pass
        with guard.exclusive(['a', 'b', 'a']):
            with ThreadPoolExecutor() as pool:
                def request():
                    with guard.lease('a'):
                        pass
                with self.assertRaises(PluginError):
                    pool.submit(request).result(timeout=1)
            with self.assertRaises(PluginError):
                with guard.exclusive(['b', 'c']):
                    pass
            with guard.lease('c'):
                pass

    def test_exceptions_release_both_contexts(self):
        guard = MoveGuard()
        for context in (guard.lease('a'), guard.exclusive(['a'])):
            with self.assertRaisesRegex(RuntimeError, 'failure'):
                with context:
                    raise RuntimeError('failure')
        with guard.exclusive(['a']):
            pass
        with guard.lease('a'):
            pass

    def test_recovery_blocks_survive_exclusive_exit(self):
        guard = MoveGuard()
        guard.set_blocked(['a'], True)
        with guard.exclusive(['a']):
            pass
        with self.assertRaises(PluginError):
            with guard.lease('a'):
                pass
        with guard.lease('b'):
            pass
        guard.set_blocked(['a'], False)
        with guard.lease('a'):
            pass

    def test_dispatch_get_and_mutations_rejected_before_runtime(self):
        async def scenario():
            async def fallback(*args):
                self.fail('dispatched request bypassed guard')
            middleware = PluginRequestGuard(fallback, SimpleNamespace())
            for method in ('GET', 'POST', 'PUT', 'DELETE'):
                sent = []
                async def send(message):
                    sent.append(message)
                scope = {'type': 'http', 'path': '/api/plugins/demo/state',
                         'method': method, 'query_string': b'accountId=guard-test'}
                with move_guard.exclusive(['guard-test']):
                    await middleware(scope, None, send)
                self.assertEqual(sent[0]['status'], 409)
                self.assertIn(b'script_move_busy', sent[1]['body'])
        asyncio.run(scenario())

    def test_lifecycle_and_package_routes_share_lease(self):
        async def scenario():
            calls = []
            async def delegated(scope, receive, send):
                calls.append(scope['path'])
                with self.assertRaises(PluginError):
                    with move_guard.exclusive(['guard-lifecycle']):
                        pass
            middleware = PluginRequestGuard(delegated, SimpleNamespace())
            for suffix in ('demo/install', 'demo/uninstall', 'demo/enable',
                           'demo/disable', 'demo/credentials', 'packages/confirm'):
                scope = {'type': 'http', 'path': '/api/plugins/' + suffix,
                         'method': 'POST', 'query_string': b'accountId=guard-lifecycle'}
                sent = []
                async def send(message):
                    sent.append(message)
                with move_guard.exclusive(['guard-lifecycle']):
                    await middleware(scope, None, send)
                self.assertEqual(sent[0]['status'], 409)
                self.assertNotIn(scope['path'], calls)
                await middleware(scope, None, send)
                self.assertIn(scope['path'], calls)
        asyncio.run(scenario())

    def test_blocked_accounts_skip_start_hooks_but_still_stop(self):
        from app.plugins.workspace_packages import LegacyPackageManager as PackageManager
        calls = []
        def owner(account):
            async def start(context):
                calls.append(('start', account))
            async def stop(context):
                calls.append(('stop', account))
            registry = SimpleNamespace(owner=account, _require_entry=lambda pid: SimpleNamespace(context=None))
            return SimpleNamespace(registry=registry, modules={'demo': SimpleNamespace(start_runtime=start, stop_runtime=stop)})
        manager = object.__new__(PackageManager)
        manager._owners = {a: owner(a) for a in ('guard-blocked', 'guard-free')}
        move_guard.set_blocked(['guard-blocked'], True)
        self.addCleanup(move_guard.set_blocked, ['guard-blocked'], False)
        self.assertTrue(move_guard.is_blocked('guard-blocked'))
        self.assertFalse(move_guard.is_blocked('guard-free'))
        asyncio.run(manager.start_runtimes())
        self.assertEqual(calls, [('start', 'guard-free')])
        asyncio.run(manager.stop_runtimes())
        self.assertIn(('stop', 'guard-blocked'), calls)

    def test_blocked_accounts_skip_activation_before_loading_packages(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from app.plugins.workspace_packages import LegacyPackageManager as PackageManager, account_key
        with TemporaryDirectory() as temporary:
            manager = object.__new__(PackageManager)
            manager.root = Path(temporary)
            manager.store_error = None
            calls = []
            manager.for_account = lambda account: SimpleNamespace(activate=lambda: calls.append(account))
            manager.registry = SimpleNamespace(record_failure=lambda *args: self.fail(str(args)))
            for account in ('activation-blocked', 'activation-free'):
                path = manager.root / 'accounts' / account_key(account) / 'owner.json'
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({'accountId': account}))
            move_guard.set_blocked(['activation-blocked'], True)
            self.addCleanup(move_guard.set_blocked, ['activation-blocked'], False)
            manager.activate()
            self.assertEqual(calls, ['activation-free'])


if __name__ == '__main__':
    unittest.main()
