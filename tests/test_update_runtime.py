import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.updates import UpdateManager, attach_update_routes
from app.versioning import VersionError
from tests.test_release_feed import feed


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.manager = UpdateManager(Path(self.tmp.name))
        self.manager.repo = Mock()
        self.manager.current = {'version': '0.1.0', 'commit': 'a' * 40, 'development': False}
        self.feed = patch('app.updates.fetch_feed', return_value=feed()).start()
        self.addCleanup(patch.stopall)
        self.manager.repo.preflight.return_value = 'a' * 40
        self.manager.service_ready = Mock()

    async def test_check_error_does_not_claim_latest(self):
        await self.manager.check()
        self.assertTrue(self.manager.view()['available'])
        self.feed.side_effect = OSError('offline')
        await self.manager.check()
        self.assertIn('暂时无法检查', self.manager.view()['checkError'])
        self.assertFalse(self.manager.view()['available'])

    async def test_no_web_install_even_when_release_available(self):
        await self.manager.check()
        with patch('app.updates.subprocess.Popen') as spawn:
            with self.assertRaisesRegex(VersionError, '升级指引'):
                await self.manager.start()
            spawn.assert_not_called()
            self.assertFalse(self.manager.state_path.exists())

    async def test_same_version_development_checkout_not_a_release_upgrade(self):
        self.manager.current.update(development=True, version='0.2.0')
        await self.manager.check()
        self.assertFalse(self.manager.view()['available'])

    async def test_dirty_blocks_before_maintenance(self):
        await self.manager.check()
        self.manager.repo.preflight.side_effect = VersionError('dirty')
        with self.assertRaises(VersionError):
            await self.manager.start()
        self.assertFalse(self.manager.maintenance)


    async def test_startup_checks_even_at_zero_monotonic_time(self):
        import time
        from types import SimpleNamespace
        with patch('app.updates.time', SimpleNamespace(monotonic=lambda: 0, time=time.time)):
            await self.manager.startup()
            await asyncio.sleep(.02)
            await self.manager.shutdown()
        self.feed.assert_called_once()

    async def test_orphan_worker_releases_maintenance_but_live_worker_does_not(self):
        from app.updates import FileLock, write_state
        write_state(self.manager.state_path, {'phase': 'installing', 'updatedAt': 0})
        lock = FileLock(self.manager.directory / 'worker.lock')
        self.assertTrue(lock.acquire())
        try:
            self.manager.recover_orphan()
            self.assertTrue(self.manager.maintenance)
        finally:
            lock.release()
        self.manager.recover_orphan()
        self.assertFalse(self.manager.maintenance)
        self.assertEqual(self.manager.job()['phase'], 'failed')


class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.manager = UpdateManager(Path(self.tmp.name))
        app = FastAPI()
        attach_update_routes(app, self.manager)
        self.client = TestClient(app, base_url='http://127.0.0.1:18427')

    def test_foreign_host_and_origin_blocked(self):
        self.assertEqual(self.client.get('/api/system/update/status', headers={'Host': 'remote.test'}).status_code, 200)
        self.assertEqual(self.client.get('/api/system/update/status', headers={'Origin': 'https://evil.test'}).status_code, 403)

    def test_status_has_no_sensitive_operation_state(self):
        response = self.client.get('/api/system/update/status')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('operationToken', response.json())
        self.assertNotIn('job', response.json())

    def test_maintenance_blocks_business_but_status_stays_available(self):
        from app.updates import write_state
        write_state(self.manager.state_path, {'phase': 'waiting'})
        self.assertEqual(self.client.get('/api/accounts').status_code, 503)
        self.assertEqual(self.client.get('/api/system/update/status').status_code, 200)
        cancelled = self.client.post('/api/system/update/cancel', headers={'X-Workbench-Update-Token': self.manager.token})
        self.assertEqual(cancelled.status_code, 410)
        self.manager.recover_orphan()
        self.assertFalse(self.manager.maintenance)

    def test_unmanaged_service_is_rejected_before_update(self):
        from subprocess import CompletedProcess
        with patch('app.updates.Path.exists', return_value=True), patch('app.updates.subprocess.run', return_value=CompletedProcess([], 0, '{"registered":true,"running":false,"pageAccessible":true}', '')):
            with self.assertRaises(VersionError):
                self.manager.service_ready()

class NotificationDrainTests(unittest.IsolatedAsyncioTestCase):
    async def test_notification_stream_does_not_block_but_business_stream_does(self):
        from starlette.requests import Request
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            manager = UpdateManager(Path(tmp))
            app = FastAPI()
            attach_update_routes(app, manager)
            gate = app.user_middleware[0].kwargs['dispatch']
            async def body():
                yield b'data: ready\n\n'
                yield b'data: later\n\n'
            async def call_next(request):
                return SimpleNamespace(body_iterator=body())
            for path, expected in (('/api/plugin-events', 0), ('/api/script-import/events', 0), ('/api/video/export', 1), ('/api/plugin-events-other', 1)):
                request = Request({'type':'http','path':path,'method':'GET','headers':[], 'query_string':b''})
                response = await gate(request, call_next)
                try:
                    await response.body_iterator.__anext__()
                    self.assertEqual(manager.requests, expected, path)
                finally:
                    await response.body_iterator.aclose()
                self.assertEqual(manager.requests, 0)

    async def test_restart_proceeds_with_two_open_notification_streams(self):
        from app.restarts import RestartManager
        from starlette.requests import Request
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            update = UpdateManager(Path(tmp))
            update.service_ready = Mock()
            restart = RestartManager(update)
            restart.spawn_worker = Mock()
            app = FastAPI()
            attach_update_routes(app, update)
            gate = app.user_middleware[0].kwargs['dispatch']
            async def chunks():
                yield b'ready'
                await asyncio.Event().wait()
            async def call_next(request):
                return SimpleNamespace(body_iterator=chunks())
            streams = []
            try:
                for path, account in (('/api/plugin-events', 'a'), ('/api/script-import/events', 'b')):
                    request = Request({'type':'http','path':path,'method':'GET','headers':[], 'query_string':('accountId='+account).encode()})
                    response = await gate(request, call_next)
                    streams.append(response.body_iterator)
                    await response.body_iterator.__anext__()
                await restart.start()
                await asyncio.wait_for(restart.waiter, timeout=2)
                restart.spawn_worker.assert_called_once()
                self.assertEqual(restart.job()['phase'], 'starting')
            finally:
                for stream in streams:
                    await stream.aclose()
                await restart.shutdown()
