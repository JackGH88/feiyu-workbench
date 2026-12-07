"""已受理的采集优先于落盘的上一轮状态，避免重试时闪回失败。"""
import unittest
from unittest.mock import AsyncMock, Mock, patch
from app import main


class MonitorRetryStateTest(unittest.IsolatedAsyncioTestCase):
    async def test_active_job_overrides_stale_failed_snapshot(self):
        snapshot = {"items": [{"id": "b", "status": "failed", "lastError": "旧失败", "lastErrorCode": "upstream_unavailable"}]}
        with patch.object(main, "_require_account", new=AsyncMock()), \
             patch.object(main.monitor_store, "list_follows", return_value=snapshot), \
             patch.dict(main._monitor_jobs, {"b": Mock(done=Mock(return_value=False))}, clear=True):
            result = await main.list_monitor_bloggers("a")
        self.assertEqual(result["items"][0]["status"], "running")
        self.assertEqual(result["items"][0]["lastError"], "")
        self.assertEqual(result["items"][0]["lastErrorCode"], "")

    async def test_finished_job_keeps_actual_terminal_result(self):
        for status in ("failed", "success"):
            snapshot = {"items": [{"id": "b", "status": status, "lastError": "new" if status == "failed" else ""}]}
            with patch.object(main, "_require_account", new=AsyncMock()), \
                 patch.object(main.monitor_store, "list_follows", return_value=snapshot), \
                 patch.dict(main._monitor_jobs, {"b": Mock(done=Mock(return_value=True))}, clear=True):
                result = await main.list_monitor_bloggers("a")
            self.assertEqual(result["items"][0]["status"], status)
