import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from app.radar import RadarStore
from app.monitor import MonitorStore, normalize_douyin_user
from app.review import ReviewStore
from app.radar_trends import collect_trend
from app.creation_data import PlatformDataError


class AutomaticFailureStopTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_trend_stays_stopped_after_restart_and_next_day(self):
        with tempfile.TemporaryDirectory() as root:
            store = RadarStore(Path(root))
            store.add_keyword('a', 'AI')
            client = AsyncMock()
            client.business_context = {}
            client.query.side_effect = PlatformDataError('upstream_unavailable', '不可用')
            await collect_trend(store, client, 'AI', scheduled=True)
            store = RadarStore(Path(root))
            later = datetime.now(timezone.utc) + timedelta(days=2)
            self.assertEqual(store.trend_retry_keywords(now=later), [])
            with patch('app.radar_trends.current_time', return_value=later):
                result = await collect_trend(store, client, 'AI', scheduled=True)
                self.assertEqual(result['requests'], 0)
                await collect_trend(store, client, 'AI')
            self.assertEqual(client.query.await_count, 2)

    async def test_radar_failure_stops_while_monitor_retries_after_full_interval(self):
        with tempfile.TemporaryDirectory() as root:
            radar = RadarStore(Path(root))
            monitor = MonitorStore(Path(root))
            keyword = radar.add_keyword('a', 'AI')
            blogger = monitor.upsert_blogger(normalize_douyin_user({'sec_uid': 'MS4wLjABAAAAexample', 'nickname': 'test'}))
            monitor.follow('a', blogger['id'])
            later = datetime.now(timezone.utc) + timedelta(days=2)
            for status in ('failed', 'partial'):
                radar.record_collection(keyword['id'], status=status, error='不可用')
                monitor.record_collection(blogger['id'], status=status, error='不可用')
                self.assertEqual(RadarStore(Path(root)).due_keywords(now=later), [])
                reloaded_monitor = MonitorStore(Path(root))
                due = datetime.fromisoformat(reloaded_monitor.get_blogger(blogger["id"])["collection"]["nextCheckAt"])
                self.assertEqual(reloaded_monitor.due_bloggers(now=due - timedelta(seconds=1)), [])
                self.assertEqual(reloaded_monitor.due_bloggers(now=due), [blogger["id"]])
            radar.record_collection(keyword['id'], status='success')
            monitor.record_collection(blogger['id'], status='success')
            self.assertIn(keyword['id'], radar.due_keywords(now=later))
            self.assertIn(blogger['id'], monitor.due_bloggers(now=later))

    async def test_monitor_ai_failure_is_not_resubmitted_by_scheduler(self):
        import app.main as main
        with tempfile.TemporaryDirectory() as root:
            store = MonitorStore(Path(root))
            store.set_recommendation_job('a', 'failed', error='不可用')
            with patch.object(main, '_workbench_ready', return_value=True), \
                 patch.object(main, 'ai_due_at', return_value=True), \
                 patch.object(main, 'monitor_store', store), \
                 patch.object(store, 'account_blogger_ids', return_value=['b']), \
                 patch.object(main.workspace_store, 'list_accounts', return_value=[{'id': 'a'}]), \
                 patch.object(main, '_start_monitor_recommendation') as start:
                await main._check_monitor_ai_schedule()
                await main._check_monitor_ai_schedule()
            start.assert_not_called()

    async def test_review_failure_is_not_automatically_retried(self):
        with tempfile.TemporaryDirectory() as root:
            store = ReviewStore(Path(root))
            store.save_config('a', {'enabled': True})
            store.record_status('a', 'failed', '不可用')
            self.assertEqual(store.due_account_ids(now=datetime.now(timezone.utc) + timedelta(days=2)), [])

    async def test_radar_ai_failure_stays_stopped_next_day(self):
        with tempfile.TemporaryDirectory() as root:
            store = RadarStore(Path(root))
            store.add_keyword('a', 'AI')
            store.set_recommendation_job('a', 'failed', error='不可用')
            later = datetime.now(timezone.utc) + timedelta(days=2)
            with patch('app.radar.ai_due_at', return_value=True):
                self.assertEqual(RadarStore(Path(root)).schedule_snapshot(now=later)['aiAccounts'], [])

    async def test_transcription_rate_limit_obeys_poll_budget(self):
        from app.tasks import LocalTaskStore, _PlatformPollingTimeout
        from app.subscription import SubscriptionError
        client = AsyncMock()
        client.task.side_effect = SubscriptionError('rate_limited')
        with patch('app.tasks.PLATFORM_POLL_BUDGET_SECONDS', -1), \
             patch('app.tasks.asyncio.sleep', new_callable=AsyncMock) as sleep:
            # A second query is forbidden once the deadline has expired.
            client.task.side_effect = [SubscriptionError('rate_limited'), AssertionError('unbounded retry')]
            with self.assertRaises(_PlatformPollingTimeout):
                await LocalTaskStore._await_platform_task(None, client, None, 'T-test')
            sleep.assert_not_awaited()
