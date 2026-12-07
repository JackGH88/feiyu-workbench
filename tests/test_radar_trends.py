import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from app.radar import RadarStore
from app.creation_data import CAPABILITY_LOW_FANS, CAPABILITY_TRENDS, PlatformDataError
from app.radar_trends import collect_trend

ROWS = [{"keyword": "AI 新趋势", "score": 99, "trends": []}]
NOW = datetime(2026, 9, 21, 15, 59, tzinfo=timezone.utc)


def trend_result(rows=None, *, charged="0.00"):
    """平台热度榜响应：归一化后的 items 使用 word/score/trend 三个字段。"""
    items = [
        {"word": row["keyword"], "score": row["score"],
         "trend": [{"label": label} for label in row.get("trends", [])]}
        for row in (rows if rows is not None else ROWS)
    ]
    return {"page": {"kind": "trends", "count": len(items), "items": items},
            "taskId": "T-trend", "charged": charged, "reserved": "0.00"}

class TrendTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.store = RadarStore(self.path)
        self.a = self.store.add_keyword("a", "AI")
        self.b = self.store.add_keyword("b", "AI")

    def tearDown(self):
        self.temp.cleanup()

    async def test_shared_waiters_do_not_duplicate_charge_and_keep_initiator(self):
        class Client:
            business_context = {"source": "radar", "accountId": "a"}
            async def query(self, *args, **kwargs):
                await asyncio.sleep(.01)
                return {**trend_result(), "chargedPoints": "1.400"}
        with patch("app.radar_trends.current_time", return_value=NOW):
            results = await asyncio.gather(*(collect_trend(self.store, Client(), "AI") for _ in range(3)))
        self.assertEqual(sum(float(r.get("chargedPoints") or 0) for r in results), 1.4)
        self.assertEqual(self.store.shared_trend("AI")["businessContext"]["accountId"], "a")

    async def test_concurrent_success_restart_delete_and_next_beijing_day(self):
        class Client:
            calls = 0
            async def query(client, capability, params=None, cursor=None):
                assert capability == CAPABILITY_TRENDS
                client.calls += 1
                await asyncio.sleep(.02)
                return trend_result()
        client = Client()
        with patch("app.radar_trends.current_time", return_value=NOW):
            results = await asyncio.gather(*(collect_trend(self.store, client, "AI") for _ in range(5)))
            self.assertEqual(client.calls, 1)
            self.assertEqual(sum(r["requests"] for r in results), 1)
            self.assertEqual(self.store.trend_rows("b")[0]["items"], ROWS)
            self.store.remove_keyword(self.a["id"])
            self.store.remove_keyword(self.b["id"])
            self.store = RadarStore(self.path)
            self.store.add_keyword("c", "AI")
            self.assertEqual((await collect_trend(self.store, client, "AI"))["requests"], 0)
        with patch("app.radar_trends.current_time", return_value=datetime(2026, 9, 21, 16, 0, tzinfo=timezone.utc)):
            self.assertEqual((await collect_trend(self.store, client, "AI"))["requests"], 1)
        self.assertEqual(client.calls, 2)

    async def test_failure_empty_retry_and_usage(self):
        class Client:
            calls = 0
            async def query(client, capability, params=None, cursor=None):
                client.calls += 1
                if client.calls == 1:
                    raise PlatformDataError("upstream_unavailable", "数据服务暂时不可用，请稍后重试。")
                if client.calls == 2:
                    return trend_result(rows=[])
                return trend_result()
        client = Client()
        self.store.save_shared_trend("AI", ROWS, now=datetime(2026, 9, 20, tzinfo=timezone.utc))
        with patch("app.radar_trends.current_time", return_value=NOW):
            for _ in range(2):
                result = await collect_trend(self.store, client, "AI")
                self.assertTrue(result["error"])
                self.assertEqual(self.store.trend_rows("a")[0]["items"], ROWS)
                self.assertNotEqual(self.store.shared_trend("AI")["successDay"], "2026-09-21")
            await collect_trend(self.store, client, "AI")
            await collect_trend(self.store, client, "AI")
        self.assertEqual(client.calls, 3)
        self.assertEqual(self.store._read()["usage"]["requests"], 3)

    async def test_legacy_cache_is_adopted(self):
        data = self.store._read()
        data.pop("trendCache", None)
        data["keywords"][self.a["id"]]["trend"] = {
            "items": ROWS, "updatedAt": NOW.isoformat(), "status": "success", "error": ""}
        self.store._write(data)
        class Client:
            async def query(self, capability, params=None, cursor=None):
                raise AssertionError("cached result must not request")
        with patch("app.radar_trends.current_time", return_value=NOW):
            self.assertEqual((await collect_trend(self.store, Client(), "AI"))["requests"], 0)
        self.assertEqual(self.store.trend_rows("b")[0]["items"], ROWS)

    async def test_legacy_failed_snapshot_keeps_old_rows_on_empty_retry(self):
        data = self.store._read()
        data.pop("trendCache", None)
        data["keywords"][self.a["id"]]["trend"] = {
            "items": ROWS, "updatedAt": NOW.isoformat(), "status": "failed", "error": "old failure"}
        self.store._write(data)
        class Client:
            async def query(self, capability, params=None, cursor=None):
                return trend_result(rows=[])
        with patch("app.radar_trends.current_time", return_value=NOW):
            self.assertEqual((await collect_trend(self.store, Client(), "AI"))["requests"], 1)
        self.assertEqual(self.store.trend_rows("a")[0]["items"], ROWS)

    async def test_scheduled_collection_respects_shared_failure_cooldown(self):
        from unittest.mock import AsyncMock
        client = AsyncMock()
        client.business_context = {}
        client.query.return_value = trend_result(rows=[])
        with patch("app.radar_trends.current_time", return_value=NOW):
            first = await collect_trend(self.store, client, "AI", scheduled=True)
            second = await collect_trend(self.store, client, "AI", scheduled=True)
            self.assertEqual((first["requests"], second["requests"]), (1, 0))
            self.assertTrue(second["error"])
            # Manual retries remain available to the user.
            self.assertEqual((await collect_trend(self.store, client, "AI"))["requests"], 1)

    async def test_failure_does_not_schedule_a_paid_retry(self):
        self.store.save_shared_trend("AI", [], error="超时", now=NOW)
        self.assertEqual(self.store.trend_retry_keywords(now=NOW), [])
        later = datetime(2026, 9, 21, 16, 5, tzinfo=timezone.utc)
        self.assertEqual(self.store.trend_retry_keywords(now=later), [])
        self.store.save_shared_trend("AI", ROWS, now=later)
        self.assertEqual(self.store.trend_retry_keywords(now=later), [])

class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_trends_retries_preserve_one_billing_idempotency_key(self):
        from unittest.mock import AsyncMock, Mock
        from app.creation_data import PlatformDataClient
        from app.subscription import SubscriptionError

        for code in ("rate_limited", "upstream_unavailable", "timeout"):
            platform = AsyncMock()
            platform.quote.return_value = {"quoteId": "Q-1", "pointsAmount": "0.200"}
            platform.data_query.side_effect = SubscriptionError(code)
            service = Mock()
            service.business_client.return_value = platform
            with patch("app.workbench.asyncio.sleep", new=AsyncMock()), self.assertRaises(PlatformDataError):
                await PlatformDataClient(service).query(CAPABILITY_TRENDS, {"keyword": "AI"})
            platform.quote.assert_awaited_once()
            self.assertEqual(platform.data_query.await_count, 3)
            keys = [call.kwargs["idempotency_key"] for call in platform.data_query.await_args_list]
            self.assertTrue(keys[0])
            self.assertEqual(len(set(keys)), 1)
            platform.task.assert_not_awaited()

class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_partial_collection_reports_each_failed_source(self):
        import app.main as main
        from unittest.mock import AsyncMock
        with tempfile.TemporaryDirectory() as root:
            store = RadarStore(Path(root))
            keyword = store.add_keyword("a", "AI")
            search = AsyncMock(return_value={"works": [], "requests": 1, "pages": 1,
                                             "truncated": False, "chargedPoints": 1.4})
            client = AsyncMock()
            client.query.side_effect = PlatformDataError("upstream_unavailable", "创作服务暂时不可用，请稍后重试。")
            with patch.object(main, "radar_store", store), \
                 patch.object(main, "_data_client", return_value=client), \
                 patch.object(main, "_radar_search_works", search):
                result = await main._run_radar_keyword(keyword["id"])
            self.assertEqual(result["status"], "partial")
            message = store.get_keyword(keyword["id"])["collection"]["lastError"]
            self.assertEqual(message, "低粉爆款未获取、热度飙升榜未获取")
            for noise in ("关键词搜索成功", "低粉爆款获取成功", "积分结算", "创作服务暂时不可用", "已退还"):
                self.assertNotIn(noise, message)

    async def test_partial_collection_keeps_the_stored_message_short(self):
        # 卡片不再常驻长句：只写「缺哪个数据源」；成功项与积分说明都不再进 lastError。
        import app.main as main
        from unittest.mock import AsyncMock
        with tempfile.TemporaryDirectory() as root:
            store = RadarStore(Path(root))
            keyword = store.add_keyword("a", "AI")
            search = AsyncMock(return_value={"works": [], "requests": 1, "pages": 1, "truncated": False, "chargedPoints": 1.4})

            async def query(capability, _payload):
                if capability == CAPABILITY_TRENDS:
                    raise PlatformDataError("upstream_unavailable", "创作服务暂时不可用，请稍后重试。")
                return {"page": {"items": []}}

            client = AsyncMock()
            client.query.side_effect = query
            with patch.object(main, "radar_store", store), \
                 patch.object(main, "_data_client", return_value=client), \
                 patch.object(main, "_radar_search_works", search):
                result = await main._run_radar_keyword(keyword["id"])
            self.assertEqual(result["status"], "partial")
            message = store.get_keyword(keyword["id"])["collection"]["lastError"]
            self.assertEqual(message, "热度飙升榜未获取")

    async def test_collection_cache_does_not_change_search_accounting(self):
        import app.main as main
        from unittest.mock import AsyncMock
        with tempfile.TemporaryDirectory() as root:
            store = RadarStore(Path(root))
            a = store.add_keyword("a", "AI")
            b = store.add_keyword("b", "AI")
            class Client:
                calls = 0
                async def query(self, capability, params=None, cursor=None):
                    if capability != CAPABILITY_TRENDS:
                        # 低粉爆款也走同一个客户端；这里只统计热度榜的调用次数。
                        return {"page": {"kind": "low_fans", "count": 0, "items": []},
                                "taskId": "T-lowfans", "charged": "0.02", "reserved": "0.00"}
                    self.calls += 1
                    return trend_result(rows=[{"keyword": "趋势", "score": 4, "trends": []}])
            client = Client()
            search = AsyncMock(return_value={"works": [], "requests": 2, "pages": 2, "truncated": False, "chargedCny": "0.04"})
            with patch.object(main, "radar_store", store), patch.object(main, "_data_client", return_value=client), patch.object(main, "_radar_search_works", search):
                for key in (a, b, a):
                    result = await main._run_radar_keyword(key["id"])
                    self.assertEqual(result["status"], "success")
            self.assertEqual(client.calls, 1)
            from app.radar import usage_view
            self.assertEqual(usage_view(store._read())["todayBreakdown"], {"trend": 1, "search": 6, "lowfans": 3})

    async def test_bookkeeping_failure_still_writes_a_terminal_status(self):
        """回归：记账步骤抛异常时，关键词不能永久停在 running（页面显示「同步中」）。"""
        import app.main as main
        from unittest.mock import AsyncMock
        with tempfile.TemporaryDirectory() as root:
            store = RadarStore(Path(root))
            keyword = store.add_keyword("a", "AI")
            class Client:
                async def query(self, capability, params=None, cursor=None):
                    if capability == CAPABILITY_TRENDS:
                        return trend_result()
                    return {"page": {"kind": "low_fans", "count": 0, "items": []}, "taskId": "T-lowfans",
                            "chargedPoints": "0.000", "frozenPoints": "0.000"}
            search = AsyncMock(return_value={"works": [], "requests": 1, "chargedPoints": "1.400",
                                             "pages": 1, "truncated": False})
            with patch.object(main, "radar_store", store), \
                 patch.object(main, "_data_client", return_value=Client()), \
                 patch.object(main, "_radar_search_works", search), \
                 patch.object(store, "record_charge", side_effect=NameError("name '_add_cny' is not defined")):
                result = await main._run_radar_keyword(keyword["id"])
            self.assertEqual(result["status"], "success")
            self.assertNotEqual(store.get_keyword(keyword["id"])["collection"]["status"], "running")

    async def test_scheduler_does_not_retry_failed_trend(self):
        import app.main as main
        from unittest.mock import AsyncMock
        from datetime import timedelta
        with tempfile.TemporaryDirectory() as root:
            store = RadarStore(Path(root))
            store.add_keyword("a", "AI")
            store.save_shared_trend("AI", [], error="超时", now=datetime.now(timezone.utc) - timedelta(minutes=6))
            client = AsyncMock()
            client.query.return_value = trend_result(rows=[{"keyword": "趋势", "score": None, "trends": []}])
            with patch.object(main, "radar_store", store), patch.object(main, "_data_client", return_value=client):
                await main._retry_radar_trend("AI")
                await main._retry_radar_trend("AI")
            client.query.assert_not_awaited()
