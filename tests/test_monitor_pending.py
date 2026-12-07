
from text_transport import make_text_client
from contextlib import contextmanager
from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from app import main, workbench
from app.monitor import MonitorStore
from app.radar import RadarStore
from app.topic_recommendations import TopicRecommendationStore
from app.topic_recommendation_runtime import TopicRecommendationRuntime
from app.subscription import SubscriptionError


class MonitorPendingTest(IsolatedAsyncioTestCase):
    def setUp(self):
        # Even legacy-only tests must never write through the global unified store.
        self._unified_temp = TemporaryDirectory()
        self.addCleanup(self._unified_temp.cleanup)
        self._unified_store_patch = patch.object(main, 'topic_recommendation_store', TopicRecommendationStore(Path(self._unified_temp.name)))
        self._unified_store_patch.start()
        self.addCleanup(self._unified_store_patch.stop)

    @contextmanager
    def isolated_scheduler(self, monitor, folder):
        async def run_io(fn, *args, **kwargs):
            return fn(*args, **kwargs)
        host = SimpleNamespace(
            monitor_store=monitor, radar_store=RadarStore(Path(folder)),
            topic_recommendation_store=main.topic_recommendation_store,
            workspace_store=SimpleNamespace(list_accounts=lambda: [{'id': 'a'}]),
            run_io=run_io, _workbench_ready=lambda: True,
            _monitor_jobs={}, _radar_jobs={},
        )
        runtime = TopicRecommendationRuntime(lambda: host)
        runtime.ensure('a')
        runtime.store.update_settings('a', {'aiEnabled': False})
        with patch.object(main, 'topic_recommendation_runtime', runtime), patch.object(runtime, 'start', new=AsyncMock()) as start:
            yield runtime, start

    @staticmethod
    def original_item(title="旧建议"):
        return {"title": title, "schemaVersion": 2, "sourceWorkId": "old-work",
                "sourceWork": {"id": "old-work", "title": title}}

    async def test_unconfirmed_task_without_id_is_not_automatically_resubmitted(self):
        with TemporaryDirectory() as folder:
            store = MonitorStore(Path(folder))
            store.save_recommendation('a', items=[self.original_item()], window={}, inputs={}, schema_version=2)
            store.set_recommendation_job('a', 'failed', error='任务仍在处理中，请稍后继续查询。', error_code='status_pending')
            store.reset_running()
            view = store.get_recommendation('a')
            self.assertEqual(view['status'], 'unconfirmed')
            self.assertNotIn('仍在处理中', view['error'])
            self.assertEqual(view['items'][0]['title'], '旧建议')
            with self.isolated_scheduler(store, folder) as (runtime, start):
                await main._check_monitor_ai_schedule()
                start.assert_not_awaited()

    async def test_legacy_pending_context_is_cleared_before_recovery(self):
        with TemporaryDirectory() as folder:
            store = MonitorStore(Path(folder))
            data = store._read()
            bucket = store._account(data, 'a')
            bucket['recommendation'] = {'items': [{'title': '旧生成标题'}]}
            bucket['recommendationJob'] = {'status': 'pending', 'taskId': 'legacy-task',
                                           'prepared': {'context': {'hookLibrary': []}}}
            store._write(data)
            self.assertEqual(store.recommendation_recovery('a'), {})
            report = store.migrate_original_recommendations()
            self.assertTrue(Path(report['backupPath']).exists())
            self.assertEqual(store.recommendation_recovery('a'), {})
            self.assertEqual(store.get_recommendation('a')['items'], [])
            self.assertNotIn('taskId', store._read()['accounts']['a']['recommendationJob'])
            with self.isolated_scheduler(store, folder) as (runtime, start):
                await main._check_monitor_ai_schedule()
                start.assert_not_awaited()

    async def test_resume_text_only_queries_existing_task(self):
        client = Mock()
        client.task = AsyncMock(return_value={'status': 'succeeded'})
        client.task_result = AsyncMock(return_value={'result': {'content': 'result'}})
        service = Mock()
        service.business_client.return_value = client
        result = await workbench.generate_text_result(service, scene='radar_topics', messages=[], resume_task_id='existing')
        self.assertEqual(result['content'], 'result')
        client.text.assert_not_called()
        client.quote.assert_not_called()
        client.task.assert_awaited_with('existing')

    async def test_created_task_is_saved_before_poll_timeout(self):
        client = Mock()
        client.quote = AsyncMock(return_value={'quoteId': 'q', 'pointsAmount': '1'})
        client.text = AsyncMock(return_value={'id': 'saved-task'})
        service = Mock()
        service.business_client.return_value = client
        saved = []
        async def remember(task_id):
            saved.append(task_id)
        async def timeout(*args):
            self.assertEqual(saved, ['saved-task'])
            raise SubscriptionError('status_pending')
        with patch.object(workbench, '_finish', side_effect=timeout):
            with self.assertRaises(SubscriptionError):
                await workbench.generate_text_result(service, scene='radar_topics', messages=[], on_created=remember)

    async def test_timeout_restart_and_reconcile_preserve_context_without_resubmission(self):
        from app.text_service import TextClient
        import json
        prepared = {'schemaVersion': 2, 'works': [{'id': 'w', 'title': '素材'}], 'window': {}, 'inputs': {}, 'analysis': {},
                    'context': {'monitorWorks': [{'id': 'w', 'title': '素材'}], 'review': {'works': []}}}
        item = {'relevance': 'direct', 'sourceWorkId': 'w', 'title': '模型改写应被忽略', 'reason': '适合入门', 'angle': '评估上手成本', 'evidence': '监控作品标题', 'priority': 'worth',
                'reviewEvidence': '缺少历史数据', 'references': ['w'], 'reviewReferences': []}
        remote = Mock()
        remote.quote = AsyncMock(return_value={'quoteId': 'q', 'pointsAmount': '1'})
        remote.text = AsyncMock(return_value={'id': 'one-task'})
        remote.task = AsyncMock(return_value={'status': 'succeeded'})
        remote.task_result = AsyncMock(return_value={'result': {'content': json.dumps({'items': [item]})}})
        service = Mock()
        service.business_client.return_value = remote
        with TemporaryDirectory() as folder:
            store = MonitorStore(Path(folder))
            store.save_recommendation('a', items=[self.original_item()], window={}, inputs={}, schema_version=2)
            with patch.object(main, 'monitor_store', store), patch.object(main, '_workbench_service', return_value=service), patch.object(main, '_business_context', AsyncMock(return_value={})), patch.object(main, '_attach_original_topic_states', AsyncMock()), patch.object(main, '_text_service_client', side_effect=lambda: make_text_client()), patch.object(main, '_monitor_recommendation_context', AsyncMock(return_value=prepared)) as context:
                with patch.object(workbench, 'poll_task', AsyncMock(side_effect=SubscriptionError('status_pending'))):
                    result = await main._run_monitor_recommendation('a')
                self.assertEqual(result['status'], 'pending')
                self.assertEqual(result['items'][0]['title'], '旧建议')
                store.reset_running()
                result = await main._run_monitor_recommendation('a', trigger='reconcile')
                self.assertEqual(result['status'], 'success')
                self.assertEqual(result['items'][0]['title'], '素材')
                self.assertEqual(result['items'][0]['schemaVersion'], 2)
                self.assertEqual(result['items'][0]['sourceWorkId'], 'w')
                self.assertEqual(remote.text.await_count, 1)
                self.assertEqual(context.await_count, 1)
                self.assertEqual(store.recommendation_recovery('a'), {})

    async def test_pending_reconciles_when_daily_generation_is_disabled(self):
        with TemporaryDirectory() as folder:
            store = MonitorStore(Path(folder))
            store.set_recommendation_job('a', 'running')
            store.remember_recommendation_task('a', 'existing', {'schemaVersion': 2, 'context': {'x': 1}})
            store.reset_running()
            self.assertEqual(store.get_recommendation('a')['status'], 'pending')
            self.assertEqual(MonitorStore(Path(folder)).recommendation_recovery('a')['taskId'], 'existing')
            with self.isolated_scheduler(store, folder) as (runtime, start):
                before = runtime.store.get('a')
                recovery = store.recommendation_recovery('a')
                with patch('app.topic_recommendation_availability.TOPIC_RECOMMENDATIONS_PAUSED', True):
                    await main._check_monitor_ai_schedule()
                start.assert_not_awaited()
                self.assertEqual(store.recommendation_recovery('a'), recovery)
                self.assertEqual(runtime.store.get('a'), before)
                with patch('app.topic_recommendation_availability.TOPIC_RECOMMENDATIONS_PAUSED', False):
                    await main._check_monitor_ai_schedule()
                start.assert_awaited_once_with('a', 'reconcile')
