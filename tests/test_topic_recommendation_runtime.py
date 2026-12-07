"""Unified orchestration uses local account-owned inputs and resumable paid tasks."""
import asyncio
from datetime import datetime, timezone
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from app.monitor import MonitorStore
from app.radar import RadarStore
from app.review import ReviewStore
from app.workspace import WorkspaceStore
from app.topic_recommendations import TopicRecommendationStore
from app.topic_recommendation_runtime import TopicRecommendationRuntime, TZ


async def run_io(fn, *args, **kwargs):
    return fn(*args, **kwargs)


class RecommendationRuntimeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        pause = patch("app.topic_recommendation_availability.TOPIC_RECOMMENDATIONS_PAUSED", False)
        pause.start()
        self.addCleanup(pause.stop)
        self.temp = TemporaryDirectory()
        root = Path(self.temp.name)
        workspace = WorkspaceStore(root, root / 'downloads')
        self.a = workspace.create_account('A', 'both')['id']
        self.b = workspace.create_account('B', 'both')['id']
        self.client = SimpleNamespace(suggest_topic_recommendations=AsyncMock(return_value=[]))
        self.h = SimpleNamespace(
            workspace_store=workspace, monitor_store=MonitorStore(root), radar_store=RadarStore(root),
            review_store=ReviewStore(root), topic_recommendation_store=TopicRecommendationStore(root),
            task_store=Mock(), run_io=run_io, _monitor_ai_jobs={}, _radar_ai_jobs={},
            _monitor_jobs={}, _radar_jobs={}, _run_monitor_recommendation=AsyncMock(),
            _text_service_client=Mock(return_value=self.client), _workbench_service=Mock(return_value=object()),
            _business_context=AsyncMock(return_value={}), _workbench_ready=Mock(return_value=True),
            logger=logging.getLogger('recommendation-test'),
        )
        self.runtime = TopicRecommendationRuntime(lambda: self.h)
        self.runtime.ensure(self.a)
        self.runtime.ensure(self.b)
        self.runtime.ensure("unclassified")
        self.h.topic_recommendation_store.update_settings("unclassified", {"aiEnabled": False})

    async def asyncTearDown(self):
        await self.runtime.stop()
        self.temp.cleanup()

    def test_overview_setup_is_account_scoped(self):
        setup = self.runtime.overview(self.a)['summary']['setup']
        self.assertFalse(setup['profileReady'])
        self.assertEqual(setup['keywordCount'], 0)
        self.assertEqual(setup['bloggerCount'], 0)
        self.assertEqual(setup['workCount'], 0)
        self.h.radar_store.add_keyword(self.a, 'AI 工具')
        self.assertEqual(self.runtime.overview(self.a)['summary']['setup']['keywordCount'], 1)
        self.assertEqual(self.runtime.overview(self.b)['summary']['setup']['keywordCount'], 0)

    def subscription_service(self, available='100', status='active'):
        service = Mock(mode='live')
        service.session_view.return_value = {'loggedIn': True}
        service.payment_owner.return_value = 'owner'
        service.balance = AsyncMock(return_value={'available': available})
        service.business_client.return_value.quote = AsyncMock(return_value={'pointsAmount': '1', 'quoteId': 'free-quote'})
        service.subscription = AsyncMock(return_value={'status': status})
        self.h._subscription_service = Mock(return_value=service)
        return service

    async def test_notice_uses_current_entitlements_without_changing_history(self):
        service = self.subscription_service()
        self.runtime.store.set_job(self.a, 'failed', error='积分不足，请先订阅套餐。', errorCode='insufficient_points')
        before = self.runtime.store.get(self.a)
        for available, status, expected in [
            ('0', 'active', '积分已用完，请订阅积分套餐'),
            ('100', 'active', ''),
            ('100', 'expired', ''),
            ('100', 'none', ''),
        ]:
            service.balance.return_value = {'available': available}
            service.subscription.return_value = {'status': status}
            result = await self.runtime.overview_with_notice(self.a)
            self.assertEqual(result['notice'], expected)
            self.assertEqual(self.runtime.store.get(self.a), before)
        self.client.suggest_topic_recommendations.assert_not_awaited()

    async def test_notice_failure_identity_and_legacy_errors(self):
        service = self.subscription_service()
        original = '积分不足，请订阅积分套餐'
        self.runtime.store.set_job(self.a, 'failed', error=original, errorCode='insufficient_points')
        self.assertEqual((await self.runtime.overview_with_notice(self.a))['notice'], '')
        service.balance.side_effect = OSError('offline')
        self.assertEqual((await self.runtime.overview_with_notice(self.a))['notice'], original)
        service.balance.side_effect = None
        service.payment_owner.side_effect = ['owner', 'other']
        self.assertEqual((await self.runtime.overview_with_notice(self.a))['notice'], original)
        service.payment_owner.side_effect = None
        service.session_view.return_value = {'loggedIn': False}
        self.assertEqual((await self.runtime.overview_with_notice(self.a))['notice'], original)

    async def test_notice_does_not_hide_other_errors_or_newer_job(self):
        service = self.subscription_service()
        for code, message in [('permission_denied', '积分不足，请先订阅套餐。'), ('status_pending', '结果尚未确认'), ('', '网络错误')]:
            self.runtime.store.set_job(self.a, 'failed', error=message, errorCode=code)
            self.assertEqual((await self.runtime.overview_with_notice(self.a))['notice'], message)
        self.assertEqual(service.balance.await_count, 3)
        self.runtime.store.set_job(self.a, 'failed', error='积分不足，请先订阅套餐。', errorCode='insufficient_points')
        async def changed_balance():
            self.runtime.store.set_job(self.a, 'failed', error='新任务网络错误')
            return {'available': '100'}
        service.balance.side_effect = changed_balance
        self.assertEqual((await self.runtime.overview_with_notice(self.a))['notice'], '新任务网络错误')

    async def test_unknown_task_rights_are_independent_and_original_error_survives(self):
        service = self.subscription_service(available='0')
        self.runtime.store.set_job(self.a, 'unconfirmed', error='original timeout', errorCode='network_timeout')
        before = self.runtime.store.get(self.a)
        view = await self.runtime.overview_with_notice(self.a)
        self.assertEqual(view['notice'], '积分已用完，请订阅积分套餐')
        self.assertEqual(view['noticeAction'], 'subscribe')
        self.assertEqual(self.runtime.store.get(self.a), before)
        service.balance.return_value = {'available': '100'}
        view = await self.runtime.overview_with_notice(self.a)
        self.assertEqual(view['noticeCode'], 'status_pending')
        self.assertEqual(view['noticeAction'], '')
        await self.runtime.run(self.a, 'manual')
        self.assertEqual(self.runtime.store.get(self.a)['job']['error'], 'original timeout')
        self.assertEqual(self.runtime.store.get(self.a)['job']['errorCode'], 'network_timeout')
        self.client.suggest_topic_recommendations.assert_not_awaited()

    async def test_route_reports_finished_job_instead_of_forcing_running(self):
        from fastapi import FastAPI
        from httpx import AsyncClient, ASGITransport
        from app.topic_recommendation_routes import build_router
        self.subscription_service()
        self.h._require_account = AsyncMock()
        self.h._require_workbench = Mock()
        api = FastAPI()
        api.include_router(build_router(self.runtime))
        async def finish(account):
            self.runtime.store.set_job(account, 'skipped', error='输入未变化，已保留上次结果。')
            return 'started'
        with patch.object(self.runtime, 'start', side_effect=finish):
            async with AsyncClient(transport=ASGITransport(app=api), base_url='http://test') as client:
                result = await client.post('/api/topic-recommendations/generate', json={'accountId': self.a})
        self.assertEqual(result.json()['job']['status'], 'skipped')
        self.assertEqual(result.json()['notice'], '输入未变化，已保留上次结果。')

    async def test_preflight_compares_quote_and_handles_read_failure(self):
        service = self.subscription_service(available='0.5')
        view = await self.runtime.overview_with_notice(self.a, check_cost=True)
        self.assertEqual(view['notice'], '积分不足，请订阅积分套餐')
        self.assertEqual(view['noticeCode'], 'insufficient_points')
        from app.subscription import SubscriptionError
        service.business_client.return_value.quote.side_effect = SubscriptionError('insufficient_points')
        view = await self.runtime.overview_with_notice(self.a, check_cost=True)
        self.assertEqual(view['noticeCode'], 'insufficient_points')
        service.balance.side_effect = OSError('offline')
        view = await self.runtime.overview_with_notice(self.a, check_cost=True)
        self.assertEqual(view['noticeCode'], 'entitlements_unavailable')
        self.assertEqual(view['noticeAction'], '')
        self.client.suggest_topic_recommendations.assert_not_awaited()

    def test_set_job_clears_stale_error_code(self):
        self.runtime.store.set_job(self.a, 'failed', error='积分不足', errorCode='insufficient_points')
        self.runtime.store.set_job(self.a, 'failed', error='新的网络错误')
        self.assertEqual(self.runtime.store.get(self.a)['job']['errorCode'], '')
        self.runtime.store.set_job(self.a, 'failed', error='积分不足', errorCode='insufficient_points')
        self.runtime.store.set_job(self.a, 'running', error='')
        self.assertEqual(self.runtime.store.get(self.a)['job']['errorCode'], '')

    def add_work(self, account, ident='123', origin='monitor'):
        stamp = datetime.now(timezone.utc).isoformat()
        work = {'id': ident, 'title': '本账号作品', 'kind': 'video', 'platform': 'douyin',
                'shareUrl': f'https://www.douyin.com/video/{ident}', 'publishedAt': stamp,
                'discoveredAt': stamp, 'metrics': {'likes': 30, 'comments': 3, 'shares': 2, 'collects': 1}}
        if origin == 'monitor':
            blogger = self.h.monitor_store.upsert_blogger({'secUserId': 'author-' + account, 'nickname': account})
            self.h.monitor_store.follow(account, blogger['id'])
            self.h.monitor_store.upsert_works(blogger['id'], [work], collected_at=stamp)
        else:
            keyword = self.h.radar_store.add_keyword(account, '关键词-' + account)
            self.h.radar_store.upsert_works(keyword['id'], [work], source='search', collected_at=stamp)
        return work

    async def test_no_candidate_skips_without_paid_client(self):
        await self.runtime.run(self.a, 'manual')
        self.assertEqual(self.h.topic_recommendation_store.get(self.a)['job']['status'], 'skipped')
        self.h._text_service_client.assert_not_called()

    async def test_empty_hook_library_can_generate_content_topics(self):
        self.add_work(self.a)
        for hook in self.h.workspace_store.list_writing_assets(self.a)['hooks']:
            self.h.workspace_store.delete_account_writing_asset(self.a, hook['id'])
        await self.runtime.run(self.a, 'manual')
        self.assertEqual(self.h.topic_recommendation_store.get(self.a)['job']['status'], 'succeeded')
        self.assertNotIn('hooks', self.runtime.prepare(self.a)['context'])

    async def test_hook_edits_do_not_change_content_recommendation_inputs(self):
        self.add_work(self.a)
        before = self.runtime.prepare(self.a)['inputFingerprint']
        for hook in self.h.workspace_store.list_writing_assets(self.a)['hooks']:
            self.h.workspace_store.delete_account_writing_asset(self.a, hook['id'])
        self.assertEqual(before, self.runtime.prepare(self.a)['inputFingerprint'])

    async def test_prepare_deduplicates_source_identity_and_isolates_accounts(self):
        self.add_work(self.a, origin='monitor')
        self.add_work(self.a, origin='radar')
        self.add_work(self.b, '999', origin='radar')
        works = self.runtime.works(self.a)
        self.assertEqual([w['id'] for w in works], ['douyin:123'])
        self.assertEqual(set(works[0]['sources']), {'monitor', 'radar'})
        self.assertEqual(len(works[0]['sourceRecords']), 2)
        prepared = self.runtime.prepare(self.a)
        self.assertEqual([w['id'] for w in prepared['context']['works']], ['douyin:123'])
        self.assertEqual(prepared['context']['account']['id'], self.a)
        self.assertEqual([w['id'] for w in self.runtime.works(self.b)], ['douyin:999'])

    async def test_settings_sources_filter_inputs(self):
        self.add_work(self.a, '123', 'monitor')
        self.add_work(self.a, '456', 'radar')
        self.h.topic_recommendation_store.update_settings(self.a, {'sources': {'monitor': False, 'radar': True}})
        self.assertEqual([w['id'] for w in self.runtime.prepare(self.a)['context']['works']], ['douyin:456'])

    async def test_concurrent_starts_share_one_task(self):
        gate = asyncio.Event()
        async def pending(*args):
            await gate.wait()
        with patch.object(self.runtime, 'run', new=AsyncMock(side_effect=pending)) as run:
            results = await asyncio.gather(*(self.runtime.start(self.a) for _ in range(8)))
            self.assertEqual(results.count('started'), 1)
            self.assertEqual(results.count('running'), 7)
            await asyncio.sleep(0)
            run.assert_awaited_once()
            gate.set()
            await self.runtime.jobs[self.a]

    async def test_unknown_submission_is_not_resubmitted(self):
        self.h.topic_recommendation_store.set_job(self.a, 'unconfirmed')
        await self.runtime.run(self.a, 'manual')
        self.h._text_service_client.assert_not_called()
        self.assertEqual(self.h.topic_recommendation_store.get(self.a)['job']['status'], 'unconfirmed')

    async def test_pending_task_uses_frozen_inputs_and_resume_id(self):
        self.add_work(self.a)
        prepared = self.runtime.prepare(self.a)
        self.h.topic_recommendation_store.set_job(self.a, 'pending', taskId='paid-task-1', prepared=prepared)
        async def suggest(context):
            await self.client._platform(prompt='resume original task')
            return []
        self.client.suggest_topic_recommendations.side_effect = suggest
        with patch('app.topic_recommendation_runtime.workbench.generate_text_result', new=AsyncMock(return_value='[]')) as transport, patch.object(self.runtime, 'prepare', side_effect=AssertionError('must not regenerate recovery input')):
            await self.runtime.run(self.a, 'reconcile')
        self.assertEqual(transport.await_args.kwargs['resume_task_id'], 'paid-task-1')
        self.client.suggest_topic_recommendations.assert_awaited_once_with(prepared['context'])
        self.assertEqual(self.h.topic_recommendation_store.get(self.a)['job']['status'], 'succeeded')

    async def test_schedule_respects_account_time_enabled_and_daily_attempt(self):
        self.h.topic_recommendation_store.update_settings(self.a, {'aiEnabled': True, 'aiDailyTime': '11:00'})
        self.h.topic_recommendation_store.update_settings(self.b, {'aiEnabled': False, 'aiDailyTime': '09:00'})
        with patch.object(self.runtime, 'start', new=AsyncMock()) as start:
            await self.runtime.schedule(datetime(2026, 10, 20, 10, 59, tzinfo=TZ))
            start.assert_not_awaited()
            await self.runtime.schedule(datetime(2026, 10, 20, 11, 0, tzinfo=TZ))
            start.assert_awaited_once_with(self.a, 'schedule')
            start.reset_mock()
            self.h.topic_recommendation_store.set_job(self.a, 'skipped', lastAttemptDay='2026-10-20')
            await self.runtime.schedule(datetime(2026, 10, 20, 12, 0, tzinfo=TZ))
            start.assert_not_awaited()

    async def test_overview_hides_private_recovery_payload(self):
        self.h.topic_recommendation_store.set_job(self.a, 'pending', taskId='private', prepared={'secret': 'prompt'})
        view = self.runtime.overview(self.a)
        self.assertNotIn('taskId', view['job'])
        self.assertNotIn('prepared', view['job'])
        self.assertEqual(self.h.topic_recommendation_store.get(self.a)['job']['taskId'], 'private')

    async def test_routes_account_ownership_settings_and_feed_dedup(self):
        from fastapi import FastAPI, HTTPException
        from httpx import AsyncClient, ASGITransport
        from app.topic_recommendation_routes import build_router
        async def require_account(aid):
            if aid not in {self.a, self.b}:
                raise HTTPException(404, '账号不存在')
        self.h._require_account = require_account
        self.h._require_workbench = Mock()
        api = FastAPI()
        api.include_router(build_router(self.runtime))
        self.add_work(self.a, origin='monitor')
        self.add_work(self.a, origin='radar')
        async with AsyncClient(transport=ASGITransport(app=api), base_url='http://test') as client:
            missing = await client.get('/api/topic-recommendations', params={'accountId': 'missing'})
            self.assertEqual(missing.status_code, 404)
            service = self.subscription_service(available='0')
            self.runtime.store.set_job(self.a, 'failed', error='积分不足，请先订阅套餐。', errorCode='insufficient_points')
            blocked = await client.get('/api/topic-recommendations', params={'accountId': self.a})
            self.assertEqual(blocked.json()['notice'], '积分已用完，请订阅积分套餐')
            before = self.runtime.store.get(self.a)
            rejected = await client.post('/api/topic-recommendations/generate', json={'accountId': self.a})
            self.assertEqual(rejected.json()['started'], 'blocked')
            self.assertEqual(rejected.json()['job']['status'], 'failed')
            self.assertEqual(rejected.json()['noticeAction'], 'subscribe')
            self.assertEqual(self.runtime.store.get(self.a), before)
            self.assertNotIn(self.a, self.runtime.jobs)
            service.balance.return_value = {'available': '100'}
            refreshed = await client.get('/api/topic-recommendations', params={'accountId': self.a})
            self.assertEqual(refreshed.json()['notice'], '')
            self.assertEqual(refreshed.json()['job']['errorCode'], 'insufficient_points')
            self.client.suggest_topic_recommendations.assert_not_awaited()
            feed = await client.get('/api/topic-recommendations/feed', params={'accountId': self.a})
            self.assertEqual(feed.status_code, 200)
            self.assertEqual(feed.json()['total'], 1)
            foreign = await client.get('/api/topic-recommendations/works/douyin:123', params={'accountId': self.b})
            self.assertEqual(foreign.status_code, 404)
            foreign_save = await client.post('/api/topic-recommendations/works/douyin:123/saved', json={'accountId': self.b, 'saved': True})
            self.assertEqual(foreign_save.status_code, 404)
            saved = await client.patch('/api/topic-recommendations/settings', json={
                'accountId': self.a, 'aiEnabled': False, 'aiDailyTime': '13:45', 'sources': {'radar': True}})
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(saved.json(), {'aiEnabled': False, 'aiDailyTime': '13:45', 'sources': {'monitor': False, 'radar': True}})
            invalid = await client.patch('/api/topic-recommendations/settings', json={
                'accountId': self.a, 'aiEnabled': True, 'aiDailyTime': '25:90', 'sources': {}})
            self.assertEqual(invalid.status_code, 422)
            self.assertTrue(self.h.topic_recommendation_store.get(self.b)['settings']['aiEnabled'])
            response = await client.get('/api/topic-recommendations/douyin:123/evidence', params={'accountId': self.b})
            self.assertEqual(response.status_code, 404)
        self.h._text_service_client.assert_not_called()

    async def test_adopted_source_excluded_without_affecting_other_accounts(self):
        self.add_work(self.a)
        self.h.workspace_store.create_topic(self.a, {
            'title': '已选作品', 'sourceRecommendationId': 'douyin:123',
            'sourceWorkIds': ['douyin:123'], 'sourceWork': {'id': 'douyin:123', 'platform': 'douyin'},
        })
        self.assertEqual(self.runtime.prepare(self.a)['context']['works'], [])
        self.assertEqual(self.h.workspace_store.list_topics(self.b)['items'], [])

    async def test_unchanged_inputs_skip_second_paid_request(self):
        self.add_work(self.a)
        await self.runtime.run(self.a, 'manual')
        self.assertEqual(self.h.topic_recommendation_store.get(self.a)['job']['status'], 'succeeded')
        await self.runtime.run(self.a, 'manual')
        self.assertEqual(self.h.topic_recommendation_store.get(self.a)['job']['status'], 'skipped')
        self.client.suggest_topic_recommendations.assert_awaited_once()

    async def test_legacy_unconfirmed_radar_does_not_start_new_paid_request(self):
        self.add_work(self.a)
        self.h.radar_store.set_recommendation_job(self.a, 'failed', error_code='status_pending')
        await self.runtime.run(self.a, 'manual')
        self.h._text_service_client.assert_not_called()
        self.assertEqual(self.h.topic_recommendation_store.get(self.a)['job']['status'], 'blocked')

    async def test_route_adoption_preserves_server_snapshot_and_is_account_owned(self):
        from fastapi import FastAPI, HTTPException
        from httpx import AsyncClient, ASGITransport
        from app.topic_recommendation_routes import build_router
        from app.main import _original_topic_fields
        self.add_work(self.a)
        prepared = self.runtime.prepare(self.a)
        hook = self.h.workspace_store.list_writing_assets(self.a)['hooks'][0]
        self.h.topic_recommendation_store.save(self.a, [{
            'sourceWorkId': 'douyin:123', 'hookId': hook['id'], 'section': 'today',
            'category': 'evergreen', 'title': '生成标题', 'reason': '参考作品主题符合定位',
            'relevance': 'direct', 'priority': 'primary',
            'angle': '从本账号体验切入', 'evidence': '基于标题及指标',
        }], prepared)
        async def require_account(aid):
            if aid not in {self.a, self.b}:
                raise HTTPException(404, '账号不存在')
        self.h._require_account = require_account
        self.h._original_topic_fields = _original_topic_fields
        api = FastAPI()
        api.include_router(build_router(self.runtime))
        async with AsyncClient(transport=ASGITransport(app=api), base_url='http://test') as client:
            foreign = await client.post('/api/topic-recommendations/douyin:123/topic', json={'accountId': self.b, 'title': '冒领'})
            self.assertEqual(foreign.status_code, 404)
            response = await client.post('/api/topic-recommendations/douyin:123/topic', json={'accountId': self.a, 'title': '确认标题'})
            self.assertEqual(response.status_code, 200, response.text)
            topic = response.json()['topic']
            self.assertEqual(topic['title'], '确认标题')
            self.assertFalse(topic.get('hook'))
            self.assertFalse(topic.get('hookId'))
            self.assertIn('本账号体验', topic['outline'])
            repeated = await client.post('/api/topic-recommendations/works/douyin:123/topic', json={'accountId': self.a, 'title': '再次添加'})
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertEqual(repeated.json()['topic']['id'], topic['id'])
            self.assertEqual(len(self.h.workspace_store.list_topics(self.a)['items']), 1)
            self.assertEqual(self.h.workspace_store.list_topics(self.b)['items'], [])

    async def test_ambiguous_submission_without_id_is_not_repaid(self):
        from app.text_service import TextServiceError
        self.add_work(self.a)
        async def suggest(context):
            await self.client._platform(scene='radar_topics')
        self.client.suggest_topic_recommendations.side_effect = suggest
        with patch('app.topic_recommendation_runtime.workbench.generate_text_result', new=AsyncMock(side_effect=TextServiceError('upstream_unavailable','连接中断'))) as transport:
            await self.runtime.run(self.a,'manual')
            self.assertEqual(self.h.topic_recommendation_store.get(self.a)['job']['status'],'unconfirmed')
            await self.runtime.run(self.a,'manual')
            transport.assert_awaited_once()

    async def test_disk_failure_after_paid_task_keeps_recovery(self):
        self.add_work(self.a)
        async def suggest(context):
            await self.client._platform(scene='radar_topics')
            return []
        async def transport(*args,**kwargs):
            await kwargs['on_created']('accepted-paid-task')
            return {}
        self.client.suggest_topic_recommendations.side_effect = suggest
        with patch('app.topic_recommendation_runtime.workbench.generate_text_result',new=AsyncMock(side_effect=transport)), patch.object(self.h.topic_recommendation_store,'save',side_effect=OSError('disk full')):
            await self.runtime.run(self.a,'manual')
        job=self.h.topic_recommendation_store.get(self.a)['job']
        self.assertEqual(job['status'],'pending')
        self.assertEqual(job['taskId'],'accepted-paid-task')
        self.assertTrue(job['prepared'])

    async def test_single_custom_legacy_time_wins_default_time(self):
        self.h.monitor_store.save_settings({'aiEnabled':True,'aiDailyTime':'10:30'})
        self.h.radar_store.save_settings({'aiEnabled':True,'aiDailyTime':'11:45'})
        # A new account migration must inherit the one explicit custom time.
        view=self.runtime.ensure('new-migration-test')
        self.assertEqual(view['settings']['aiDailyTime'],'11:45')
