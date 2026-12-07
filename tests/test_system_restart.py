import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.updates import UpdateManager, attach_update_routes, write_state
from app.restarts import RestartManager, attach_restart_routes
from app.versioning import VersionError


class RestartTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.update = UpdateManager(Path(self.tmp.name))
        self.update.service_ready = Mock()
        self.manager = RestartManager(self.update)
        self.manager.spawn_worker = Mock()
        self.manager.pause_notifications = Mock()
        self.manager.resume_notifications = Mock()

    def tearDown(self):
        self.tmp.cleanup()

    async def test_wait_cancel_and_deduplicate(self):
        self.update.active_count = lambda: 1
        first = await self.manager.start()
        self.assertEqual((await self.manager.start())['id'], first['id'])
        await asyncio.sleep(.01)
        self.assertTrue(self.update.maintenance)
        self.manager.spawn_worker.assert_not_called()
        self.manager.cancel()
        self.manager.pause_notifications.assert_not_called()
        self.assertFalse(self.update.maintenance)
        await self.manager.shutdown()

    async def test_force_requires_current_waiting_job_and_spawns_once(self):
        self.update.active_count = lambda: 2
        self.manager.plugin_blockers = lambda: ['任务未完成']
        job = await self.manager.start()
        await asyncio.sleep(.01)
        with self.assertRaises(VersionError): await self.manager.force('stale')
        result = await self.manager.force(job['id'])
        self.assertEqual(result['phase'], 'starting')
        self.assertTrue(result['forced'])
        await self.manager.force(job['id'])
        await asyncio.sleep(.01)
        self.manager.spawn_worker.assert_called_once()
        self.manager.pause_notifications.assert_called_once()
        await self.manager.shutdown()

    async def test_force_failure_releases_maintenance(self):
        self.update.active_count = lambda: 1
        job = await self.manager.start()
        self.manager.spawn_worker.side_effect = OSError('spawn failed')
        with self.assertRaises(VersionError): await self.manager.force(job['id'])
        self.assertEqual(self.manager.job()['phase'], 'failed')
        self.assertFalse(self.manager.maintenance)
        self.manager.resume_notifications.assert_called_once()
        await self.manager.shutdown()

    async def test_idle_starts_worker_and_rejects_cancel(self):
        await self.manager.start()
        await asyncio.sleep(.01)
        self.manager.spawn_worker.assert_called_once()
        with self.assertRaises(VersionError): self.manager.cancel()
        await self.manager.shutdown()

    async def test_update_and_restart_are_mutually_exclusive(self):
        write_state(self.update.state_path, {'phase': 'waiting'})
        with self.assertRaises(VersionError): await self.manager.start()
        write_state(self.update.state_path, {})
        self.update.active_count = lambda: 1
        await self.manager.start()
        with self.assertRaises(VersionError): await self.update.start()
        self.manager.cancel()
        await self.manager.shutdown()

    async def test_unknown_plugin_blocks_until_safe(self):
        self.manager.plugin_blockers = lambda: ['插件任务结果未知']
        await self.manager.start()
        await asyncio.sleep(.01)
        self.assertIn('未知', self.manager.job()['message'])
        self.manager.spawn_worker.assert_not_called()
        self.manager.cancel()
        await self.manager.shutdown()

    async def test_waiting_continues_automatically_when_tasks_finish(self):
        self.manager.plugin_blockers = lambda: ['任务仍在执行']
        await self.manager.start()
        await asyncio.sleep(.02)
        self.manager.spawn_worker.assert_not_called()
        self.manager.plugin_blockers = lambda: []
        await asyncio.wait_for(self.manager.waiter, timeout=2)
        self.manager.spawn_worker.assert_called_once()
        self.assertEqual(self.manager.job()['phase'], 'starting')

    async def test_service_failure_does_not_enter_maintenance(self):
        self.update.service_ready.side_effect = VersionError('服务未注册')
        with self.assertRaises(VersionError): await self.manager.start()
        self.assertFalse(self.update.maintenance)

    async def test_spawn_failure_releases_maintenance(self):
        self.manager.spawn_worker.side_effect = OSError('failed')
        await self.manager.start()
        await asyncio.sleep(.01)
        self.assertEqual(self.manager.job()['phase'], 'failed')
        self.assertFalse(self.update.maintenance)
        self.manager.resume_notifications.assert_called_once()

    async def test_restart_deadline_releases_lost_worker_without_extending_on_heartbeat(self):
        import time
        await self.manager.start(force=True)
        job=self.manager.job()
        job.update(phase='restarting', restartDeadline=time.time()-1, updatedAt=time.time())
        write_state(self.manager.state_path,job)
        self.assertEqual(self.manager.view()['job']['phase'],'failed')
        self.assertFalse(self.manager.maintenance)
        self.manager.resume_notifications.assert_called_once()


class RestartRoutesTest(unittest.TestCase):
    def test_force_route_requires_token_confirmation_and_current_job(self):
        with tempfile.TemporaryDirectory() as root:
            update = UpdateManager(Path(root)); update.service_ready = Mock()
            restart = RestartManager(update); restart.spawn_worker = Mock()
            app = FastAPI(); attach_restart_routes(app, restart)
            client = TestClient(app, base_url='http://localhost')
            headers = {'X-Workbench-Update-Token': update.token}
            write_state(restart.state_path, {'id':'j','phase':'waiting','instanceId':restart.instance_id})
            self.assertEqual(client.post('/api/system/restart/force',json={'jobId':'j','confirmed':True}).status_code,403)
            for payload in ({'jobId':'j'}, {'jobId':'j','confirmed':'true'}, [], {'confirmed':True}):
                self.assertEqual(client.post('/api/system/restart/force',headers=headers,json=payload).status_code,400)
            self.assertEqual(client.post('/api/system/restart/force',headers=headers,json={'jobId':'old','confirmed':True}).status_code,409)
            for _ in range(2):
                self.assertEqual(client.post('/api/system/restart/force',headers=headers,json={'jobId':'j','confirmed':True}).status_code,200)
            restart.spawn_worker.assert_called_once()

    def test_auth_and_read_only_drain(self):
        with tempfile.TemporaryDirectory() as root:
            update = UpdateManager(Path(root))
            restart = RestartManager(update)
            app = FastAPI()
            attach_update_routes(app, update)
            attach_restart_routes(app, restart)
            @app.get('/api/tasks')
            def read(): return {'ok': True}
            @app.post('/api/tasks')
            def create(): return {'ok': True}
            client = TestClient(app, base_url='http://localhost')
            self.assertEqual(client.post('/api/system/restart/start').status_code, 403)
            self.assertEqual(client.get('/api/system/restart/status', headers={'Origin':'http://evil.test'}).status_code, 403)
            write_state(restart.state_path, {'phase':'waiting', 'instanceId':restart.instance_id})
            self.assertEqual(client.get('/api/tasks').status_code, 200)
            self.assertEqual(client.post('/api/tasks').status_code, 503)
            self.assertEqual(client.get('/api/system/restart/status').status_code, 200)

class PluginDrainTest(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_heygen_only_refreshes_existing_owned_nonterminal_tasks(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from app.plugins.restart_tasks import refresh_legacy_tasks
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            (path / 'tasks.json').write_text(json.dumps([
                {'id':'running','accountId':'a','status':'processing','officialId':'official'},
                {'id':'done','accountId':'a','status':'completed','officialId':'done'},
                {'id':'unknown','accountId':'a','status':'processing'},
                {'id':'other','accountId':'b','status':'processing','officialId':'other'},
            ]))
            tasks = SimpleNamespace(refresh=AsyncMock())
            context = SimpleNamespace(media_dir=lambda:path, heygen_tasks=tasks, account_id='a')
            await refresh_legacy_tasks('heygen', context)
            tasks.refresh.assert_awaited_once_with('running')

class DirectForceTest(RestartTest):
    async def test_direct_force_skips_all_blockers(self):
        self.update.active_count = Mock(side_effect=AssertionError('must not wait'))
        self.manager.plugin_blockers = Mock(side_effect=AssertionError('must not wait'))
        job = await self.manager.start(force=True)
        self.assertTrue(job['forced'])
        self.assertEqual(job['phase'], 'starting')
        self.assertEqual((await self.manager.start(force=True))['id'], job['id'])
        self.manager.spawn_worker.assert_called_once()
        self.assertIsNone(self.manager.waiter)

    async def test_desktop_force_uses_native_and_recovers_new_instance(self):
        from unittest.mock import patch
        with patch('app.restarts.DESKTOP', True), patch.dict('os.environ', {'FEIYU_INSTANCE':'desktop-one'}):
            self.update.service_ready.side_effect = AssertionError('desktop must not use source service')
            job = await self.manager.start(force=True)
            self.manager.spawn_worker.assert_not_called()
            self.assertEqual(job['transport'], 'desktop')
            self.assertEqual(self.manager.view()['job']['phase'], 'starting')
            self.manager.instance_id = 'new-service'
            self.assertEqual(self.manager.view()['job']['phase'], 'complete')
            self.assertFalse(self.manager.maintenance)

    async def test_worker_failure_restores_stream_admission_on_status(self):
        await self.manager.start(force=True)
        job=self.manager.job(); job.update(phase='failed')
        write_state(self.manager.state_path,job)
        self.manager.view()
        self.manager.resume_notifications.assert_called_once()
        self.assertFalse(self.manager.notifications_paused)


class DirectForceRoutesTest(unittest.TestCase):
    def test_confirmation_and_deduplication(self):
        with tempfile.TemporaryDirectory() as root:
            update = UpdateManager(Path(root)); update.service_ready = Mock()
            manager = RestartManager(update); manager.spawn_worker = Mock()
            app = FastAPI(); attach_restart_routes(app, manager)
            client = TestClient(app, base_url='http://localhost')
            headers = {'X-Workbench-Update-Token':update.token}
            for body in ({'force':True}, {'force':True,'confirmed':'true'}, {'force':'true'}, []):
                self.assertEqual(client.post('/api/system/restart/start',json=body,headers=headers).status_code,400)
            self.assertFalse(manager.maintenance)
            for _ in range(2):
                result = client.post('/api/system/restart/start',json={'force':True,'confirmed':True},headers=headers)
                self.assertEqual(result.status_code,200)
                self.assertEqual(result.json()['phase'],'starting')
            manager.spawn_worker.assert_called_once()
