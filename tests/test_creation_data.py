"""数据采集接入创作服务平台：游标、空结果、积分汇总与字段适配。"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from app import workbench
from app.creation_data import (
    CAPABILITY_SEARCH,
    PlatformDataClient,
    PlatformDataError,
    RoundUsage,
    low_fans_item_to_row,
    next_cursor,
    page_items,
    posts_item_to_aweme,
    profile_to_user,
    suggestion_words,
    trends_to_rows,
)
from app.subscription import SubscriptionError


class FakePlatformClient:
    """按顺序回放平台响应，并记录每次提交的参数。"""

    def __init__(self, views, result=None, quote=None, error=None):
        self._views = list(views)
        self._result = result or {}
        self._quote = quote or {"quoteId": "Q-1", "pointsAmount": "0.200"}
        self._error = error
        self.calls: list = []

    async def quote(self, **kwargs):
        self.calls.append(("quote", kwargs))
        if self._error is not None and self._error[0] == "quote":
            raise SubscriptionError(self._error[1])
        return dict(self._quote)

    async def data_query(self, **kwargs):
        self.calls.append(("data_query", kwargs))
        if self._error is not None and self._error[0] == "data_query":
            raise SubscriptionError(self._error[1])
        return {"id": "T-data-1", "status": "queued", "settlementStatus": "frozen"}

    async def task(self, task_id):
        self.calls.append(("task", task_id))
        index = min(len([c for c in self.calls if c[0] == "task"]) - 1, len(self._views) - 1)
        return dict(self._views[index])

    async def task_result(self, task_id):
        self.calls.append(("task_result", task_id))
        return dict(self._result)


class FakeService:
    """最小会话门面：只暴露数据客户端需要的方法。"""

    def __init__(self, client):
        self._client = client

    def business_client(self):
        return self._client


def _client(views, result=None, quote=None, error=None):
    platform = FakePlatformClient(views, result=result, quote=quote, error=error)
    return PlatformDataClient(FakeService(platform)), platform


class PlatformDataClientTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # 轮询在测试里不等待：第一次查询就是终态。
        self._interval = patch.object(workbench, "POLL_INTERVAL_SECONDS", 0)
        self._interval.start()

    async def asyncTearDown(self):
        self._interval.stop()

    async def test_empty_result_is_a_successful_query_not_an_error(self):
        client, _platform = _client(
            [{"id": "T-data-1", "status": "succeeded", "chargedPoints": "0.200"}],
            result={"result": {"kind": "search", "count": 0, "hasMore": False, "items": []},
                    "chargedPoints": "0.200"},
        )
        result = await client.query(CAPABILITY_SEARCH, {"keyword": "没有结果"})

        self.assertEqual(result["page"]["count"], 0)
        self.assertEqual(page_items(result["page"]), [])
        self.assertEqual(next_cursor(result["page"]), "")
        # 空结果同样计费，不能显示成错误。
        self.assertEqual(result["chargedPoints"], "0.200")

    async def test_cursor_is_passed_back_verbatim_and_never_reset_silently(self):
        client, platform = _client(
            [{"id": "T-data-1", "status": "succeeded", "chargedPoints": "0.200"}],
            result={"result": {"items": []}, "chargedPoints": "0.200"},
        )
        await client.query(CAPABILITY_SEARCH, {"keyword": "k"}, cursor="opaque-cursor-token")

        submitted = next(kwargs for name, kwargs in platform.calls if name == "data_query")
        self.assertEqual(submitted["cursor"], "opaque-cursor-token")
        # 每次查询都用新的幂等标识：一次分页就是一次独立计费的有效查询。
        self.assertTrue(submitted["idempotency_key"])
        # 报价积分直接作为本次授权上限。
        self.assertEqual(submitted["max_charge_points"], "0.200")

    async def test_invalid_cursor_asks_the_user_to_query_again(self):
        client, _platform = _client(
            [{"id": "T-data-1", "status": "failed", "errorCode": "invalid_cursor"}],
        )
        with self.assertRaises(PlatformDataError) as caught:
            await client.query(CAPABILITY_SEARCH, {"keyword": "k"}, cursor="stale")

        self.assertEqual(caught.exception.code, "invalid_cursor")
        self.assertIn("重新发起", caught.exception.message)

    async def test_unreachable_upstream_maps_to_a_readable_message(self):
        client, _platform = _client(
            [{"id": "T-data-1", "status": "failed", "errorCode": "upstream_unreachable"}],
        )
        with self.assertRaises(PlatformDataError) as caught:
            await client.query(CAPABILITY_SEARCH, {"keyword": "k"})

        self.assertEqual(caught.exception.code, "upstream_unavailable")
        self.assertIn("稍后重试", caught.exception.message)
        # 不出现平台内部错误原文。
        self.assertNotIn("LocalProtocolError", caught.exception.message)

    async def test_subscription_problems_keep_their_own_codes(self):
        for code, status in (("insufficient_points", 402), ("unauthorized", 401)):
            client, _platform = _client([], error=("data_query", code))
            with self.assertRaises(PlatformDataError) as caught:
                await client.query(CAPABILITY_SEARCH, {"keyword": "k"})
            self.assertEqual(caught.exception.code, code)
            self.assertEqual(caught.exception.status_code, status)
        # 积分不足要能弹出订阅入口。
        client, _platform = _client([], error=("data_query", "insufficient_points"))
        with self.assertRaises(PlatformDataError) as caught:
            await client.query(CAPABILITY_SEARCH, {"keyword": "k"})
        self.assertTrue(caught.exception.needs_subscription)


class RoundUsageTest(unittest.TestCase):
    def test_round_usage_totals_requests_and_points(self):
        usage = RoundUsage()
        usage.add("0.200", frozen="0.200")
        usage.add("0.200", frozen="0.200")
        usage.add("0.001")

        self.assertEqual(usage.requests, 3)
        self.assertEqual(usage.chargedPoints, "0.401")
        self.assertEqual(usage.frozenPoints, "0.400")

    def test_missing_amounts_do_not_break_the_total(self):
        usage = RoundUsage()
        usage.add(None)
        usage.add("not-a-number")
        self.assertEqual(usage.chargedPoints, "0.000")


class FieldAdapterTest(unittest.TestCase):
    def test_posts_item_maps_the_normalized_platform_fields(self):
        aweme = posts_item_to_aweme({
            "id": "768", "desc": "标题", "createTime": 1789462955, "shareUrl": "https://x/1",
            "duration": 12000, "cover": "https://c/1.jpg",
            "author": {"secUid": "s", "uid": "u", "nickname": "n", "uniqueId": "q", "followerCount": 9},
            "statistics": {"play_count": None, "comment_count": 3, "digg_count": 5},
        })

        self.assertEqual(aweme["aweme_id"], "768")
        self.assertEqual(aweme["desc"], "标题")
        self.assertEqual(aweme["video"]["cover"]["url_list"], ["https://c/1.jpg"])
        self.assertEqual(aweme["author"]["follower_count"], 9)
        # 统计字段缺失时保持 None，不补零。
        self.assertIsNone(aweme["statistics"]["play_count"])
        self.assertEqual(aweme["statistics"]["digg_count"], 5)

    def test_profile_and_low_fans_and_trends_and_suggestions_adapt(self):
        user = profile_to_user({"secUid": "s", "nickname": "n", "avatar": "a",
                                "statistics": {"followerCount": 3, "awemeCount": 7}})
        self.assertEqual((user["sec_uid"], user["follower_count"], user["aweme_count"]), ("s", 3, 7))
        self.assertEqual(user["avatar_larger"]["url_list"], ["a"])

        row = low_fans_item_to_row({"id": "x", "title": "t", "url": "u", "cover": "c",
                                    "likes": 1, "fans": 2, "author": {"nickname": "n", "avatar": "a"},
                                    "tags": {"lowFansButHot": True}})
        self.assertEqual((row["itemId"], row["isLowFansButHot"], row["fans"]), ("x", True, 2))

        trends = trends_to_rows({"items": [{"word": "w", "score": 5, "trend": [{"label": "L"}]}]})
        self.assertEqual(trends, [{"keyword": "w", "score": 5, "trends": ["L"]}])

        self.assertEqual(suggestion_words({"words": ["a", "b", ""]}), ["a", "b"])

    def test_page_helpers_tolerate_missing_fields(self):
        self.assertEqual(page_items(None), [])
        self.assertEqual(next_cursor({"hasMore": True, "cursor": "c"}), "c")
        self.assertEqual(next_cursor({"hasMore": False, "cursor": "c"}), "")


if __name__ == "__main__":
    unittest.main()
