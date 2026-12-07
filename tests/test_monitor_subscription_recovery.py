"""续订后的监控恢复：历史阻断、余额校验、身份隔离与重试节流。"""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock

from app.monitor import MonitorStore, normalize_douyin_user


class RecoveryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = MonitorStore(Path(self.tmp.name))
        self.blogger = self.store.upsert_blogger(normalize_douyin_user({'sec_uid': 'recovery', 'nickname': 'test'}))['id']
        self.store.follow('account', self.blogger)
        self.block()

    def block(self, code='insufficient_points', status='insufficient_balance'):
        self.store.record_collection(self.blogger, status=status, error='积分不足，请先订阅套餐。', error_code=code)

    def test_old_block_recovers_in_future_and_survives_restart(self):
        self.assertEqual(self.store.due_bloggers(), [])
        self.assertEqual(self.store.release_subscription_blocks('100'), 1)
        self.assertEqual(self.store.due_bloggers(), [])
        due = datetime.fromisoformat(self.store.get_blogger(self.blogger)['collection']['nextCheckAt'])
        self.assertEqual(self.store.due_bloggers(now=due), [self.blogger])
        reloaded = MonitorStore(Path(self.tmp.name))
        self.assertEqual(reloaded.get_blogger(self.blogger)['collection']['lastError'], '')
        self.assertEqual(reloaded.account_blogger_ids('account'), [self.blogger])

    def test_retry_cooldown_persists_but_new_credit_can_recover(self):
        now = datetime.now(timezone.utc)
        self.store.release_subscription_blocks('100', now=now)
        self.block()
        self.assertEqual(self.store.release_subscription_blocks('100', now=now + timedelta(minutes=1)), 0)
        self.assertEqual(MonitorStore(Path(self.tmp.name)).release_subscription_blocks('100', now=now + timedelta(minutes=2)), 0)
        self.assertEqual(self.store.release_subscription_blocks('200', now=now + timedelta(minutes=2)), 1)
        self.block()
        self.assertEqual(self.store.release_subscription_blocks('200', now=now + timedelta(minutes=18)), 1)

    def test_only_subscription_errors_are_released(self):
        for code in ('permission_denied', 'needs_relogin', 'platform_mode_required'):
            self.block(code)
            self.assertEqual(self.store.release_subscription_blocks('100'), 0)
        for day, code in enumerate(('subscription_required', 'subscription_expired', ''), 1):
            self.block(code)
            self.assertEqual(self.store.release_subscription_blocks('100', now=datetime.now(timezone.utc) + timedelta(days=day)), 1)

    def test_disabled_monitor_does_not_collect(self):
        self.store.save_settings({'collectEnabled': False})
        self.store.release_subscription_blocks('100')
        self.assertEqual(self.store.due_bloggers(), [])

    async def test_platform_validation_and_identity_guard(self):
        from app.monitor_recovery import MonitorSubscriptionRecovery
        service = Mock(mode='live')
        service.session_view.return_value = {'loggedIn': True}
        service.payment_owner.return_value = 'owner'
        service.balance = AsyncMock(return_value={'available': '100'})
        service.subscription = AsyncMock(return_value={'status': 'active'})
        recovery = MonitorSubscriptionRecovery()
        await asyncio.gather(*(recovery.check(self.store, service) for _ in range(5)))
        service.balance.assert_awaited_once()
        self.assertEqual(self.store.due_bloggers(), [])
        due = datetime.fromisoformat(self.store.get_blogger(self.blogger)['collection']['nextCheckAt'])
        self.assertEqual(self.store.due_bloggers(now=due), [self.blogger])
        for balance, status in [('0', 'active'), ('0', 'expired')]:
            self.block()
            service.balance.return_value = {'available': balance}
            service.subscription.return_value = {'status': status}
            await MonitorSubscriptionRecovery().check(self.store, service)
            self.assertEqual(self.store.due_bloggers(), [])
        service.subscription.return_value = {'status': 'active'}
        service.payment_owner.side_effect = ['owner', 'other']
        await MonitorSubscriptionRecovery().check(self.store, service)
        self.assertEqual(self.store.due_bloggers(), [])

    async def test_trial_balance_recovers_without_subscription(self):
        from app.monitor_recovery import MonitorSubscriptionRecovery
        service = Mock(mode='live')
        service.session_view.return_value = {'loggedIn': True}
        service.payment_owner.return_value = 'owner'
        service.balance = AsyncMock(return_value={'available': '100', 'trialAvailable': '100'})
        service.subscription = AsyncMock(return_value={'status': 'none'})
        await MonitorSubscriptionRecovery().check(self.store, service)
        self.assertEqual(self.store.due_bloggers(), [])
        due = datetime.fromisoformat(self.store.get_blogger(self.blogger)['collection']['nextCheckAt'])
        self.assertEqual(self.store.due_bloggers(now=due), [self.blogger])

    async def test_network_failure_keeps_block(self):
        from app.monitor_recovery import MonitorSubscriptionRecovery
        service = Mock(mode='live')
        service.session_view.return_value = {'loggedIn': True}
        service.payment_owner.return_value = 'owner'
        service.balance = AsyncMock(side_effect=OSError('offline'))
        await MonitorSubscriptionRecovery().check(self.store, service)
        self.assertEqual(self.store.due_bloggers(), [])

    async def test_scheduler_and_overview_use_recovery(self):
        from unittest.mock import patch
        from app import main
        from app.monitor_recovery import MonitorSubscriptionRecovery
        service = Mock(mode='live')
        service.session_view.return_value = {'loggedIn': True, 'phone': 'masked', 'paymentOwner': 'owner'}
        service.payment_owner.return_value = 'owner'
        service.balance = AsyncMock(return_value={'available': '100'})
        service.subscription = AsyncMock(return_value={'status': 'active'})
        service.plans = AsyncMock(return_value={'items': []})
        with patch.object(main, 'monitor_store', self.store), \
             patch.object(main, '_subscription_service', return_value=service), \
             patch.object(main, '_monitor_subscription_recovery', MonitorSubscriptionRecovery()), \
             patch.object(main, '_workbench_ready', return_value=True), \
             patch.object(main, '_start_monitor_collection') as start, \
             patch.object(main, '_check_monitor_ai_schedule', new=AsyncMock()):
            await main._check_monitor_schedule()
            start.assert_not_called()
            self.block()
            service.balance.return_value = {'available': '200'}
            result = await main.get_subscription_overview()
            self.assertEqual(result['points']['available'], '200')
            self.assertEqual(self.store.due_bloggers(), [])
            due = datetime.fromisoformat(self.store.get_blogger(self.blogger)['collection']['nextCheckAt'])
            self.assertEqual(self.store.due_bloggers(now=due), [self.blogger])
            self.store.update_follow('account', self.blogger, {'enabled': False})
            self.assertEqual(self.store.due_bloggers(), [])

    async def test_concurrent_checks_share_one_read_and_never_release_active_work(self):
        from app.monitor_recovery import MonitorSubscriptionRecovery
        service = Mock(mode='live')
        service.session_view.return_value = {'loggedIn': True}
        service.payment_owner.return_value = 'owner'
        started, finish = asyncio.Event(), asyncio.Event()
        async def balance():
            started.set()
            await finish.wait()
            return {'available': '100'}
        service.balance = AsyncMock(side_effect=balance)
        service.subscription = AsyncMock(return_value={'status': 'active'})
        recovery = MonitorSubscriptionRecovery()
        # Fail at the prerequisite rather than wait forever if error normalization loses the block.
        self.assertTrue(self.store.has_subscription_blocks())
        tasks = [asyncio.create_task(recovery.check(self.store, service)) for _ in range(3)]
        await started.wait()
        self.store.mark_collect_started(self.blogger)
        finish.set()
        await asyncio.gather(*tasks)
        service.balance.assert_awaited_once()
        self.assertEqual(self.store.get_blogger(self.blogger)['collection']['status'], 'running')

    async def test_failed_reads_are_throttled_and_mock_mode_is_ignored(self):
        from app.monitor_recovery import MonitorSubscriptionRecovery
        service = Mock(mode='live')
        service.session_view.return_value = {'loggedIn': True}
        service.payment_owner.return_value = 'owner'
        service.balance = AsyncMock(side_effect=OSError('offline'))
        recovery = MonitorSubscriptionRecovery()
        await recovery.check(self.store, service)
        await recovery.check(self.store, service)
        service.balance.assert_awaited_once()
        service.mode = 'mock'
        await MonitorSubscriptionRecovery().check(self.store, service)
        service.balance.assert_awaited_once()
