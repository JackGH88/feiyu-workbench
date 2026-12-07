"""工作台接入层韧性：轮询与提交在网络暂时失败时的行为。

背景：平台侧曾把整个任务（含上游网络调用）跨在一个 SQLite 写事务里，导致轮询
请求被写锁挡住 30 秒后超时。修复平台根因后，工作台也必须在「暂时不可达/超时」
时按「结果未知」处理：继续查同一个任务、不判失败、不重发（不重复计费）。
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
    PlatformWorkbenchClient,
    SubscriptionError,
    SubscriptionService,
    SubscriptionStore,
    _network_error_code,
)

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None


class _SeqClient:
    """按顺序返回预置结果或抛出预置异常的任务查询桩。"""

    def __init__(self, outcomes):
        self._outcomes = list(outcomes)
        self.calls = 0

    async def task(self, task_id):
        self.calls += 1
        if not self._outcomes:
            raise AssertionError("没有预置更多响应")
        item = self._outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class PollResilienceTest(unittest.TestCase):
    def test_transient_timeout_keeps_polling_same_task(self):
        client = _SeqClient([SubscriptionError("timeout"), {"status": "succeeded"}])
        view = asyncio.run(workbench.poll_task(client, "T-1", interval=0.0, budget=5.0))
        self.assertEqual(view["status"], "succeeded")
        self.assertEqual(client.calls, 2, "超时后应继续查同一个任务，而不是判失败")

    def test_connect_failure_is_not_swallowed(self):
        client = _SeqClient([SubscriptionError("unreachable")])
        with self.assertRaises(SubscriptionError) as ctx:
            asyncio.run(workbench.poll_task(client, "T-1", interval=0.0, budget=5.0))
        self.assertEqual(ctx.exception.code, "unreachable")
        self.assertEqual(client.calls, 1, "连不上服务应快速失败，不做无谓重试")

    def test_budget_exhausted_reports_pending_not_failure(self):
        client = _SeqClient([SubscriptionError("timeout")])
        with self.assertRaises(SubscriptionError) as ctx:
            asyncio.run(workbench.poll_task(client, "T-1", interval=0.0, budget=0.0))
        self.assertEqual(ctx.exception.code, "status_pending", "超出预算按待确认处理，而不是失败")


@unittest.skipIf(httpx is None, "需要 httpx")
class NetworkErrorClassificationTest(unittest.TestCase):
    def test_connect_error_is_unreachable(self):
        self.assertEqual(_network_error_code(httpx.ConnectError("refused")), "unreachable")
        self.assertEqual(_network_error_code(httpx.ConnectTimeout("refused")), "unreachable")

    def test_read_timeout_is_transient(self):
        self.assertEqual(_network_error_code(httpx.ReadTimeout("slow")), "timeout")
        self.assertEqual(_network_error_code(httpx.ReadError("dropped")), "timeout")

    def _client_raising(self, exc):
        class _Boom:
            async def request(self, method, url, **kwargs):
                raise exc

        return PlatformWorkbenchClient("wbs_x", base_url="http://127.0.0.1:1", client=_Boom())

    def test_request_maps_exception_to_code(self):
        with self.assertRaises(SubscriptionError) as ctx:
            asyncio.run(self._client_raising(httpx.ReadTimeout("slow")).task("T-1"))
        self.assertEqual(ctx.exception.code, "timeout")

        with self.assertRaises(SubscriptionError) as ctx:
            asyncio.run(self._client_raising(httpx.ConnectError("refused")).task("T-1"))
        self.assertEqual(ctx.exception.code, "unreachable")


class _StubResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class _QueryStubClient:
    """按路径脚本化的平台桩：可让第一次提交超时，验证重试与幂等标识。"""

    def __init__(self, *, first_submit_error=None, first_submit_network=None):
        self.calls: "list[dict]" = []
        self._submit_count = 0
        self._first_error = first_submit_error
        self._first_network = first_submit_network

    async def request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, "headers": kwargs.get("headers", {})})
        if url.endswith("/quotes"):
            return _StubResponse(200, {"ok": True, "data": {"quoteId": "Q-1", "pointsAmount": "0.200"}})
        if url.endswith("/data/query"):
            self._submit_count += 1
            if self._submit_count == 1 and self._first_network is not None:
                raise self._first_network
            if self._submit_count == 1 and self._first_error is not None:
                return _StubResponse(402, {"ok": False,
                                           "error": {"code": self._first_error, "message": "余额不足"},
                                           "requestId": "req-x"})
            return _StubResponse(200, {"ok": True, "data": {"id": "T-9", "status": "queued"}})
        if url.endswith("/result"):
            return _StubResponse(200, {"ok": True, "data": {"result": {"items": []}, "chargedPoints": "0.200"}})
        if "/tasks/" in url:
            return _StubResponse(200, {"ok": True, "data": {"id": "T-9", "status": "succeeded", "chargedPoints": "0.200"}})
        raise AssertionError("未预期的请求：%s %s" % (method, url))


class SubmitRetryTest(unittest.TestCase):
    def setUp(self):
        self._directory = TemporaryDirectory()
        self.workspace = Path(self._directory.name)
        workbench.reset_query_dedupe()  # 模块级去重缓存：清掉，避免用例之间互相复用结果

    def tearDown(self):
        self._directory.cleanup()

    def _service(self, client):
        store = SubscriptionStore(self.workspace)
        store.save({"session": {"accessToken": "wbs_test", "phone": "138****8000"}})
        return SubscriptionService(store, replace(AppSettings(), workbench_platform_mode="live"),
                                   http_client=client)

    def test_submit_reuses_same_idempotency_key_on_retry(self):
        client = _QueryStubClient(first_submit_network=httpx.ReadTimeout("slow"))
        outcome = asyncio.run(workbench.query_data(self._service(client), "posts", {"sec_user_id": "SEC"}))
        self.assertEqual(outcome["taskId"], "T-9")

        keys = [call["headers"].get("Idempotency-Key") for call in client.calls
                if call["url"].endswith("/data/query")]
        self.assertEqual(len(keys), 2, "超时后应重试一次提交")
        self.assertTrue(keys[0] and keys[0] == keys[1], "重试必须沿用同一个 Idempotency-Key，避免重复计费")

    def test_non_transient_submit_error_is_not_retried(self):
        client = _QueryStubClient(first_submit_error="insufficient_points")
        with self.assertRaises(SubscriptionError) as ctx:
            asyncio.run(workbench.query_data(self._service(client), "posts", {"sec_user_id": "SEC"}))
        self.assertEqual(ctx.exception.code, "insufficient_points")
        attempts = [call for call in client.calls if call["url"].endswith("/data/query")]
        self.assertEqual(len(attempts), 1, "余额不足等业务错误不应重试")


class _TextStubClient:
    """文本通路桩：记录报价用的规格号，并回一段正文。"""

    def __init__(self):
        self.calls: "list[dict]" = []

    async def request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, "json": kwargs.get("json") or {}})
        if url.endswith("/quotes"):
            body = kwargs.get("json") or {}
            return _StubResponse(200, {"ok": True, "data": {"quoteId": "Q-%s" % body.get("serviceId"),
                                                          "pointsAmount": "1.000"}})
        if url.endswith("/texts"):
            return _StubResponse(200, {"ok": True, "data": {"id": "T-text", "status": "queued"}})
        if url.endswith("/result"):
            return _StubResponse(200, {"ok": True, "data": {"result": {"content": "正文"}, "chargedPoints": "1.000"}})
        if "/tasks/" in url:
            return _StubResponse(200, {"ok": True, "data": {"id": "T-text", "status": "succeeded", "chargedPoints": "1.000"}})
        raise AssertionError("未预期的请求：%s %s" % (method, url))


class TextSpecTest(unittest.TestCase):
    """文本能力按场景定价：旧规格已下架，用错规格会拿不到报价。"""

    def setUp(self):
        self._directory = TemporaryDirectory()
        self.workspace = Path(self._directory.name)

    def tearDown(self):
        self._directory.cleanup()

    def _service(self, client):
        store = SubscriptionStore(self.workspace)
        store.save({"session": {"accessToken": "wbs_test", "phone": "138****8000"}})
        return SubscriptionService(store, replace(AppSettings(), workbench_platform_mode="live"),
                                   http_client=client)

    def test_every_scene_maps_to_its_own_platform_spec(self):
        self.assertEqual(workbench.text_spec("script_rewrite"), "svc.text.script_rewrite")
        self.assertEqual(workbench.text_spec("radar_topics"), "svc.text.radar_topics")
        self.assertEqual(workbench.text_spec("hook_match"), "svc.text.hook_match")
        self.assertEqual(set(workbench.SPEC_TEXT_BY_SCENE), set(workbench.SCENES),
                         "每个场景都要有自己的规格，不能漏配")
        self.assertNotIn("svc.text.generate", workbench.SPEC_TEXT_BY_SCENE.values(),
                         "旧规格已下架，不能再被报价使用")
        self.assertEqual(workbench.text_spec("nope"), "")

    def test_quote_uses_the_scene_spec_and_bills_per_call(self):
        client = _TextStubClient()
        content = asyncio.run(workbench.generate_text(
            self._service(client), scene="radar_topics",
            messages=[{"role": "user", "content": "你好"}], max_tokens=256))
        self.assertEqual(content, "正文")
        quote = next(call for call in client.calls if call["url"].endswith("/quotes"))
        self.assertEqual(quote["json"]["serviceId"], "svc.text.radar_topics")
        self.assertEqual(str(quote["json"]["quantity"]), "1", "文本按次计费，报价数量固定为 1")

    def test_unknown_scene_is_rejected_before_any_charge(self):
        client = _TextStubClient()
        with self.assertRaises(SubscriptionError) as ctx:
            asyncio.run(workbench.generate_text(self._service(client), scene="nope",
                                                messages=[{"role": "user", "content": "你好"}]))
        self.assertEqual(ctx.exception.code, "unsupported_input")
        self.assertEqual(client.calls, [], "规格未知时不能发出任何计费请求")

class PlatformQuoteAuthorityTest(unittest.TestCase):
    def test_video_parse_unavailable_reports_platform_configuration(self):
        class Client:
            calls = 0
            async def quote(self, **kwargs):
                self.calls += 1
                raise SubscriptionError('service_unavailable', status_code=503)
        client = Client()
        with self.assertRaises(SubscriptionError) as caught:
            asyncio.run(workbench.quote_with_retry(client, workbench.SPEC_VIDEO_PARSE, '1'))
        self.assertIn('视频解析', caught.exception.message)
        self.assertIn('平台', caught.exception.message)
        self.assertEqual(caught.exception.code, 'service_unavailable')
        self.assertEqual(client.calls, 1)

    def test_price_is_exactly_platform_quote_not_local_default(self):
        class Client:
            async def quote(self, **kwargs):
                return {'quoteId':'platform-only', 'pointsAmount':'3.750'}
        result = asyncio.run(workbench.quote_with_retry(Client(), workbench.SPEC_VIDEO_PARSE, '1'))
        self.assertEqual(result['quoteId'], 'platform-only')
        self.assertEqual(workbench.quote_ceiling(result), '3.750')


if __name__ == "__main__":
    unittest.main()
