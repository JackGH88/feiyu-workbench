"""封面生成接入创作服务平台：一个比例一个任务，成功/失败张数如实回报。"""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from app import workbench
from app.creation_image import (
    VARIANT_IMAGE_TO_IMAGE,
    VARIANT_TEXT_TO_IMAGE,
    CreationImageClient,
    CreationImageError,
)
from app.subscription import SubscriptionError


class FakePlatformClient:
    """回放平台封面任务：每个比例各自一次报价、一次提交。"""

    def __init__(self, *, views=None, results=None, error=None):
        self.submits: list = []
        self.uploads: list = []
        self._views = list(views or [])
        self._results = list(results or [])
        self._error = error
        self._task_seq = 0
        self._view_index = 0
        self._result_index = 0

    async def quote(self, **kwargs):
        if self._error is not None and self._error[0] == "quote":
            raise SubscriptionError(self._error[1])
        return {"quoteId": "Q-%s" % kwargs.get("service_id"), "pointsAmount": "6.000"}

    async def image(self, **kwargs):
        self.submits.append(kwargs)
        if self._error is not None and self._error[0] == "image":
            raise SubscriptionError(self._error[1])
        self._task_seq += 1
        return {"id": "IMG-%d" % self._task_seq, "status": "queued", "settlementStatus": "frozen"}

    async def task(self, task_id):
        index = min(self._view_index, len(self._views) - 1) if self._views else 0
        self._view_index += 1
        view = dict(self._views[index]) if self._views else {"id": task_id, "status": "succeeded"}
        view.setdefault("id", task_id)
        return view

    async def task_result(self, task_id):
        index = min(self._result_index, len(self._results) - 1) if self._results else 0
        self._result_index += 1
        payload = dict(self._results[index]) if self._results else {}
        payload.setdefault("taskId", task_id)
        return payload

    async def upload_file(self, path, **_kwargs):
        self.uploads.append(str(path))
        return {"id": "UP-%d" % len(self.uploads)}

    async def download_asset(self, _path, target):
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_bytes(b"image-bytes")
        return Path(target)


class FakeService:
    """最小会话门面：只暴露封面客户端需要的方法。"""

    def __init__(self, client):
        self._client = client

    def business_client(self):
        return self._client


def _client(**kwargs):
    platform = FakePlatformClient(**kwargs)
    return CreationImageClient(FakeService(platform)), platform


class CoverImageClientTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # 轮询在测试里不等待：第一次查询就是终态。
        self._interval = patch.object(workbench, "POLL_INTERVAL_SECONDS", 0)
        self._interval.start()
        self.addCleanup(self._interval.stop)

    async def test_confirmed_failed_task_is_terminal_but_query_error_is_not(self):
        client, _ = _client(views=[{"status": "failed", "errorCode": "image_generation_failed"}])
        with self.assertRaises(CreationImageError) as caught:
            await client.await_task("IMG-1", "4:3")
        self.assertTrue(caught.exception.terminal)
        client, platform = _client()
        async def expired(_):
            raise SubscriptionError("unauthorized")
        platform.task = expired
        with self.assertRaises(CreationImageError) as caught:
            await client.await_task("IMG-1", "4:3")
        self.assertFalse(caught.exception.terminal)

    async def test_timeout_only_claims_release_when_platform_confirms_it(self):
        for settlement in ("released", "pending", None):
            client, platform = _client(views=[{"status": "failed", "errorCode": "image_generation_timeout",
                                               "settlementStatus": settlement}])
            with self.assertRaises(CreationImageError) as caught:
                await client.await_task("IMG-1", "4:3")
            self.assertTrue(caught.exception.terminal)
            self.assertEqual(caught.exception.code, "image_generation_timeout")
            self.assertEqual("冻结积分已释放" in caught.exception.message, settlement == "released")
            self.assertEqual(platform.submits, [])

    async def test_submit_returns_task_id_before_any_poll_or_result_fetch(self):
        client, platform = _client()
        task_ids = await client.submit("封面", ["4:3"])
        self.assertEqual(task_ids, {"4:3": "IMG-1"})
        self.assertEqual(platform._view_index, 0, "must persist task id before waiting")
        self.assertEqual(platform._result_index, 0)

    async def test_each_ratio_is_submitted_as_its_own_task(self):
        client, platform = _client()
        task_ids = await client.submit("城市夜景", ["3:4", "4:3"])

        self.assertEqual(sorted(task_ids), ["3:4", "4:3"])
        self.assertEqual(len(platform.submits), 2, "平台一次只接受一个比例，两个比例就是两次提交")
        sent = platform.submits[0]
        self.assertEqual(sent["aspect_ratio"], "3:4")
        self.assertEqual(sent["count"], 1)
        self.assertEqual(sent["variant"], VARIANT_TEXT_TO_IMAGE)
        self.assertIsNone(sent["reference_upload_ids"])
        # 每个比例用各自的报价与幂等标识。
        self.assertTrue(all(item["idempotency_key"] for item in platform.submits))

    async def test_reference_images_switch_the_variant_and_use_upload_ids(self):
        client, platform = _client()
        await client.submit("人物特写", ["3:4"], reference_upload_ids=["UP-1"])

        sent = platform.submits[0]
        self.assertEqual(sent["variant"], VARIANT_IMAGE_TO_IMAGE)
        self.assertEqual(sent["reference_upload_ids"], ["UP-1"])

    async def test_outcome_reports_success_and_failure_counts_honestly(self):
        client, _platform = _client(
            views=[{"status": "succeeded", "chargedPoints": "6.000"}],
            results=[{"chargedPoints": "6.000", "result": {
                "requested": 1, "count": 1,
                "images": [{"ok": True, "index": 0, "ratio": "3:4",
                            "url": "/api/assets/IM-1-0", "size": 10, "mime": "image/png"}],
            }}],
        )
        outcome = await client.await_task("IMG-1", "3:4")

        self.assertEqual(outcome["requested"], 1)
        self.assertEqual(outcome["count"], 1)
        self.assertEqual(outcome["ratio"], "3:4")
        self.assertEqual(outcome["images"][0]["url"], "/api/assets/IM-1-0")
        self.assertEqual(outcome["images"][0]["index"], 0)
        self.assertEqual(outcome["chargedPoints"], "6.000")

    async def test_failure_payload_is_reported_without_faking_success(self):
        client, _platform = _client(
            views=[{"status": "succeeded", "chargedPoints": "0.000"}],
            results=[{"chargedPoints": "0.000", "result": {
                "requested": 1, "count": 0,
                "images": [{"ok": False, "index": 0, "errorCode": "image_generation_failed",
                            "errorMessage": "这一张没有生成成功。"}],
            }}],
        )
        outcome = await client.await_task("IMG-1", "4:3")

        self.assertEqual(outcome["count"], 0)
        self.assertEqual([entry["ok"] for entry in outcome["images"]], [False])
        self.assertEqual(outcome["images"][0]["errorCode"], "image_generation_failed")

    async def test_reconciling_state_keeps_polling_the_same_task(self):
        client, platform = _client(
            views=[{"status": "running"}, {"status": "reconciling"}, {"status": "succeeded"}],
            results=[{"chargedPoints": "6.000", "result": {"requested": 1, "count": 1, "images": [
                {"ok": True, "index": 0, "ratio": "3:4", "url": "/api/assets/IM-1-0"}]}}],
        )
        task_ids = await client.submit("城市夜景", ["3:4"])
        self.assertEqual(len(platform.submits), 1)
        outcome = await client.await_task(task_ids["3:4"], "3:4")

        self.assertEqual(outcome["count"], 1)
        # 待确认只是继续查同一个任务号：整个过程只提交过一次。
        self.assertEqual(len(platform.submits), 1, "待确认期间不得重新提交")

    async def test_subscription_problems_map_to_readable_messages(self):
        for code, expected in (("insufficient_points", "积分"), ("unauthorized", "登录")):
            client, _platform = _client(error=("image", code))
            with self.assertRaises(CreationImageError) as caught:
                await client.submit("提示词", ["3:4"])
            self.assertEqual(caught.exception.code, code)
            self.assertIn(expected, caught.exception.message)

    async def test_reference_upload_returns_the_material_id(self):
        client, platform = _client()
        upload_id = await client.upload_reference(Path(__file__))
        self.assertEqual(upload_id, "UP-1")
        self.assertEqual(platform.uploads, [__file__])

    async def test_download_uses_the_workbench_task_route(self):
        import tempfile

        client, platform = _client()
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "cover.png"
            saved = await client.download("IMG-1", 0, target)
            self.assertEqual(saved, target)
            self.assertTrue(target.is_file())
            self.assertTrue(platform.submits == [], "下载不产生新的提交")


if __name__ == "__main__":
    unittest.main()

class CoverAttributionTest(unittest.IsolatedAsyncioTestCase):
    async def test_both_ratios_keep_script_account_and_action(self):
        client, platform = _client()
        client.business_context = {"source": "script", "action": "generate_cover", "accountId": "account-A", "accountName": "甲"}
        await client.submit("cover", ["3:4", "4:3"])
        self.assertEqual(len(platform.submits), 2)
        for call in platform.submits:
            self.assertEqual(call["business_context"], client.business_context)
