"""监控限流回归：一次 rate_limited 不能被当成永久阻断。

修复「平台单一限流窗口」后，采集偶发的 429 应保持可重试：博主进入普通失败态、
保留 nextCheckAt，下一轮调度按计划重采；只有登录类与积分不足才阻断。
"""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory

from app.monitor import MonitorStore, normalize_douyin_user

SEC_UID = "MS4wLjABAAAAccccccccccccccccccccccccccccccccccccccccccc"


def _user():
    return normalize_douyin_user({"sec_uid": SEC_UID, "nickname": "限流回归"})


class MonitorRateLimitRetryTest(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.store = MonitorStore(Path(self._dir.name))
        self.blogger = self.store.upsert_blogger(_user())
        self.blogger_id = self.blogger["id"]

    def tearDown(self):
        self._dir.cleanup()

    def test_rate_limited_keeps_next_check_and_is_not_blocking(self):
        self.store.record_collection(self.blogger_id, status="failed",
                                     error="请求过于频繁，请稍后重试。", error_code="rate_limited")
        collection = self.store.get_blogger(self.blogger_id)["collection"]
        self.assertEqual(collection["lastErrorCode"], "rate_limited")
        self.assertIn(collection["status"], ("failed", "idle"), "限流应是普通失败态，不是登录阻断")
        self.assertTrue(collection["nextCheckAt"], "限流后必须保留下一次采集时间，不能永久阻断")

    def test_failed_and_partial_follow_normal_interval(self):
        for interval in (60, 360, 1440):
            for status in ("failed", "partial", "success"):
                with self.subTest(interval=interval, status=status):
                    self.store.follow("acc", self.blogger_id, interval_minutes=interval)
                    end = datetime(2026, 10, 5, 11, 42, tzinfo=timezone.utc)
                    with patch("app.monitor.now_iso", return_value=end.isoformat()):
                        self.store.record_collection(self.blogger_id, status=status)
                    record = self.store.get_blogger(self.blogger_id)["collection"]
                    due = datetime.fromisoformat(record["nextCheckAt"])
                    self.assertGreater(due, end)
                    self.assertLessEqual(due, end + timedelta(minutes=interval))
                    self.assertEqual(self.store.due_bloggers(now=due - timedelta(seconds=1)), [])
                    self.assertEqual(self.store.due_bloggers(now=due), [self.blogger_id])

    @patch.dict("os.environ", {"FEIYU_MONITOR_PHASE_ENABLED": "0"})
    def test_legacy_failure_waits_full_interval_then_recovers_across_days(self):
        self.store.follow("acc", self.blogger_id, interval_minutes=60)
        end = datetime(2026, 10, 5, 11, 42, tzinfo=timezone.utc)
        data = self.store._read()
        data["bloggers"][self.blogger_id]["collection"].update(
            status="failed", lastAttemptAt=end.isoformat(), nextCheckAt=end.isoformat())
        self.store._write(data)
        self.assertEqual(self.store.due_bloggers(now=end + timedelta(minutes=59)), [])
        self.assertEqual(self.store.due_bloggers(now=end + timedelta(hours=1)), [self.blogger_id])
        self.assertEqual(self.store.due_bloggers(now=end + timedelta(days=1)), [self.blogger_id])
        self.store.mark_collect_started(self.blogger_id)
        self.assertEqual(self.store.due_bloggers(now=end + timedelta(days=1)), [])

    def test_repeated_failure_then_success_clears_error_and_reschedules(self):
        self.store.follow("acc", self.blogger_id, interval_minutes=60)
        end = datetime(2026, 10, 5, 11, 42, tzinfo=timezone.utc)
        for index, status in enumerate(("failed", "failed", "success")):
            stamp = end + timedelta(hours=index)
            self.store.mark_collect_started(self.blogger_id)
            with patch("app.monitor.now_iso", return_value=stamp.isoformat()):
                self.store.record_collection(self.blogger_id, status=status,
                    error="network" if status == "failed" else "",
                    error_code="upstream_unavailable" if status == "failed" else "")
            due = datetime.fromisoformat(self.store.get_blogger(self.blogger_id)["collection"]["nextCheckAt"])
            self.assertEqual(self.store.due_bloggers(now=due - timedelta(seconds=1)), [])
            self.assertEqual(self.store.due_bloggers(now=due), [self.blogger_id])
        record = self.store.get_blogger(self.blogger_id)["collection"]
        self.assertEqual(record["lastError"], "")
        self.assertEqual(record["lastErrorCode"], "")

    def test_blocking_errors_and_disabled_follow_never_auto_retry(self):
        self.store.follow("acc", self.blogger_id, interval_minutes=60)
        later = datetime.now(timezone.utc) + timedelta(days=10)
        for status, code in (("auth_required", "permission_denied"),
                             ("insufficient_points", "insufficient_points"),
                             ("failed", "subscription_expired")):
            self.store.record_collection(self.blogger_id, status=status, error_code=code)
            self.assertEqual(self.store.due_bloggers(now=later), [])
        self.store.record_collection(self.blogger_id, status="failed")
        self.store.update_follow("acc", self.blogger_id, {"enabled": False})
        self.assertEqual(self.store.due_bloggers(now=later), [])

    def test_auth_required_still_blocks(self):
        self.store.record_collection(self.blogger_id, status="auth_required",
                                     error="请先登录后再使用该功能。", error_code="needs_relogin")
        collection = self.store.get_blogger(self.blogger_id)["collection"]
        self.assertEqual(collection["nextCheckAt"], "", "登录类阻断仍应停止自动采集")


if __name__ == "__main__":
    unittest.main()

