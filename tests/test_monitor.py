"""监控模块：作品规范化、共享采集存储、AI 输入与接口契约。"""
import unittest
import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app import main as main_module
from app.main import app
from app.monitor import (
    MONITOR_DEFAULT_AI_TIME,
    MONITOR_SNAPSHOT_LIMIT,
    MONITOR_TREND_POINTS_MAX,
    MonitorStore,
    ai_due_at,
    build_recommendation_context,
    is_new_work,
    normalize_douyin_aweme,
    normalize_douyin_user,
    recommendation_key,
)
from app.social_links import DataServiceError
from app.creation_data import PlatformDataError
from app.settings import AppSettings
from app.subscription import SubscriptionStore
from app.workspace import WorkspaceStore


SEC_UID_A = "MS4wLjABAAAAaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
SEC_UID_B = "MS4wLjABAAAAbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"


def make_user(nickname="一页枝鸥", sec_uid=SEC_UID_A, **extra):
    user = {
        "sec_uid": sec_uid,
        "uid": "4241273417121351",
        "unique_id": "67790100407",
        "nickname": nickname,
        "signature": "ENFJ｜前数据人",
        "follower_count": 5704,
        "following_count": 63,
        "aweme_count": 19,
        "total_favorited": 10851,
        "avatar_thumb": {"url_list": ["https://p3.douyinpic.com/avatar.heic"]},
    }
    user.update(extra)
    return user


def make_aweme(aweme_id="7686764162022016507", *, desc="一条口播视频", create_time=1789714248, kind="video", **extra):
    item = {
        "aweme_id": aweme_id,
        "aweme_type": 0,
        "desc": desc,
        "create_time": create_time,
        "is_top": 0,
        "statistics": {"digg_count": 315, "comment_count": 24, "share_count": 57, "collect_count": 264, "play_count": 0},
        "video": {
            "duration": 124412,
            "cover": {"url_list": ["https://p3.douyinpic.com/cover.jpeg"]},
            "play_addr_265": {"url_list": ["https://v.douyin.com/play265.mp4"]},
            "play_addr_h264": {"url_list": ["https://v.douyin.com/play264.mp4"]},
            "bit_rate": [{"gear_name": "720p", "play_addr": {"url_list": ["https://v.douyin.com/720.mp4"]}}],
        },
        "share_url": f"https://www.iesdouyin.com/share/video/{aweme_id}/",
    }
    if kind == "image":
        item["aweme_type"] = 2
        item["video"] = {"duration": 0, "cover": {"url_list": ["https://p3.douyinpic.com/cover2.jpeg"]}}
        item["images"] = [{"url_list": ["https://p3.douyinpic.com/1.jpeg"]}, {"url_list": ["https://p3.douyinpic.com/2.jpeg"]}]
    item.update(extra)
    return item


class NormalizeTest(unittest.TestCase):
    def test_profile_keeps_counts_and_avatar(self):
        profile = normalize_douyin_user(make_user())
        self.assertEqual(profile["secUserId"], SEC_UID_A)
        self.assertEqual(profile["nickname"], "一页枝鸥")
        self.assertEqual(profile["followerCount"], 5704)
        self.assertEqual(profile["avatarUrl"], "https://p3.douyinpic.com/avatar.heic")

    def test_missing_counts_stay_none_instead_of_zero(self):
        profile = normalize_douyin_user({"sec_uid": SEC_UID_A, "nickname": "x"})
        self.assertIsNone(profile["followerCount"])
        self.assertIsNone(profile["awemeCount"])

    def test_video_work_keeps_media_and_metrics(self):
        work = normalize_douyin_aweme(make_aweme(), blogger_id="b1", discovered_at="2026-09-20T05:00:00+00:00")
        self.assertEqual(work["kind"], "video")
        self.assertEqual(work["metrics"], {"likes": 315, "comments": 24, "shares": 57, "collects": 264})
        self.assertEqual(work["durationSeconds"], 124)
        self.assertIn("https://v.douyin.com/play265.mp4", work["mediaUrls"])
        self.assertNotIn("plays", work["metrics"])

    def test_image_post_is_marked_and_uses_image_cover(self):
        work = normalize_douyin_aweme(make_aweme(kind="image"), blogger_id="b1", discovered_at="2026-09-20T05:00:00+00:00")
        self.assertEqual(work["kind"], "image")
        self.assertEqual(work["mediaUrls"], [])
        self.assertEqual(work["imageCount"], 2)
        self.assertTrue(work["coverUrl"].endswith("cover2.jpeg"))

    def test_missing_id_is_dropped(self):
        self.assertIsNone(normalize_douyin_aweme({"desc": "没有 id"}, blogger_id="b1", discovered_at="2026-09-20T05:00:00+00:00"))

    def test_missing_share_url_falls_back_to_work_page(self):
        item = make_aweme()
        item.pop("share_url")
        work = normalize_douyin_aweme(item, blogger_id="b1", discovered_at="2026-09-20T05:00:00+00:00")
        self.assertEqual(work["shareUrl"], "https://www.douyin.com/video/7686764162022016507")


class MonitorStoreTest(unittest.TestCase):
    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        self.store = MonitorStore(Path(self._temp_dir.name))
        self.blogger = self.store.upsert_blogger(normalize_douyin_user(make_user()))
        self.blogger_id = self.blogger["id"]

    def tearDown(self):
        self._temp_dir.cleanup()

    def collect(self, works, *, baseline=False, at="2026-09-20T05:00:00+00:00"):
        records = [normalize_douyin_aweme(work, blogger_id=self.blogger_id, discovered_at=at) for work in works]
        return self.store.upsert_works(self.blogger_id, [item for item in records if item], collected_at=at, baseline=baseline)

    def test_same_sec_user_is_shared_instead_of_duplicated(self):
        again = self.store.upsert_blogger(normalize_douyin_user(make_user(nickname="改名了")))
        self.assertEqual(again["id"], self.blogger_id)
        self.assertEqual(len(self.store.list_bloggers()), 1)
        self.assertEqual(self.store.blogger_by_sec_user(SEC_UID_A)["nickname"], "改名了")

    def test_follow_state_is_per_account(self):
        self.store.follow("acc-1", self.blogger_id, interval_minutes=360)
        self.store.follow("acc-2", self.blogger_id, interval_minutes=60)
        self.store.follow("acc-3", self.blogger_id, note="先不看", priority=False)
        self.store.update_follow("acc-3", self.blogger_id, {"enabled": False})
        self.assertEqual(self.store.account_blogger_ids("acc-2"), [self.blogger_id])
        self.store.unfollow("acc-2", self.blogger_id)
        self.assertEqual(self.store.account_blogger_ids("acc-2"), [])
        self.assertEqual(self.store.account_blogger_ids("acc-1"), [self.blogger_id])
        self.assertEqual(len(self.store.list_bloggers()), 1, "共享博主记录保留")

    def test_follow_list_uses_the_requested_page_size(self):
        for index in range(5):
            blogger = self.store.upsert_blogger(
                normalize_douyin_user(make_user(nickname=f"博主{index}", sec_uid=f"{SEC_UID_A[:-1]}{index}"))
            )
            self.store.follow("acc-1", blogger["id"])
        default = self.store.list_follows("acc-1")
        self.assertEqual(len(default["items"]), 3, "不传条数时仍按服务端默认分页")
        self.assertEqual(default["pageCount"], 2)
        fitted = self.store.list_follows("acc-1", page_size=8)
        self.assertEqual(len(fitted["items"]), 5, "一屏放得下就都在第一页")
        self.assertEqual(fitted["pageCount"], 1, "放得下时不再多出一页")
        narrowed = self.store.list_follows("acc-1", page_size=2, page=2)
        self.assertEqual(len(narrowed["items"]), 2)

    def test_blogger_count_follows_the_works_date_filter(self):
        """左侧博主行的条数要跟作品动态的日期筛选同一个口径。"""
        self.store.follow("acc-1", self.blogger_id)
        now = datetime.now(timezone.utc)
        self.collect(
            [
                make_aweme("111", create_time=int(now.timestamp())),
                make_aweme("222", create_time=int((now - timedelta(days=3)).timestamp())),
                make_aweme("333", create_time=int((now - timedelta(days=20)).timestamp())),
            ]
        )
        today = self.store.list_follows("acc-1")["items"][0]
        self.assertEqual(today["workWindow"], "today", "默认仍按今天统计")
        self.assertEqual(today["todayWorkCount"], 1)
        self.assertEqual(today["rangeWorkCount"], 1)

        week = self.store.list_follows("acc-1", day="7d")
        self.assertEqual(week["workWindow"], "7d")
        self.assertEqual(week["items"][0]["rangeWorkCount"], 2, "最近 7 天包含今天和 3 天前")
        self.assertEqual(week["items"][0]["workCount"], 3, "全部作品数不受筛选影响")

        month = self.store.list_follows("acc-1", day="30d")["items"][0]
        self.assertEqual(month["rangeWorkCount"], 3)

        everything = self.store.list_follows("acc-1", day="all")["items"][0]
        self.assertEqual(everything["rangeWorkCount"], 3)

        unknown = self.store.list_follows("acc-1", day="谁知道")
        self.assertEqual(unknown["workWindow"], "today", "非法取值退回今天，不报错")

    def test_blogger_order_follows_the_displayed_count(self):
        other = self.store.upsert_blogger(normalize_douyin_user(make_user(nickname="另一位", sec_uid=SEC_UID_B)))
        self.store.follow("acc-1", self.blogger_id)
        self.store.follow("acc-1", other["id"])
        now = datetime.now(timezone.utc)
        self.collect([make_aweme("111", create_time=int(now.timestamp()))])
        self.store.upsert_works(
            other["id"],
            [
                normalize_douyin_aweme(make_aweme("222", create_time=int((now - timedelta(days=2)).timestamp())), blogger_id=other["id"], discovered_at=now.isoformat()),
                normalize_douyin_aweme(make_aweme("333", create_time=int((now - timedelta(days=3)).timestamp())), blogger_id=other["id"], discovered_at=now.isoformat()),
            ],
            collected_at=now.isoformat(),
        )
        by_week = self.store.list_follows("acc-1", day="7d")["items"]
        self.assertEqual(by_week[0]["id"], other["id"], "最近 7 天里作品多的排前面")
        by_today = self.store.list_follows("acc-1")["items"]
        self.assertEqual(by_today[0]["id"], self.blogger_id, "按今天统计时今天有作品的排前面")

    def test_first_round_is_baseline_and_later_works_count_as_new(self):
        self.store.follow("acc-1", self.blogger_id)
        self.collect([make_aweme("111")], baseline=True)
        self.store.record_collection(self.blogger_id, status="success", baseline_at="2026-09-20T05:00:00+00:00")
        self.assertEqual(self.store.overview("acc-1")["newToday"], 0, "首次导入的历史作品不算今天的新发现")
        second = self.collect([make_aweme("222")], at=datetime.now(timezone.utc).isoformat())
        self.assertEqual(second["added"], 1)
        self.assertEqual(self.store.overview("acc-1")["newToday"], 1)
        work = self.store.get_work("222")
        self.assertTrue(is_new_work(work, datetime.now(timezone.utc).astimezone().date()))

    def test_every_round_appends_a_snapshot_even_without_metric_change(self):
        self.collect([make_aweme("111")], at="2026-09-20T05:00:00+00:00")
        self.collect([make_aweme("111")], at="2026-09-20T06:00:00+00:00")
        snapshots = self.store.get_work("111")["snapshots"]
        self.assertEqual(len(snapshots), 2, "指标没变化也要按每一轮记录")
        self.assertEqual([item["at"] for item in snapshots], ["2026-09-20T05:00:00+00:00", "2026-09-20T06:00:00+00:00"])
        changed = make_aweme("111")
        changed["statistics"] = {**changed["statistics"], "digg_count": 400}
        self.collect([changed], at="2026-09-20T07:00:00+00:00")
        self.assertEqual(len(self.store.get_work("111")["snapshots"]), 3)
        self.assertEqual(self.store.get_work("111")["metrics"]["likes"], 400)

    def test_snapshots_are_capped_at_the_limit(self):
        limit = MONITOR_SNAPSHOT_LIMIT
        for index in range(limit + 3):
            self.collect([make_aweme("111")], at=f"2026-09-20T05:{index:02d}:00+00:00")
        snapshots = self.store.get_work("111")["snapshots"]
        self.assertEqual(len(snapshots), limit)
        self.assertEqual(snapshots[-1]["at"], f"2026-09-20T05:{limit + 2:02d}:00+00:00")

    def test_like_trend_is_sampled_for_the_list_view(self):
        for index in range(MONITOR_TREND_POINTS_MAX + 5):
            work = make_aweme("111")
            work["statistics"] = {**work["statistics"], "digg_count": 100 + index}
            self.collect([work], at=f"2026-09-20T05:{index:02d}:00+00:00")
        self.store.follow("acc-1", self.blogger_id)
        trend = self.store.list_works("acc-1", day="all")["items"][0]["likeTrend"]
        self.assertEqual(len(trend), MONITOR_TREND_POINTS_MAX, "超出上限时等距采样")
        self.assertEqual(trend[0], 100, "保留最早一个点")
        self.assertEqual(trend[-1], 100 + MONITOR_TREND_POINTS_MAX + 4, "保留最新一个点")

    def test_like_trend_needs_at_least_two_points(self):
        self.store.follow("acc-1", self.blogger_id)
        self.collect([make_aweme("111")])
        self.assertEqual(self.store.list_works("acc-1", day="all")["items"][0]["likeTrend"], [])

    def test_monitored_flag_follows_the_latest_first_page(self):
        self.store.follow("acc-1", self.blogger_id)
        self.collect([make_aweme("111"), make_aweme("222")], at="2026-09-20T05:00:00+00:00")
        self.store.record_collection(self.blogger_id, status="success", first_page_at="2026-09-20T05:00:00+00:00")
        self.assertTrue(self.store.get_work("111")["firstPageAt"])
        items = {item["id"]: item for item in self.store.list_works("acc-1", day="all")["items"]}
        self.assertTrue(items["111"]["monitored"])
        self.assertTrue(items["222"]["monitored"])

        # 下一轮只返回 222：111 已经落出第一页，标签要跟着消失。
        self.collect([make_aweme("222")], at="2026-09-20T06:00:00+00:00")
        self.store.record_collection(self.blogger_id, status="success", first_page_at="2026-09-20T06:00:00+00:00")
        items = {item["id"]: item for item in self.store.list_works("acc-1", day="all")["items"]}
        self.assertFalse(items["111"]["monitored"])
        self.assertTrue(items["222"]["monitored"])

    def test_failed_round_keeps_the_previous_monitored_marking(self):
        self.store.follow("acc-1", self.blogger_id)
        self.collect([make_aweme("111")], at="2026-09-20T05:00:00+00:00")
        self.store.record_collection(self.blogger_id, status="success", first_page_at="2026-09-20T05:00:00+00:00")
        # 失败的一轮不写 firstPageAt，标签不应该因为一次失败闪掉。
        self.store.record_collection(self.blogger_id, status="failed", error="data_service 请求失败。")
        self.assertEqual(self.store.list_works("acc-1", day="all")["items"][0]["monitored"], True)

    def test_works_are_limited_to_followed_bloggers(self):
        self.store.follow("acc-1", self.blogger_id)
        self.collect([make_aweme("111"), make_aweme("222", kind="image")])
        self.assertEqual(self.store.list_works("acc-2", day="all")["total"], 0, "没关注的账号看不到作品")
        self.assertEqual(self.store.list_works("acc-1", day="all")["total"], 2)
        self.assertEqual(self.store.list_works("acc-1", day="all")["items"][0]["kind"] in {"video", "image"}, True)

    def test_saved_state_is_per_account(self):
        self.store.follow("acc-1", self.blogger_id)
        self.collect([make_aweme("111")])
        self.store.set_saved("acc-1", "111", True)
        self.assertEqual(self.store.list_works("acc-1", work_filter="saved", day="all")["total"], 1)
        self.assertEqual(self.store.list_works("acc-2", work_filter="saved", day="all")["total"], 0)
        self.assertFalse(self.store.is_saved("acc-2", "111"))
        self.store.set_saved("acc-1", "111", False)
        self.assertEqual(self.store.list_works("acc-1", work_filter="saved", day="all")["total"], 0)

    def test_work_list_paginates_newest_first(self):
        self.store.follow("acc-1", self.blogger_id)
        self.collect([make_aweme(str(1000 + index), create_time=1789714248 + index * 3600) for index in range(7)])
        page = self.store.list_works("acc-1", day="all", page=2, page_size=3)
        self.assertEqual(page["total"], 7)
        self.assertEqual(page["pageCount"], 3)
        self.assertEqual(len(page["items"]), 3)
        self.assertGreater(page["items"][0]["publishedAt"], page["items"][1]["publishedAt"])

    def test_work_date_range_filters_use_beijing_days(self):
        self.store.follow("acc-1", self.blogger_id)
        today = datetime.now(timezone.utc).astimezone().date()
        # 造出今天、3 天前、10 天前、20 天前、40 天前的作品各一条。
        offsets = [0, 3, 10, 20, 40]
        works = []
        for index, offset in enumerate(offsets):
            moment = datetime(today.year, today.month, today.day, 12, 0, tzinfo=timezone.utc) - timedelta(days=offset)
            works.append(make_aweme(str(900 + index), create_time=int(moment.timestamp())))
        self.collect(works)

        def days_for(day):
            listed = self.store.list_works("acc-1", day=day, page_size=50)
            return sorted(offsets[index] for index in range(len(offsets)) if str(900 + index) in [item["id"] for item in listed["items"]])

        self.assertEqual(days_for("today"), [0])
        self.assertEqual(days_for("7d"), [0, 3], "最近 7 天包含今天")
        self.assertEqual(days_for("15d"), [0, 3, 10])
        self.assertEqual(days_for("30d"), [0, 3, 10, 20])
        self.assertEqual(days_for("all"), [0, 3, 10, 20, 40])

    def test_unknown_date_filter_falls_back_to_today(self):
        self.store.follow("acc-1", self.blogger_id)
        self.collect([make_aweme("111", create_time=int(datetime.now(timezone.utc).timestamp()))])
        listed = self.store.list_works("acc-1", day="whatever")
        self.assertEqual(listed["total"], 1, "未知筛选值按默认的今天处理")

    def test_blocking_status_stops_auto_collection_until_refollowed(self):
        self.store.follow("acc-1", self.blogger_id)
        self.store.record_collection(self.blogger_id, status="auth_required", error="鉴权失败")
        self.assertEqual(self.store.due_bloggers(), [])
        self.store.follow("acc-1", self.blogger_id)
        self.assertEqual(self.store.due_bloggers(), [])
        due = datetime.fromisoformat(self.store.get_blogger(self.blogger_id)["collection"]["nextCheckAt"])
        self.assertEqual(self.store.due_bloggers(now=due), [self.blogger_id])

    def test_release_login_blocks_clears_login_but_keeps_balance_block(self):
        """登录后只清登录类阻断：余额不足仍要停在阻断状态，不许被一起放行。"""
        self.store.follow("acc-1", self.blogger_id, interval_minutes=360)
        self.store.record_collection(self.blogger_id, status="auth_required", error="请先登录后再使用该功能。",
                                     error_code="needs_relogin")
        broke = self.store.upsert_blogger(normalize_douyin_user(make_user(nickname="余额不足", sec_uid=SEC_UID_B)))
        self.store.follow("acc-1", broke["id"], interval_minutes=360)
        self.store.record_collection(broke["id"], status="insufficient_balance", error="积分不足，请先订阅套餐。")

        result = self.store.release_login_blocks()
        self.assertEqual(result["released"], 1)
        released = self.store.get_blogger(self.blogger_id)["collection"]
        self.assertEqual(released["status"], "idle")
        self.assertEqual(released["lastError"], "")
        self.assertEqual(released["lastErrorCode"], "")
        self.assertGreater(datetime.fromisoformat(released["nextCheckAt"]), datetime.now(timezone.utc))
        kept = self.store.get_blogger(broke["id"])["collection"]
        self.assertEqual(kept["status"], "insufficient_balance")
        self.assertEqual(kept["lastError"], "积分不足，请先订阅套餐。")
        # 放行后只回到待采：间隔未到不立刻补采，到点自然进队列。
        self.assertEqual(self.store.due_bloggers(), [])
        later = datetime.fromisoformat(released["nextCheckAt"])
        self.assertIn(self.blogger_id, self.store.due_bloggers(now=later))
        self.assertNotIn(broke["id"], self.store.due_bloggers(now=later))

    def test_legacy_login_message_without_code_is_released(self):
        """升级前写入的旧记录没有错误码，只靠文案也能识别成登录问题。"""
        self.store.follow("acc-1", self.blogger_id)
        self.store.record_collection(self.blogger_id, status="auth_required", error="请先登录后再使用该功能。")
        self.store.release_login_blocks()
        self.assertEqual(self.store.get_blogger(self.blogger_id)["collection"]["status"], "idle")

    def test_release_login_blocks_clears_login_recommendation_job_only(self):
        self.store.set_recommendation_job("acc-1", "failed", error="请先登录后再使用该功能。", error_code="needs_relogin")
        self.store.set_recommendation_job("acc-2", "failed", error="模型服务暂时不可用，请稍后再试。",
                                          error_code="model_unavailable")
        result = self.store.release_login_blocks()
        self.assertEqual(result["jobs"], 1)
        released = self.store.get_recommendation("acc-1")
        self.assertEqual(released["status"], "idle")
        self.assertEqual(released["error"], "")
        self.assertEqual(released["errorCode"], "")
        kept = self.store.get_recommendation("acc-2")
        self.assertEqual(kept["status"], "failed")
        self.assertEqual(kept["error"], "模型服务暂时不可用，请稍后再试。")

    def test_blogger_view_exposes_last_error_code(self):
        self.store.follow("acc-1", self.blogger_id)
        self.store.record_collection(self.blogger_id, status="auth_required", error="登录已失效，请重新登录。",
                                     error_code="needs_relogin")
        listed = self.store.list_follows("acc-1")
        self.assertEqual(listed["items"][0]["lastErrorCode"], "needs_relogin")

    def test_next_check_interval_blocks_early_collection(self):
        self.store.follow("acc-1", self.blogger_id, interval_minutes=360)
        self.store.record_collection(self.blogger_id, status="success")
        self.store.schedule_next_check(self.blogger_id)
        self.assertEqual(self.store.due_bloggers(), [])
        self.assertEqual(
            self.store.due_bloggers(now=datetime.fromisoformat(self.store.get_blogger(self.blogger_id)["collection"]["nextCheckAt"])),
            [self.blogger_id],
        )

    def test_reset_running_clears_interrupted_collection_and_job(self):
        self.store.follow("acc-1", self.blogger_id)
        self.store.mark_collect_started(self.blogger_id)
        self.store.set_recommendation_job("acc-1", "running")
        self.store.reset_running()
        self.assertEqual(self.store.get_blogger(self.blogger_id)["collection"]["status"], "idle")
        self.assertEqual(self.store.get_recommendation("acc-1")["status"], "unconfirmed")
        self.assertEqual(self.store.due_bloggers(), [])

    def test_usage_ledger_tracks_today_and_total(self):
        self.store.record_requests("posts", 3)
        self.store.record_requests("profile", 1)
        usage = self.store.usage_view()
        self.assertEqual(usage["requests"], 4)
        self.assertEqual(usage["todayRequests"], 4)
        self.assertEqual(usage["todayBreakdown"], {"posts": 3, "profile": 1})
        self.assertAlmostEqual(usage["estimatedCostUsd"], 0.004)

    def test_account_usage_isolated_persisted_and_rolls_over(self):
        with patch("app.monitor.local_day", return_value="2026-10-07"):
            self.store.record_requests("posts", 9)  # Legacy global history.
            self.assertEqual(self.store.overview("acc-1")["usage"]["todayRequests"], 0)
            self.store.record_requests("profile", 1, account_ids=("acc-1",))
            self.store.record_requests("posts", 2, account_ids=("acc-1", "acc-2", "acc-2"))
            reloaded = MonitorStore(self.store._workspace_dir)
            self.assertEqual(reloaded.overview("acc-1")["usage"]["todayRequests"], 3)
            self.assertEqual(reloaded.overview("acc-2")["usage"]["todayRequests"], 2)
            self.assertEqual(reloaded.overview("acc-3")["usage"]["todayRequests"], 0)
            self.assertEqual(reloaded.usage_view()["todayRequests"], 12)
        with patch("app.monitor.local_day", return_value="2026-10-08"):
            self.store.record_requests("posts", 1, account_ids=("acc-2",))
            self.assertEqual(self.store.overview("acc-1")["usage"]["todayRequests"], 0)
            self.assertEqual(self.store.overview("acc-1")["usage"]["requests"], 3)
            self.assertEqual(self.store.overview("acc-2")["usage"]["todayRequests"], 1)

    def test_settings_normalize_invalid_values(self):
        settings = self.store.save_settings({"intervalMinutes": 7, "aiDailyTime": "99:99", "collectEnabled": False})
        self.assertEqual(settings["intervalMinutes"], 360)
        self.assertEqual(settings["aiDailyTime"], MONITOR_DEFAULT_AI_TIME)
        self.assertFalse(settings["collectEnabled"])
        self.assertNotIn("channel", settings)
        self.assertEqual(self.store.due_bloggers(), [])

    def test_recommendations_are_per_account(self):
        item = {"schemaVersion": 2, "sourceWorkId": "1", "sourceWork": {"id": "1", "title": "选题一"}, "title": "选题一", "priority": "primary", "references": []}
        self.store.save_recommendation("acc-1", items=[item], window={"note": "今天"}, inputs={"monitorWorkCount": 3})
        self.assertEqual(len(self.store.get_recommendation("acc-1")["items"]), 1)
        self.assertEqual(self.store.get_recommendation("acc-2")["items"], [])
        self.store.dismiss_recommendation("acc-1", "monitor:1")
        self.assertTrue(self.store.get_recommendation("acc-1")["items"][0]["dismissed"])
        self.store.restore_recommendation("acc-1", "monitor:1")
        self.assertFalse(self.store.get_recommendation("acc-1")["items"][0]["dismissed"])
        self.store.mark_recommendation_topic("acc-1", "monitor:1", "topic-9")
        self.assertEqual(self.store.get_recommendation("acc-1")["items"][0]["topicId"], "topic-9")
        with self.assertRaises(ValueError):
            self.store.dismiss_recommendation("acc-1", "missing")

    def test_delete_account_keeps_shared_works(self):
        self.store.follow("acc-1", self.blogger_id)
        self.store.follow("acc-2", self.blogger_id)
        self.collect([make_aweme("111")])
        self.store.set_saved("acc-1", "111", True)
        self.assertEqual(self.store.delete_account("acc-1"), 1)
        self.assertEqual(self.store.account_blogger_ids("acc-1"), [])
        self.assertEqual(self.store.list_works("acc-2", day="all")["total"], 1)

    def test_covers_are_cached_locally_and_reject_unsafe_names(self):
        self.store.follow("acc-1", self.blogger_id)
        self.collect([make_aweme("111")])
        self.assertIsNone(self.store.cover_file("111"), "没有缓存时不返回路径")
        self.assertIsNone(self.store.cover_file("../../etc/passwd"), "拒绝路径穿透")
        covers = self.store.covers_dir
        covers.mkdir(parents=True, exist_ok=True)
        (covers / "111.jpg").write_bytes(b"\xff\xd8fake")
        self.assertEqual(self.store.cover_file("111"), covers / "111.jpg")
        self.assertIn("coverSrc", self.store.work_detail("111", "acc-1"))

    def test_avatars_are_cached_locally_and_reject_unsafe_names(self):
        self.store.follow("acc-1", self.blogger_id)
        self.assertIsNone(self.store.avatar_file("../secret"), "拒绝路径穿透")
        avatars = self.store.avatars_dir
        avatars.mkdir(parents=True, exist_ok=True)
        (avatars / f"{self.blogger_id}.jpg").write_bytes(b"\xff\xd8fake")
        self.assertEqual(self.store.avatar_file(self.blogger_id), avatars / f"{self.blogger_id}.jpg")
        entry = self.store.list_follows("acc-1")["items"][0]
        self.assertEqual(entry["avatarSrc"], f"/api/monitor/avatars/{self.blogger_id}")
        self.assertTrue(entry["avatarUrl"], "原始头像地址仍然保留给联调排查")

    def test_blogger_without_avatar_has_no_avatar_source(self):
        bare = self.store.upsert_blogger(normalize_douyin_user({"sec_uid": SEC_UID_B, "nickname": "无头像"}))
        self.store.follow("acc-1", bare["id"])
        entry = next(item for item in self.store.list_follows("acc-1")["items"] if item["id"] == bare["id"])
        self.assertEqual(entry["avatarSrc"], "", "没有头像地址时不要给出会 404 的链接")

    def test_recommendation_key_is_stable_for_the_same_direction(self):
        first = {"title": "同一选题", "references": ["a", "b"]}
        second = {"title": "同一选题", "references": ["a"]}
        self.assertEqual(recommendation_key(first), recommendation_key(second))
        self.assertNotEqual(recommendation_key(first), recommendation_key({"title": "换个标题", "references": ["a"]}))

    def test_history_baseline_is_excluded_from_ai_candidates_by_default(self):
        self.store.follow("acc-1", self.blogger_id)
        self.collect([make_aweme("111")], baseline=True, at="2026-09-20T05:00:00+00:00")
        self.collect([make_aweme("222")], at="2026-09-20T05:05:00+00:00")
        fresh = self.store.recommendation_works("acc-1", since="2026-09-20T00:00:00+08:00")
        self.assertEqual([item["id"] for item in fresh], ["222"], "基线作品不当成今日热点")
        with_baseline = self.store.recommendation_works("acc-1", since="2026-09-20T00:00:00+08:00", include_baseline=True)
        self.assertEqual(sorted(item["id"] for item in with_baseline), ["111", "222"])
        no_filter = self.store.recommendation_works("acc-1")
        self.assertEqual([item["id"] for item in no_filter], ["222"], "不带时间条件时也默认排除基线")

    def test_ai_due_time_uses_beijing_clock(self):
        settings = {"aiEnabled": True, "aiDailyTime": "10:30"}
        early = datetime(2026, 9, 20, 1, 0, tzinfo=timezone.utc)
        late = datetime(2026, 9, 20, 3, 0, tzinfo=timezone.utc)
        self.assertFalse(ai_due_at(settings, now=early))
        self.assertTrue(ai_due_at(settings, now=late))
        self.assertFalse(ai_due_at({**settings, "aiEnabled": False}, now=late))


class RecommendationContextTest(unittest.TestCase):
    def test_context_keeps_gaps_explicit(self):
        context = build_recommendation_context(
            account_name="联调账号",
            business_positioning="AI 效率培训",
            target_audience="小团队负责人",
            monitor_works=[
                {"id": "a1", "title": "一条作品", "bloggerName": "博主", "metrics": {"likes": None, "comments": 3, "shares": None, "collects": None}},
            ],
            review_works=[{
                "title": "自己的一条",
                "publishedAtIso": "2026-09-19T00:00:00+00:00",
                "metrics": {"views": 100, "likes": 5, "saves": 1, "completionRate": None},
                "note": "结尾太快",
            }],
            existing_topics=[{"title": "已经做过的选题", "weekStart": "2026-09-14", "category": "daily"}],
            dismissed=[{"key": "k", "title": "不要这个方向"}],
            window={"note": "今天新发现的作品"},
            today="2026-09-20",
        )
        self.assertEqual(context["account"]["businessPositioning"], "AI 效率培训")
        self.assertIsNone(context["monitorWorks"][0]["metrics"]["likes"])
        self.assertEqual(context["monitorWorks"][0]["metrics"]["comments"], 3)
        self.assertEqual(context["review"]["withMetrics"], 1)
        self.assertEqual(context["review"]["notes"][0]["note"], "结尾太快")
        self.assertEqual(context["existingTopics"][0]["title"], "已经做过的选题")
        self.assertEqual(context["dismissed"][0]["title"], "不要这个方向")
        self.assertFalse(context["monitorWorksTruncated"])


def to_platform_item(aweme):
    """把测试用的旧结构作品转成创作服务归一化后的条目。

    平台只给稳定字段（id/desc/createTime/cover/duration/author/statistics），
    采集侧再还原成工作台内部形状，所以这里按平台的对外结构构造。
    """
    video = aweme.get("video") or {}
    author = aweme.get("author") or {}
    statistics = aweme.get("statistics") or {}
    cover = video.get("cover") or {}
    return {
        "id": aweme.get("aweme_id"),
        "desc": aweme.get("desc"),
        "createTime": aweme.get("create_time"),
        "shareUrl": aweme.get("share_url"),
        "duration": video.get("duration"),
        "cover": (cover.get("url_list") or [""])[0],
        "author": {
            "secUid": author.get("sec_uid"),
            "uid": author.get("uid"),
            "nickname": author.get("nickname"),
            "uniqueId": author.get("unique_id"),
            "followerCount": author.get("follower_count"),
        },
        "statistics": dict(statistics),
    }


def to_platform_profile(user):
    return {
        "secUid": user.get("sec_uid"),
        "uid": user.get("uid"),
        "uniqueId": user.get("unique_id"),
        "nickname": user.get("nickname"),
        "signature": user.get("signature"),
        "avatar": ((user.get("avatar_thumb") or {}).get("url_list") or [""])[0],
        "statistics": {
            "followerCount": user.get("follower_count"),
            "followingCount": user.get("following_count"),
            "awemeCount": user.get("aweme_count"),
            "totalFavorited": user.get("total_favorited"),
        },
    }


class FakeDataClient:
    """采集链路替身：按平台归一化结构返回一页结果，不发真实请求。"""

    def __init__(self, *, pages=None, profile_error=None, posts_error=None):
        self.pages = list(pages if pages is not None else [[make_aweme("111")]])
        self.profile_error = profile_error
        self.posts_error = posts_error
        self.request_count = 0
        self.pages_served = 0

    @classmethod
    def from_settings(cls, _settings):
        return cls()

    async def query(self, capability, params=None, cursor=None):
        self.request_count += 1
        if capability == "profile":
            if self.profile_error:
                raise self.profile_error
            return {"page": {"kind": "profile", "profile": to_platform_profile(make_user())},
                    "taskId": "T-profile", "charged": "0.02", "reserved": "0.00"}
        if self.posts_error:
            raise self.posts_error
        self.pages_served += 1
        batch = [to_platform_item(item) for item in (self.pages.pop(0) if self.pages else [])]
        has_more = bool(self.pages)
        return {
            "page": {"kind": "posts", "count": len(batch), "hasMore": has_more,
                     "cursor": "opaque-2" if has_more else "", "items": batch},
            "taskId": "T-posts", "charged": "0.02", "reserved": "0.00",
        }


class CollectionTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        root = Path(self._temp_dir.name)
        self.store = MonitorStore(root / "workspace")
        self.blogger = self.store.upsert_blogger(normalize_douyin_user(make_user()))
        self.blogger_id = self.blogger["id"]
        self.store.follow("acc-1", self.blogger_id)
        patcher = patch.object(main_module, "monitor_store", self.store)
        patcher.start()
        self.addCleanup(patcher.stop)
        main_module._monitor_semaphores.clear()

    def tearDown(self):
        self._temp_dir.cleanup()

    async def run_round(self, fake):
        # 必须 await 在 patch 生效期间：采集协程真正执行时客户端才被取用。
        with patch.object(main_module, "_data_client", lambda: fake):
            return await main_module._run_monitor_collection(self.blogger_id, trigger="manual")

    async def test_successful_round_saves_works_and_baseline(self):
        fake = FakeDataClient(pages=[[make_aweme("111"), make_aweme("222")]])
        result = await self.run_round(fake)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["merge"]["added"], 2)
        self.assertEqual(result["requests"], 1, "刚写入的资料当天不重复请求")
        self.assertEqual(self.store.get_blogger(self.blogger_id)["collection"]["status"], "success")
        self.assertTrue(self.store.get_blogger(self.blogger_id)["baselineAt"])
        self.assertEqual(self.store.usage_view()["todayRequests"], 1)

    async def test_manual_round_counts_only_initiating_account(self):
        self.store.follow("acc-2", self.blogger_id)
        fake = FakeDataClient(pages=[[]])
        with patch.object(main_module, "_data_client", lambda: fake):
            await main_module._run_monitor_collection(self.blogger_id, account_id="acc-1")
        self.assertEqual(self.store.overview("acc-1")["usage"]["todayRequests"], 1)
        self.assertEqual(self.store.overview("acc-2")["usage"]["todayRequests"], 0)

    async def test_schedule_counts_followers_at_start_and_deduplicates(self):
        self.store.follow("acc-2", self.blogger_id)
        entered, release = asyncio.Event(), asyncio.Event()
        fake = FakeDataClient(pages=[[]])
        original_query = fake.query

        async def delayed_query(*args, **kwargs):
            entered.set()
            await release.wait()
            return await original_query(*args, **kwargs)

        fake.query = delayed_query
        with patch.object(main_module, "_data_client", lambda: fake), patch.object(main_module, "_workbench_ready", return_value=True):
            self.assertEqual(main_module._start_monitor_collection(self.blogger_id, trigger="schedule"), "started")
            task = main_module._monitor_jobs[self.blogger_id]
            await entered.wait()
            self.assertEqual(main_module._start_monitor_collection(self.blogger_id, trigger="manual", account_id="acc-3"), "running")
            self.store.unfollow("acc-2", self.blogger_id)
            self.store.follow("acc-3", self.blogger_id)
            release.set()
            await task
        self.assertEqual(fake.request_count, 1)
        self.assertEqual(self.store.usage_view()["todayRequests"], 1)
        for account in ("acc-1", "acc-2"):
            self.assertEqual(self.store.overview(account)["usage"]["todayRequests"], 1)
        self.assertEqual(self.store.overview("acc-3")["usage"]["todayRequests"], 0)

    async def test_stale_profile_is_refreshed_once_per_round(self):
        fake = FakeDataClient(pages=[[make_aweme("111")]])
        with patch.object(main_module, "MONITOR_PROFILE_REFRESH_SECONDS", 0):
            result = await self.run_round(fake)
        self.assertEqual(result["requests"], 2, "资料过期时本人才会多花一次请求")
        self.assertEqual(self.store.usage_view()["todayBreakdown"], {"posts": 2})

    async def test_round_only_requests_the_latest_first_page(self):
        pages = [[make_aweme(str(100 + index))] for index in range(4)]
        fake = FakeDataClient(pages=pages)
        result = await self.run_round(fake)
        self.assertEqual(fake.pages_served, 1, "每轮只请求最新第一页，不再翻页补查")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["coverage"]["pages"], 1)
        self.assertEqual(result["coverage"]["fetched"], 1)
        self.assertEqual(result["requests"], 1, "资料当天已更新，本轮只有一次作品请求")
        collection = self.store.get_blogger(self.blogger_id)["collection"]
        self.assertEqual(collection["status"], "success")
        self.assertEqual(collection["lastError"], "")
        self.assertTrue(collection["firstPageAt"])

    async def test_round_records_a_snapshot_per_work_each_time(self):
        await self.run_round(FakeDataClient(pages=[[make_aweme("111"), make_aweme("222")]]))
        second = await self.run_round(FakeDataClient(pages=[[make_aweme("111"), make_aweme("222")]]))
        self.assertEqual(self.store.usage_view()["todayBreakdown"], {"posts": 2}, "作品接口每轮固定一次")
        self.assertEqual(len(self.store.get_work("111")["snapshots"]), 2, "指标没变也要每轮记录")
        self.assertEqual(second["merge"]["snapshots"], 2)
        self.assertEqual(second["merge"]["added"], 0)

    async def test_first_page_works_are_marked_monitored(self):
        await self.run_round(FakeDataClient(pages=[[make_aweme("111"), make_aweme("222")]]))
        collection = self.store.get_blogger(self.blogger_id)["collection"]
        self.assertEqual(self.store.get_work("111")["firstPageAt"], collection["firstPageAt"])

        # 下一轮第一页只剩 222，111 的标签随之消失。
        await self.run_round(FakeDataClient(pages=[[make_aweme("222")]]))
        self.assertNotEqual(self.store.get_work("111")["firstPageAt"], self.store.get_blogger(self.blogger_id)["collection"]["firstPageAt"])
        self.assertEqual(self.store.get_work("222")["firstPageAt"], self.store.get_blogger(self.blogger_id)["collection"]["firstPageAt"])

    async def test_auth_error_pauses_automatic_collection(self):
        fake = FakeDataClient(posts_error=PlatformDataError("permission_denied", "创作服务 Key 不可用，请在项目设置里确认。"))
        result = await self.run_round(fake)
        self.assertEqual(result["status"], "auth_required")
        self.assertEqual(self.store.get_blogger(self.blogger_id)["collection"]["status"], "auth_required")
        self.assertEqual(self.store.due_bloggers(), [])

    async def test_second_round_refreshes_metrics_without_duplicating_works(self):
        await self.run_round(FakeDataClient(pages=[[make_aweme("111")]]))
        changed = make_aweme("111")
        changed["statistics"] = {**changed["statistics"], "digg_count": 999}
        result = await self.run_round(FakeDataClient(pages=[[changed]]))
        self.assertEqual(result["merge"]["added"], 0)
        self.assertEqual(result["merge"]["updated"], 1)
        self.assertEqual(result["requests"], 1, "资料每天只更新一次")
        self.assertEqual(self.store.get_work("111")["metrics"]["likes"], 999)


class MonitorApiTest(unittest.TestCase):
    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        root = Path(self._temp_dir.name)
        self.workspace = WorkspaceStore(root / "workspace", root / "downloads")
        self.account = self.workspace.create_account("监控账号", "douyin")
        self.other = self.workspace.create_account("另一个账号", "douyin")
        self.store = MonitorStore(root / "workspace")
        self.real_subscription_store = main_module.subscription_store
        self.fake_data_client = FakeDataClient()
        # 付费入口的登录校验由 _require_workbench 统一把关，这里放行以便测试其余契约。
        for target, value in (
            ("app.main.workspace_store", self.workspace),
            ("app.main.monitor_store", self.store),
            ("app.main.subscription_store", SubscriptionStore(root / "workspace")),
            ("app.main._data_client", lambda: self.fake_data_client),
            ("app.main._check_review_schedule", AsyncMock()),
            ("app.main._check_radar_schedule", AsyncMock()),
            ("app.main._check_monitor_ai_schedule", AsyncMock()),
            ("app.main._check_monitor_schedule", AsyncMock()),
            ("app.main._require_workbench", lambda: None),
            ("app.main._workbench_ready", lambda: True),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.account_id = self.account["id"]
        main_module._monitor_semaphores.clear()

    def tearDown(self):
        self._temp_dir.cleanup()

    def add_blogger(self, *, share="https://www.douyin.com/user/" + SEC_UID_A):
        fake = FakeDataClient(pages=[[make_aweme("111")]])
        with patch.object(main_module, "_data_client", lambda: fake):
            with TestClient(app) as client:
                return client.post(
                    "/api/monitor/bloggers",
                    params={"accountId": self.account_id},
                    json={"shareText": share, "note": "对标", "priority": True, "intervalMinutes": 60},
                )

    def test_default_client_and_session_are_isolated(self):
        self.assertIsInstance(main_module._data_client(), FakeDataClient)
        self.assertIsNot(main_module.subscription_store, self.real_subscription_store)

    def seed_work(self, work_id="111"):
        blogger = self.store.upsert_blogger(normalize_douyin_user(make_user()))
        self.store.follow(self.account_id, blogger["id"])
        record = normalize_douyin_aweme(make_aweme(work_id), blogger_id=blogger["id"], discovered_at="2026-09-20T05:00:00+00:00")
        self.store.upsert_works(blogger["id"], [record], collected_at="2026-09-20T05:00:00+00:00")
        return blogger["id"]

    def test_add_blogger_reuses_shared_record(self):
        first = self.add_blogger()
        self.assertEqual(first.status_code, 200)
        blogger_id = first.json()["blogger"]["id"]
        second = self.add_blogger()
        body = second.json()
        self.assertEqual(body["blogger"]["id"], blogger_id)
        self.assertTrue(body["reused"])
        self.assertTrue(body["alreadyFollowing"])
        self.assertEqual(len(self.store.list_bloggers()), 1)

    def test_add_profile_is_account_scoped_and_cached_profile_is_not_counted_again(self):
        # Isolate the synchronous profile query from the separate background round.
        with patch.object(main_module, "_start_monitor_collection", return_value="running"):
            self.assertEqual(self.add_blogger().status_code, 200)
            self.assertEqual(self.add_blogger().status_code, 200)
        self.assertEqual(self.store.overview(self.account_id)["usage"]["todayBreakdown"], {"profile": 1})
        self.assertEqual(self.store.overview("other-account")["usage"]["todayRequests"], 0)
        self.assertEqual(self.store.usage_view()["todayRequests"], 1)

    def test_video_link_is_rejected_with_a_readable_message(self):
        async def reject(_text):
            raise DataServiceError("monitor_blogger_link_unsupported", "这是作品链接而不是博主主页。")

        # 主页链接解析在本地完成，不再依赖数据接口客户端。
        with patch.object(main_module, "resolve_creator_sec_user_id", reject):
            with TestClient(app) as client:
                response = client.post(
                    "/api/monitor/bloggers",
                    params={"accountId": self.account_id},
                    json={"shareText": "https://www.douyin.com/video/1"},
                )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "monitor_blogger_link_unsupported")

    def test_overview_and_works_are_scoped_to_the_account(self):
        self.seed_work()
        with TestClient(app) as client:
            overview = client.get("/api/monitor/overview", params={"accountId": self.account_id}).json()
            mine = client.get("/api/monitor/works", params={"accountId": self.account_id, "date": "all"}).json()
            theirs = client.get("/api/monitor/works", params={"accountId": self.other["id"], "date": "all"}).json()
            missing = client.get("/api/monitor/overview", params={"accountId": "nope"})
        self.assertEqual(overview["bloggerCount"], 1)
        self.assertEqual(mine["total"], 1)
        self.assertEqual(theirs["total"], 0)
        self.assertEqual(missing.status_code, 404)

    def test_blogger_list_page_size_comes_from_the_panel(self):
        for index in range(4):
            blogger = self.store.upsert_blogger(
                normalize_douyin_user(make_user(nickname=f"博主{index}", sec_uid=f"{SEC_UID_A[:-1]}{index}"))
            )
            self.store.follow(self.account_id, blogger["id"])
        with TestClient(app) as client:
            default = client.get("/api/monitor/bloggers", params={"accountId": self.account_id}).json()
            fitted = client.get("/api/monitor/bloggers", params={"accountId": self.account_id, "pageSize": 8}).json()
            narrow = client.get("/api/monitor/bloggers", params={"accountId": self.account_id, "pageSize": 2}).json()
            bogus = client.get("/api/monitor/bloggers", params={"accountId": self.account_id, "pageSize": -5}).json()
        self.assertEqual((len(default["items"]), default["pageCount"]), (3, 2), "不传 pageSize 时保持默认每页 3 条")
        self.assertEqual((len(fitted["items"]), fitted["pageCount"]), (4, 1), "面板够高时四条并到第一页")
        self.assertEqual((len(narrow["items"]), narrow["pageCount"]), (2, 2), "面板变矮时按新条数分页")
        self.assertEqual((len(bogus["items"]), bogus["pageCount"]), (3, 2), "非法条数退回默认值")

    def test_work_saved_state_is_per_account(self):
        self.seed_work()
        with TestClient(app) as client:
            saved = client.post("/api/monitor/works/111/saved", json={"accountId": self.account_id, "saved": True})
            mine = client.get("/api/monitor/works", params={"accountId": self.account_id, "filter": "saved", "date": "all"}).json()
            for_other = client.get("/api/monitor/works", params={"accountId": self.other["id"], "filter": "saved", "date": "all"}).json()
            unknown = client.post("/api/monitor/works/999/saved", json={"accountId": self.account_id, "saved": True})
        self.assertTrue(saved.json()["saved"])
        self.assertEqual(mine["total"], 1)
        self.assertEqual(for_other["total"], 0)
        self.assertEqual(unknown.status_code, 404)

    def test_recommendation_can_be_dismissed_and_adopted(self):
        self.store.save_recommendation(
            self.account_id,
            items=[{"schemaVersion": 2, "sourceWorkId": "1", "sourceWork": {"id": "1", "title": "建议一"}, "title": "建议一", "reason": "理由", "angle": "角度", "references": [], "priority": "primary"}],
            window={"note": "今天"},
            inputs={"monitorWorkCount": 1},
        )
        with TestClient(app) as client:
            dismissed = client.post("/api/monitor/recommendations/monitor:1/dismiss", params={"accountId": self.account_id}).json()
            restored = client.post("/api/monitor/recommendations/monitor:1/restore", params={"accountId": self.account_id}).json()
            missing = client.post("/api/monitor/recommendations/nope/dismiss", params={"accountId": self.account_id})
            adopted = client.post(
                "/api/monitor/recommendations/monitor:1/topic",
                json={"accountId": self.account_id, "title": "我自己改过的标题", "outline": "我的大纲", "category": "highlight", "format": "video", "weekPlan": "next"},
            )
            again = client.post("/api/monitor/recommendations/monitor:1/topic", json={"accountId": self.account_id, "title": "我自己改过的标题"})
        self.assertTrue(dismissed["items"][0]["dismissed"])
        self.assertFalse(restored["items"][0]["dismissed"])
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(adopted.status_code, 200)
        topic = adopted.json()["topic"]
        self.assertEqual(topic["title"], "我自己改过的标题")
        self.assertIn("我的切入角度", topic["outline"])
        self.assertIn("我的大纲", topic["outline"])
        self.assertEqual(adopted.json()["recommendation"]["items"][0]["topicId"], topic["id"])
        self.assertEqual(again.status_code, 409)
        self.assertEqual(len(self.workspace.list_topics(self.account_id)["items"]), 1)

    def test_settings_endpoint_validates_and_reports_usage(self):
        with TestClient(app) as client:
            saved = client.put("/api/monitor/settings", json={"intervalMinutes": 60, "aiDailyTime": "08:05"}).json()
            bad = client.put("/api/monitor/settings", json={"intervalMinutes": "abc"})
            empty = client.put("/api/monitor/settings", json={})
            listed = client.get("/api/monitor/settings").json()
        self.assertEqual(saved["settings"]["intervalMinutes"], 60)
        self.assertEqual(saved["settings"]["aiDailyTime"], "08:05")
        self.assertNotIn("channel", saved["settings"])
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(empty.status_code, 400)
        self.assertIn("creationConfigured", listed)
        self.assertIn(360, listed["intervalOptions"])

    def test_follow_update_and_unfollow_keep_shared_records(self):
        blogger_id = self.seed_work()
        with TestClient(app) as client:
            updated = client.patch(
                f"/api/monitor/bloggers/{blogger_id}",
                params={"accountId": self.account_id},
                json={"note": "低优先级", "priority": False, "intervalMinutes": 1440, "enabled": False},
            ).json()
            removed = client.delete(f"/api/monitor/bloggers/{blogger_id}", params={"accountId": self.account_id})
            works = client.get("/api/monitor/works", params={"accountId": self.account_id, "date": "all"}).json()
        self.assertEqual(updated["blogger"]["note"], "低优先级")
        self.assertEqual(updated["blogger"]["intervalMinutes"], 1440)
        self.assertFalse(updated["blogger"]["enabled"])
        self.assertTrue(removed.json()["removed"])
        self.assertEqual(works["total"], 0)
        self.assertEqual(len(self.store.list_bloggers()), 1, "共享博主记录不因取消关注而删除")

    def test_collect_endpoint_does_not_duplicate_a_running_job(self):
        self.seed_work()
        # 把任务钉在运行中再发第二次请求：只靠 sleep(0) 让出事件循环在负载高时
        # 仍可能先跑完，测出来就是竞态而不是契约。
        gate = threading.Event()
        fake = FakeDataClient(pages=[[make_aweme("111")]])

        original_query = fake.query

        async def gated_query(capability, params=None, cursor=None):
            while not gate.is_set():
                await asyncio.sleep(0.005)
            return await original_query(capability, params=params, cursor=cursor)

        fake.query = gated_query
        with patch.object(main_module, "_data_client", lambda: fake):
            with TestClient(app) as client:
                first = client.post("/api/monitor/collect", params={"accountId": self.account_id}).json()
                second = client.post("/api/monitor/collect", params={"accountId": self.account_id}).json()
                # 服务启动时的调度可能已经为这位博主起了任务，所以第一次可能报「已在运行」；
                # 关键是两次点击合计只对应一个任务，第二次一定不再新起一个。
                self.assertEqual(first["started"] + first["running"], 1)
                self.assertEqual(second["started"], 0)
                self.assertEqual(second["running"], 1)
                gate.set()
                time.sleep(0.3)


class MonitorLoginGuardTest(unittest.TestCase):
    """未登录时监控的付费入口必须立刻拒绝，而不是起一个必定失败的后台任务。"""

    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        root = Path(self._temp_dir.name)
        self.workspace = WorkspaceStore(root / "workspace", root / "downloads")
        self.account = self.workspace.create_account("监控账号", "douyin")
        self.store = MonitorStore(root / "workspace")
        # 空会话：没有 accessToken，_require_workbench 应当拒绝。
        self.subscriptions = SubscriptionStore(root / "workspace")
        self.settings = AppSettings(workbench_platform_mode="live")
        for target, value in (("app.main.workspace_store", self.workspace), ("app.main.monitor_store", self.store),
                              ("app.main.subscription_store", self.subscriptions),
                              ("app.main.load_settings", lambda: self.settings)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        self._temp_dir.cleanup()

    def _post(self, path, **kwargs):
        with TestClient(app) as client:
            return client.post(path, **kwargs)

    def test_collect_requires_login(self):
        response = self._post("/api/monitor/collect", params={"accountId": self.account["id"]})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["detail"]["code"], "unauthorized")

    def test_generate_recommendations_requires_login_when_available(self):
        with patch("app.topic_recommendation_availability.TOPIC_RECOMMENDATIONS_PAUSED", False), patch.object(
            main_module.topic_recommendation_runtime, "start", new=AsyncMock()
        ) as start:
            response = self._post("/api/monitor/recommendations/generate", params={"accountId": self.account["id"]})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["detail"]["code"], "unauthorized")
        start.assert_not_awaited()

    def test_paused_recommendations_reject_before_authentication_or_starting_work(self):
        with patch("app.topic_recommendation_availability.TOPIC_RECOMMENDATIONS_PAUSED", True), patch.object(
            main_module, "_require_workbench"
        ) as require_workbench, patch.object(main_module.topic_recommendation_runtime, "start", new=AsyncMock()) as start:
            response = self._post("/api/monitor/recommendations/generate", params={"accountId": self.account["id"]})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"]["code"], "topic_recommendations_paused")
        require_workbench.assert_not_called()
        start.assert_not_awaited()


class MonitorScheduleGuardTest(unittest.IsolatedAsyncioTestCase):
    """未登录时定时调度整体跳过：不启动采集、不写失败记录。"""

    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        self.store = MonitorStore(Path(self._temp_dir.name) / "workspace")
        self.blogger = self.store.upsert_blogger(normalize_douyin_user(make_user()))
        self.blogger_id = self.blogger["id"]
        self.store.follow("acc-1", self.blogger_id)
        patcher = patch.object(main_module, "monitor_store", self.store)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self._temp_dir.cleanup()

    async def test_schedule_skips_when_not_logged_in(self):
        started = []
        with patch.object(main_module, "_workbench_ready", lambda: False), patch.object(
                main_module, "_start_monitor_collection", lambda *args, **kwargs: started.append(args) or "started"):
            await main_module._check_monitor_schedule()
        self.assertEqual(started, [], "未登录时不启动采集")
        self.assertEqual(self.store.get_blogger(self.blogger_id)["collection"]["status"], "idle")

    async def test_schedule_starts_when_logged_in(self):
        started = []
        with patch.object(main_module, "_workbench_ready", lambda: True), patch.object(
                main_module, "_start_monitor_collection", lambda *args, **kwargs: started.append(args) or "started"), patch.object(
                main_module, "_check_monitor_ai_schedule", AsyncMock()):
            await main_module._check_monitor_schedule()
        self.assertEqual(len(started), 1)

    async def test_scheduled_round_returns_skipped_without_login(self):
        with patch.object(main_module, "_workbench_ready", lambda: False):
            result = await main_module._run_monitor_collection(self.blogger_id, trigger="schedule")
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "waiting_login")
        self.assertEqual(self.store.get_blogger(self.blogger_id)["collection"]["status"], "idle")


class MonitorRunErrorCodeTest(unittest.IsolatedAsyncioTestCase):
    """凭证类失败落盘为 needs_relogin，前端据此给出可点击的重新登录。"""

    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        self.store = MonitorStore(Path(self._temp_dir.name) / "workspace")
        self.blogger = self.store.upsert_blogger(normalize_douyin_user(make_user()))
        self.blogger_id = self.blogger["id"]
        self.store.follow("acc-1", self.blogger_id)
        patcher = patch.object(main_module, "monitor_store", self.store)
        patcher.start()
        self.addCleanup(patcher.stop)
        main_module._monitor_semaphores.clear()

    def tearDown(self):
        self._temp_dir.cleanup()

    async def test_expired_session_is_marked_for_relogin(self):
        fake = FakeDataClient(posts_error=PlatformDataError("unauthorized", "请先登录后再使用该功能。"))
        with patch.object(main_module, "_data_client", lambda: fake):
            await main_module._run_monitor_collection(self.blogger_id, trigger="manual")
        collection = self.store.get_blogger(self.blogger_id)["collection"]
        self.assertEqual(collection["status"], "auth_required")
        self.assertEqual(collection["lastErrorCode"], "needs_relogin")

    async def test_permission_denied_keeps_its_own_code(self):
        fake = FakeDataClient(posts_error=PlatformDataError("permission_denied", "当前账号没有该能力权限。"))
        with patch.object(main_module, "_data_client", lambda: fake):
            await main_module._run_monitor_collection(self.blogger_id, trigger="manual")
        collection = self.store.get_blogger(self.blogger_id)["collection"]
        self.assertEqual(collection["status"], "auth_required")
        self.assertEqual(collection["lastErrorCode"], "permission_denied")


if __name__ == "__main__":
    unittest.main()
