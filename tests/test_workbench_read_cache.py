"""限流治本（工作台侧）：报价对 429 免疫 + 只读扇出收敛。

背景：平台的限流原本只有一个按用户的窗口，账户页的只读刷新会把正在跑的采集
在「报价」这一步挤成 429，于是博主卡片显示「请求过于频繁」。工作台这一侧：
- 报价与提交走同一套重试策略（看到 retryAfterSeconds 就按它退避）；
- 只读读取做「套餐 TTL 缓存 + 同参数在途合并」，减少对平台只读额度的消耗。
"""
from __future__ import annotations

import asyncio
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from app import workbench
from app.settings import AppSettings
from app.subscription import (
    SubscriptionError,
    SubscriptionService,
    SubscriptionStore,
    invalidate_subscription_cache,
)


class _Response:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class _StubClient:
    """按路径脚本化的平台桩；记录每次请求，可指定「前 N 次 429」。"""

    def __init__(self, *, quote_429_times: int = 0, quote_delay: float = 0.0,
                 points_delay: float = 0.0, entries_delay: float = 0.0,
                 query_delay: float = 0.0):
        self.urls: "list[str]" = []
        self._quote_429_left = quote_429_times
        self._quote_delay = quote_delay
        self._points_delay = points_delay
        self._entries_delay = entries_delay
        self._query_delay = query_delay

    async def request(self, method, url, **kwargs):
        self.urls.append(url)
        if url.endswith("/quotes"):
            if self._quote_delay:
                await asyncio.sleep(self._quote_delay)
            if self._quote_429_left > 0:
                self._quote_429_left -= 1
                return _Response(429, {"ok": False, "requestId": "req-x", "error": {
                    "code": "rate_limited", "message": "请求过于频繁", "details": {"retryAfterSeconds": 0}}})
            return _Response(200, {"ok": True, "data": {"quoteId": "Q-1", "pointsAmount": "0.200"}})
        if url.endswith("/data/query"):
            if self._query_delay:
                await asyncio.sleep(self._query_delay)
            return _Response(200, {"ok": True, "data": {"id": "T-9", "status": "queued"}})
        if url.endswith("/result"):
            return _Response(200, {"ok": True, "data": {"result": {"items": []}, "chargedPoints": "0.200"}})
        if "/tasks/" in url:
            return _Response(200, {"ok": True, "data": {"id": "T-9", "status": "succeeded", "chargedPoints": "0.200"}})
        if url.endswith("/plans"):
            return _Response(200, {"ok": True, "data": {"items": [
                {"code": "basic", "name": "基础", "amountFen": 1900, "points": "1000", "status": "on"}]}})
        if url.endswith("/points"):
            if self._points_delay:
                await asyncio.sleep(self._points_delay)
            return _Response(200, {"ok": True, "data": {"available": "10.000", "frozen": "0.000"}})
        if url.endswith("/points/entries"):
            if self._entries_delay:
                await asyncio.sleep(self._entries_delay)
            return _Response(200, {"ok": True, "data": {"items": [
                {"id": "E-1", "kind": "charge", "change": "-0.200", "refType": "task", "note": "数据采集"}], "total": 1}})
        if url.endswith("/subscription"):
            return _Response(200, {"ok": True, "data": {"status": "active", "plan": {"code": "basic", "name": "基础"}}})
        if url.endswith("/orders") and method == "POST":
            return _Response(200, {"ok": True, "data": {"orderId": "O-1", "payment": {"mock": True}}})
        if url.endswith("/mock-pay"):
            return _Response(200, {"ok": True, "data": {"order": {"orderId": "O-1", "planCode": "basic", "status": "paid"}}})
        raise AssertionError("未预期的请求：%s %s" % (method, url))

    def count(self, suffix: str) -> int:
        return sum(1 for url in self.urls if url.endswith(suffix))


class _ServiceMixin(unittest.TestCase):
    def setUp(self):
        self._directory = TemporaryDirectory()
        self.workspace = Path(self._directory.name)
        workbench.reset_query_dedupe()  # 模块级去重缓存：清掉，避免用例之间互相复用结果

    def tearDown(self):
        invalidate_subscription_cache()  # 模块级缓存：清掉，避免污染其它用例
        self._directory.cleanup()

    def _service(self, client, token: str = "wbs_test") -> SubscriptionService:
        store = SubscriptionStore(self.workspace)
        store.save({"session": {"accessToken": token, "phone": "138****8000"}})
        return SubscriptionService(store, replace(AppSettings(), workbench_platform_mode="live"),
                                   http_client=client)


class QuoteRetryTest(_ServiceMixin):
    def test_quote_429_is_retried_then_succeeds(self):
        """报价被读取流量挤到 429 时应重试，而不是把这一轮采集判失败。"""
        client = _StubClient(quote_429_times=2)
        outcome = asyncio.run(workbench.query_data(self._service(client), "posts", {"sec_user_id": "SEC"}))
        self.assertEqual(outcome["taskId"], "T-9")
        self.assertEqual(client.count("/quotes"), 3, "前两次 429 后第三次应成功")

    def test_quote_rate_limited_is_bounded(self):
        """报价始终 429 时，重试有界（SUBMIT_ATTEMPTS 次）后抛出 rate_limited。"""
        client = _StubClient(quote_429_times=99)
        with self.assertRaises(SubscriptionError) as ctx:
            asyncio.run(workbench.query_data(self._service(client), "posts", {"sec_user_id": "SEC"}))
        self.assertEqual(ctx.exception.code, "rate_limited")
        self.assertEqual(client.count("/quotes"), workbench.SUBMIT_ATTEMPTS)
        self.assertEqual(client.count("/data/query"), 0, "报价失败不应提交计费任务")


class ReadCacheTest(_ServiceMixin):
    def test_plans_cached_within_ttl(self):
        client = _StubClient()
        service = self._service(client)
        first = asyncio.run(service.plans())
        second = asyncio.run(service.plans())
        self.assertEqual(client.count("/plans"), 1, "TTL 内重复读取套餐只应打一次平台")
        self.assertEqual(first, second)

    def test_purchase_invalidates_plans_cache(self):
        client = _StubClient()
        service = self._service(client)
        asyncio.run(service.plans())
        asyncio.run(service.purchase("basic", idempotency_key="wb-order-test"))
        asyncio.run(service.plans())
        self.assertEqual(client.count("/plans"), 2, "购买后应重新取套餐")

    def test_concurrent_balance_is_coalesced(self):
        client = _StubClient(points_delay=0.05)
        service = self._service(client)

        async def run():
            return await asyncio.gather(service.balance(), service.balance())

        first, second = asyncio.run(run())
        self.assertEqual(client.count("/points"), 1, "并发相同读取应共用一个平台调用")
        self.assertEqual(first, second)

    def test_concurrent_ledger_is_coalesced(self):
        client = _StubClient(entries_delay=0.05)
        service = self._service(client)

        async def run():
            return await asyncio.gather(service.ledger(page=1, page_size=10), service.ledger(page=1, page_size=10))

        first, second = asyncio.run(run())
        self.assertEqual(client.count("/points/entries"), 1, "并发相同流水读取应共用一个平台调用")
        self.assertEqual(first, second)

    def test_different_tokens_do_not_share_plans_cache(self):
        client = _StubClient()
        asyncio.run(self._service(client, token="wbs_a").plans())
        asyncio.run(self._service(client, token="wbs_b").plans())
        self.assertEqual(client.count("/plans"), 2, "缓存按会话凭证分键，不跨用户共享")


class QueryDedupeTest(_ServiceMixin):
    """同参数数据查询的收敛：一次采集被重复触发时不应各建一个计费任务。"""

    def test_identical_query_is_not_resubmitted(self):
        client = _StubClient()
        service = self._service(client)
        first = asyncio.run(workbench.query_data(service, "posts", {"sec_user_id": "SEC"}))
        second = asyncio.run(workbench.query_data(service, "posts", {"sec_user_id": "SEC"}))
        self.assertEqual(client.count("/data/query"), 1, "同参数重复查询不应重复提交计费任务")
        self.assertEqual(client.count("/quotes"), 1)
        self.assertEqual(second["taskId"], first["taskId"])
        self.assertTrue(second.get("reused"))
        self.assertEqual(second["chargedPoints"], "0.000", "复用上一份结果不应再计一次费")

    def test_dozens_of_identical_queries_create_one_task(self):
        """复现线上那批：同一博主作品列表在极短时间内被打进几十次。"""
        client = _StubClient()
        service = self._service(client)
        for _ in range(46):
            asyncio.run(workbench.query_data(service, "posts", {"sec_user_id": "SEC"}))
        self.assertEqual(client.count("/data/query"), 1, "几十次同参数查询只应留下一个任务")
        self.assertEqual(client.count("/quotes"), 1)

    def test_concurrent_identical_queries_coalesce(self):
        client = _StubClient(query_delay=0.05)
        service = self._service(client)

        async def run():
            return await asyncio.gather(*[
                workbench.query_data(service, "posts", {"sec_user_id": "SEC"}) for _ in range(8)
            ])

        results = asyncio.run(run())
        self.assertEqual(client.count("/data/query"), 1, "并发同参数只应提交一次")
        self.assertEqual(len({item["taskId"] for item in results}), 1)

    def test_different_params_or_capability_are_not_merged(self):
        client = _StubClient()
        service = self._service(client)
        asyncio.run(workbench.query_data(service, "posts", {"sec_user_id": "A"}))
        asyncio.run(workbench.query_data(service, "posts", {"sec_user_id": "B"}))
        asyncio.run(workbench.query_data(service, "profile", {"sec_user_id": "A"}))
        self.assertEqual(client.count("/data/query"), 3, "参数或能力不同就不是同一次查询")

    def test_different_tokens_do_not_share_results(self):
        client = _StubClient()
        asyncio.run(workbench.query_data(self._service(client, token="wbs_a"), "posts", {"sec_user_id": "SEC"}))
        asyncio.run(workbench.query_data(self._service(client, token="wbs_b"), "posts", {"sec_user_id": "SEC"}))
        self.assertEqual(client.count("/data/query"), 2, "去重按会话凭证分键，不跨用户共享")

    def test_failed_submit_is_not_reused(self):
        client = _StubClient(quote_429_times=99)
        service = self._service(client)
        for _ in range(2):
            with self.assertRaises(SubscriptionError):
                asyncio.run(workbench.query_data(service, "posts", {"sec_user_id": "SEC"}))
        self.assertEqual(client.count("/quotes"), workbench.SUBMIT_ATTEMPTS * 2, "失败不写入复用缓存")
        self.assertEqual(client.count("/data/query"), 0)


if __name__ == "__main__":
    unittest.main()
