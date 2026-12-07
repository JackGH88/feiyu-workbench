"""采集任务退出、超时和孤立 running 状态的回归测试。"""
import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch
from datetime import datetime, timedelta, timezone

from app import main
from app.monitor import MonitorStore, normalize_douyin_user


class MonitorLifecycleTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.store = MonitorStore(Path(self.tmp.name))
        self.id = self.store.upsert_blogger(normalize_douyin_user({'sec_uid': 'test-lifecycle', 'nickname': 'test'}))['id']
        self.store.follow('account', self.id, interval_minutes=60)
        self.patch = patch.object(main, 'monitor_store', self.store)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    async def test_unhandled_exit_clears_running_and_reschedules(self):
        async def crash(*args, **kwargs):
            self.store.mark_collect_started(self.id)
            raise RuntimeError('postprocessing failed')
        with patch.object(main, '_run_monitor_collection', side_effect=crash):
            await main._guard_monitor_collection(self.id, trigger='manual')
        state = self.store.get_blogger(self.id)['collection']
        self.assertEqual(state['status'], 'failed')
        due = datetime.fromisoformat(state['nextCheckAt'])
        self.assertEqual(self.store.due_bloggers(now=due - timedelta(seconds=1)), [])
        self.assertEqual(self.store.due_bloggers(now=due), [self.id])

    async def test_timeout_stops_running_without_immediate_resubmit(self):
        async def hang(*args, **kwargs):
            self.store.mark_collect_started(self.id)
            await asyncio.Event().wait()
        with patch.object(main, '_run_monitor_collection', side_effect=hang), patch.object(main, 'MONITOR_COLLECTION_TIMEOUT_SECONDS', 0.02):
            await main._guard_monitor_collection(self.id, trigger='manual')
        state = self.store.get_blogger(self.id)['collection']
        self.assertEqual(state['status'], 'failed')
        self.assertEqual(state['lastErrorCode'], 'status_pending')
        self.assertEqual(self.store.due_bloggers(), [])

    async def test_cancel_records_interruption_and_propagates(self):
        started = asyncio.Event()
        async def hang(*args, **kwargs):
            self.store.mark_collect_started(self.id)
            started.set()
            await asyncio.Event().wait()
        with patch.object(main, '_run_monitor_collection', side_effect=hang):
            task = asyncio.create_task(main._guard_monitor_collection(self.id, trigger='manual'))
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(self.store.get_blogger(self.id)['collection']['status'], 'failed')

    async def test_orphan_recovered_but_live_job_preserved(self):
        self.store.mark_collect_started(self.id)
        self.assertEqual(self.store.recover_orphaned_collections([self.id]), [])
        self.assertEqual(self.store.get_blogger(self.id)['collection']['status'], 'running')
        self.assertEqual(self.store.recover_orphaned_collections([]), [self.id])
        self.assertEqual(self.store.get_blogger(self.id)['collection']['status'], 'failed')
        self.assertEqual(self.store.due_bloggers(), [])

    async def test_scheduler_reconciles_before_checking_due(self):
        self.store.mark_collect_started(self.id)
        with patch.object(main, '_workbench_ready', return_value=True), patch.dict(main._monitor_jobs, {}, clear=True), patch.object(main, '_check_monitor_ai_schedule', new=AsyncMock()):
            await main._check_monitor_schedule()
        self.assertEqual(self.store.get_blogger(self.id)['collection']['status'], 'failed')


    async def test_normal_due_phase_survives_routine_recovery_before_dispatch(self):
        # Exercise the production order, including run_io, without network or paid jobs.
        for delay in (0, 60, 120):
            with self.subTest(delay=delay):
                self.store.record_collection(self.id, status="success")
                due = datetime.fromisoformat(self.store.get_blogger(self.id)["collection"]["nextCheckAt"])
                moment = due + timedelta(seconds=delay)

                class Clock(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

                order = []
                recover = self.store.recover_orphaned_collections
                check_due = self.store.due_bloggers

                def recovery(active):
                    order.append("recover")
                    return recover(active)

                def due_check():
                    order.append("due")
                    return check_due()

                with patch("app.monitor.datetime", Clock), \
                     patch.object(self.store, "recover_orphaned_collections", side_effect=recovery), \
                     patch.object(self.store, "due_bloggers", side_effect=due_check), \
                     patch.object(main, "_workbench_ready", return_value=True), \
                     patch.dict(main._monitor_jobs, {}, clear=True), \
                     patch.object(main, "_subscription_service", return_value=object()), \
                     patch.object(main._monitor_subscription_recovery, "check", new=AsyncMock()), \
                     patch.object(main, "_check_monitor_ai_schedule", new=AsyncMock()), \
                     patch.object(main, "_start_monitor_collection") as start:
                    await main._check_monitor_schedule()
                self.assertEqual(order, ["recover", "due"])
                start.assert_called_once_with(self.id, trigger="schedule")
                self.assertEqual(self.store.get_blogger(self.id)["collection"]["nextCheckAt"], due.isoformat())

    async def test_startup_spreads_due_phase_then_routine_tick_dispatches_future_phase(self):
        self.store.record_collection(self.id, status="success")
        due = datetime.fromisoformat(self.store.get_blogger(self.id)["collection"]["nextCheckAt"])
        moment = due

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

        with patch("app.monitor.datetime", Clock), \
             patch.object(main, "_workbench_ready", return_value=True), \
             patch.dict(main._monitor_jobs, {}, clear=True), \
             patch.object(main, "_subscription_service", return_value=object()), \
             patch.object(main._monitor_subscription_recovery, "check", new=AsyncMock()), \
             patch.object(main, "_check_monitor_ai_schedule", new=AsyncMock()), \
             patch.object(main, "_start_monitor_collection") as start:
            self.store.reset_running()
            future = datetime.fromisoformat(self.store.get_blogger(self.id)["collection"]["nextCheckAt"])
            self.assertGreater(future, moment)
            self.assertLessEqual(future, moment + timedelta(hours=1))
            await main._check_monitor_schedule()
            start.assert_not_called()
            moment = future
            await main._check_monitor_schedule()
            start.assert_called_once_with(self.id, trigger="schedule")
