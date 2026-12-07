"""雷达模块：采集窗口、去重、筛选、调度与用量口径的契约。"""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from app.radar import (
    RADAR_WINDOW_DAY,
    RADAR_WINDOW_WEEK,
    RadarStore,
    ai_due_at,
    hot_items,
    low_fans_items,
    normalize_low_fans_work,
    normalize_search_work,
    plan_collection,
    search_items,
    search_pagination,
    suggest_words,
    usage_view,
    within_window,
)


def iso(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat()


def today_stamp():
    """当天零点：既不会跨到昨天，也不会在凌晨成为未来发布时间。"""
    local = datetime.now(timezone.utc).astimezone()
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat()


class StoreTestCase(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.store = RadarStore(Path(self._temp.name) / "workspace")
        self.account = "acc-1"
        self.other = "acc-2"

    def tearDown(self):
        self._temp.cleanup()

    def add(self, text="AI 编程", **kwargs):
        return self.store.add_keyword(self.account, text, **kwargs)

    def work(self, work_id, *, published=None, low_fans=False, likes=10, comments=2, shares=1, followers=300):
        return {
            "id": work_id,
            "title": f"作品 {work_id}",
            "kind": "video",
            "publishedAt": published if published is not None else today_stamp(),
            "authorName": "作者甲",
            "authorFollowers": followers,
            "coverUrl": "https://example.test/cover.jpg",
            "shareUrl": f"https://www.douyin.com/video/{work_id}",
            "metrics": {"likes": likes, "comments": comments, "shares": shares},
            "lowFans": low_fans,
        }


# ----------------------------------------------------------------------
# 接口返回解析
# ----------------------------------------------------------------------


class ResponseParsingTest(unittest.TestCase):
    def test_search_items_unwraps_card_payload(self):
        data = {
            "business_data": [
                {"data": {"aweme_info": {"aweme_id": "1", "desc": "甲"}}},
                {"data": {"aweme_list": [{"aweme_id": "2", "desc": "乙"}]}},
                {"card_id": "x"},
            ]
        }
        self.assertEqual([item["aweme_id"] for item in search_items(data)], ["1", "2"])
        self.assertEqual(search_items({}), [])

    def test_search_pagination_reads_business_config(self):
        data = {
            "business_config": {
                "has_more": 1,
                "backtrace": "bt",
                "next_page": {"cursor": 8, "search_id": "sid"},
            }
        }
        self.assertEqual(
            search_pagination(data),
            {"hasMore": True, "cursor": 8, "searchId": "sid", "backtrace": "bt"},
        )
        self.assertEqual(search_pagination({})["hasMore"], False)

    def test_low_fans_items_reads_nested_envelope(self):
        # data_serviceClient 已经剥掉最外层信封，实测结构是 data 直接就是列表。
        self.assertEqual([item["itemId"] for item in low_fans_items({"data": [{"itemId": "9"}]})], ["9"])
        # 多包一层时也要能读出来，避免接口再改层级时静默变空。
        self.assertEqual([item["itemId"] for item in low_fans_items({"data": {"data": [{"itemId": "9"}]}})], ["9"])
        self.assertEqual(low_fans_items({}), [])
        self.assertEqual(low_fans_items({"data": "nope"}), [])

    def test_hot_items_reads_nested_search_list(self):
        data = {"data": {"search_list": [{"key_word": "自动剪辑", "search_score": 88, "trends": [{"label": "飙升"}]}]}}
        self.assertEqual(
            hot_items(data),
            [{"keyword": "自动剪辑", "score": 88, "trends": ["飙升"]}],
        )

    def test_suggest_words_reads_sug_list(self):
        data = {"sug_list": [{"content": "自动剪辑"}, {"content": "自动剪辑教程"}, {"content": "自动剪辑"}], "extra": {}}
        self.assertEqual(suggest_words(data), ["自动剪辑", "自动剪辑教程"])


class NormalizeTest(unittest.TestCase):
    def test_search_work_keeps_real_metrics_and_millisecond_time(self):
        raw = {
            "aweme_id": "7687",
            "desc": "标题",
            "create_time": 1789472766,
            "author": {"nickname": "作者", "sec_uid": "MS4w", "follower_count": 520},
            "video": {"cover": {"url_list": ["https://c"]}, "duration": 61000},
            "statistics": {"digg_count": 150, "comment_count": 9, "share_count": 4},
            "share_url": "https://www.douyin.com/video/7687",
        }
        work = normalize_search_work(raw)
        self.assertEqual(work["id"], "7687")
        self.assertEqual(work["authorFollowers"], 520)
        self.assertEqual(work["durationSeconds"], 61)
        self.assertEqual(work["metrics"], {"likes": 150, "comments": 9, "shares": 4})
        self.assertEqual(work["lowFans"], False)
        self.assertTrue(work["publishedAt"].startswith("2026-"))

    def test_search_work_without_id_is_dropped(self):
        self.assertIsNone(normalize_search_work({"desc": "没有 ID"}))

    def test_low_fans_work_keeps_missing_metrics_as_none(self):
        """V3 只返回粉丝数和点赞数，评论/分享必须保持缺失而不是补零。"""
        work = normalize_low_fans_work(
            {
                "itemId": "7685",
                "title": "低粉作品",
                "createTime": "2026-09-18 17:34:49",
                "likes": "150",
                "fans": 123,
                "thumbnail": "https://t",
                "duration": 47,
                "isLowFansButHot": 1,
            }
        )
        self.assertEqual(work["metrics"], {"likes": 150, "comments": None, "shares": None})
        self.assertEqual(work["authorFollowers"], 123)
        self.assertTrue(work["lowFans"])
        # createTime 是北京时间字符串，按 UTC+8 解释后转成 UTC：17:34:49+08:00 = 09:34:49Z。
        self.assertEqual(work["publishedAt"], "2026-09-18T09:34:49+00:00")
        # duration 是秒，不是毫秒。
        self.assertEqual(work["durationSeconds"], 47)

    def test_low_fans_work_also_accepts_a_unix_timestamp(self):
        work = normalize_low_fans_work({"itemId": "1", "createTime": "1789472766000"})
        self.assertTrue(work["publishedAt"].startswith("2026-"))

    def test_search_work_accepts_a_local_time_string(self):
        work = normalize_search_work({"aweme_id": "1", "create_time": "2026-09-18 17:34:49"})
        self.assertEqual(work["publishedAt"], "2026-09-18T09:34:49+00:00")

    def test_low_fans_flag_follows_platform_label(self):
        work = normalize_low_fans_work({"itemId": "1", "isLowFansButHot": 0})
        self.assertFalse(work["lowFans"])


class WindowTest(unittest.TestCase):
    def test_recent_work_is_inside_the_daily_window(self):
        self.assertTrue(within_window(iso(hours=3), RADAR_WINDOW_DAY))

    def test_yesterday_but_within_24_hours_is_still_inside(self):
        """「最近一天」是滚动 24 小时，昨天发布不代表越界。"""
        self.assertTrue(within_window(iso(hours=20), RADAR_WINDOW_DAY))

    def test_older_work_is_outside_the_daily_window_but_inside_the_week(self):
        stamp = iso(days=3)
        self.assertFalse(within_window(stamp, RADAR_WINDOW_DAY))
        self.assertTrue(within_window(stamp, RADAR_WINDOW_WEEK))

    def test_missing_or_broken_time_is_never_inside(self):
        self.assertFalse(within_window("", RADAR_WINDOW_DAY))
        self.assertFalse(within_window("not-a-time", RADAR_WINDOW_WEEK))


# ----------------------------------------------------------------------
# 采集计划
# ----------------------------------------------------------------------


class PlanTest(unittest.TestCase):
    def test_first_run_imports_a_week_and_marks_history(self):
        plan = plan_collection({"collection": {}})
        self.assertEqual(plan["window"], RADAR_WINDOW_WEEK)
        self.assertEqual(plan["pages"], 3)
        self.assertTrue(plan["baseline"])
        self.assertEqual(plan["mode"], "initial")

    def test_daily_run_uses_three_pages_of_the_last_day(self):
        keyword = {"collection": {"lastSuccessAt": iso(hours=3)}, "historyImportedAt": iso(days=2)}
        plan = plan_collection(keyword)
        self.assertEqual(plan["window"], RADAR_WINDOW_DAY)
        self.assertEqual(plan["pages"], 3)
        self.assertFalse(plan["baseline"])
        self.assertEqual(plan["mode"], "daily")

    def test_recovery_after_downtime_checks_a_week_with_three_pages(self):
        keyword = {"collection": {"lastSuccessAt": iso(hours=30)}, "historyImportedAt": iso(days=9)}
        plan = plan_collection(keyword)
        self.assertEqual(plan["window"], RADAR_WINDOW_WEEK)
        self.assertEqual(plan["pages"], 3)
        self.assertEqual(plan["mode"], "recovery")
        self.assertIn("最近七天", plan["gapNote"])

    def test_downtime_beyond_a_week_says_the_gap_cannot_be_filled(self):
        keyword = {"collection": {"lastSuccessAt": iso(days=9)}, "historyImportedAt": iso(days=30)}
        plan = plan_collection(keyword)
        self.assertIn("超过七天", plan["gapNote"])


# ----------------------------------------------------------------------
# 去重与快照
# ----------------------------------------------------------------------


class UpsertTest(StoreTestCase):
    def test_same_work_from_two_keywords_is_stored_once(self):
        first = self.add("自动剪辑")
        second = self.add("视频剪辑")
        work = self.work("100")
        self.store.upsert_works(first["id"], [work], source="search", collected_at=iso())
        outcome = self.store.upsert_works(second["id"], [work], source="search", collected_at=iso())
        self.assertEqual(outcome["added"], 0)
        detail = self.store.work_detail("100", self.account)
        self.assertEqual(set(detail["keywords"]), {"视频剪辑", "自动剪辑"})

    def test_out_of_window_work_is_not_added(self):
        keyword = self.add()
        outcome = self.store.upsert_works(
            keyword["id"],
            [self.work("200", published=iso(days=4))],
            source="search",
            collected_at=iso(),
            skip_out_of_window=RADAR_WINDOW_DAY,
        )
        self.assertEqual(outcome["added"], 0)
        self.assertEqual(outcome["skipped"], 1)

    def test_metrics_only_snapshot_when_values_change(self):
        keyword = self.add()
        collected = iso()
        self.store.upsert_works(keyword["id"], [self.work("300", likes=10)], source="search", collected_at=collected)
        self.store.upsert_works(keyword["id"], [self.work("300", likes=10)], source="search", collected_at=collected)
        detail = self.store.work_detail("300", self.account)
        self.assertEqual(detail["snapshotCount"], 1)
        self.store.upsert_works(keyword["id"], [self.work("300", likes=12)], source="search", collected_at=collected)
        self.assertEqual(self.store.work_detail("300", self.account)["snapshotCount"], 2)

    def test_low_fans_source_is_recorded_per_keyword(self):
        keyword = self.add()
        outcome = self.store.upsert_works(
            keyword["id"],
            [self.work("400", low_fans=True)],
            source="lowfans",
            collected_at=iso(),
        )
        self.assertEqual(outcome["lowFansAdded"], 1)
        self.assertTrue(self.store.work_detail("400", self.account)["lowFans"])


# ----------------------------------------------------------------------
# 列表筛选
# ----------------------------------------------------------------------


class ListWorksTest(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.keyword = self.add("Codex")
        collected = iso()
        self.store.upsert_works(
            self.keyword["id"],
            [self.work("a1"), self.work("a2", published=iso(days=2))],
            source="search",
            collected_at=collected,
        )
        self.store.upsert_works(
            self.keyword["id"],
            [self.work("b1", low_fans=True, likes=99)],
            source="lowfans",
            collected_at=collected,
        )

    def test_all_tab_combines_sources_deduplicates_and_keeps_filters(self):
        # The same work can come from both channels; it must appear once.
        self.store.upsert_works(self.keyword["id"], [self.work("a1", low_fans=True)], source="lowfans", collected_at=iso())
        data = self.store.list_works(self.account, tab="all", day="all")
        self.assertEqual(data["tab"], "all")
        self.assertEqual(sorted(item["id"] for item in data["items"]), ["a1", "a2", "b1"])
        self.assertEqual(self.store.list_works(self.other, tab="all", day="all")["total"], 0)
        self.store.set_saved(self.account, "b1", True)
        saved = self.store.list_works(self.account, tab="all", day="all", work_filter="saved", keyword_id=self.keyword["id"])
        self.assertEqual([item["id"] for item in saved["items"]], ["b1"])
        self.assertEqual(self.store.list_works(self.account, tab="all", day="all", keyword_id="missing")["total"], 0)
        paged = self.store.list_works(self.account, tab="all", day="all", page_size=2, page=2)
        self.assertEqual((paged["total"], paged["pageCount"], len(paged["items"])), (3, 2, 1))

    def test_type_filter_uses_the_selected_keywords_own_source(self):
        keyword_b = self.add("另一个关键词")
        self.store.upsert_works(self.keyword["id"], [self.work("shared-source", low_fans=True)], source="lowfans", collected_at=iso())
        self.store.upsert_works(keyword_b["id"], [self.work("shared-source")], source="search", collected_at=iso())
        for keyword_id, tab in [(self.keyword["id"], "latest"), (keyword_b["id"], "lowfans")]:
            items = self.store.list_works(self.account, tab=tab, day="all", keyword_id=keyword_id)["items"]
            self.assertNotIn("shared-source", [item["id"] for item in items])
        for keyword_id, tab in [(self.keyword["id"], "lowfans"), (keyword_b["id"], "latest")]:
            items = self.store.list_works(self.account, tab=tab, day="all", keyword_id=keyword_id)["items"]
            self.assertIn("shared-source", [item["id"] for item in items])

    def test_latest_tab_only_returns_search_works(self):
        data = self.store.list_works(self.account, tab="latest", day="all")
        self.assertEqual(sorted(item["id"] for item in data["items"]), ["a1", "a2"])

    def test_low_fans_tab_only_returns_low_fans_works(self):
        data = self.store.list_works(self.account, tab="lowfans", day="all")
        self.assertEqual([item["id"] for item in data["items"]], ["b1"])
        self.assertTrue(data["items"][0]["lowFans"])

    def test_day_filter_uses_publish_time(self):
        data = self.store.list_works(self.account, tab="latest", day="today")
        self.assertEqual([item["id"] for item in data["items"]], ["a1"])

    def test_saved_and_unread_filters_are_per_account(self):
        self.store.set_saved(self.account, "a1", True)
        saved = self.store.list_works(self.account, tab="latest", day="all", work_filter="saved")
        self.assertEqual([item["id"] for item in saved["items"]], ["a1"])
        # 另一个账号没有订阅，看不到任何作品。
        other = self.store.list_works(self.other, tab="latest", day="all")
        self.assertEqual(other["total"], 0)

    def test_mark_read_removes_work_from_unread_filter(self):
        self.store.mark_read(self.account, ["a1"])
        unread = self.store.list_works(self.account, tab="latest", day="all", work_filter="unread")
        self.assertEqual([item["id"] for item in unread["items"]], ["a2"])

    def test_pagination_splits_items(self):
        data = self.store.list_works(self.account, tab="latest", day="all", page=2, page_size=1)
        self.assertEqual(data["page"], 2)
        self.assertEqual(data["pageCount"], 2)
        self.assertEqual(len(data["items"]), 1)

    def test_works_are_shared_but_lists_stay_per_account(self):
        other_keyword = self.store.add_keyword(self.other, "Codex")
        self.store.upsert_works(other_keyword["id"], [self.work("a1")], source="search", collected_at=iso())
        self.assertEqual(self.store.list_works(self.other, tab="latest", day="all")["total"], 1)
        self.store.delete_account(self.other)
        self.assertEqual(self.store.list_works(self.other, tab="latest", day="all")["total"], 0)
        # 账号一的作品没有因为另一个账号删除而消失。
        self.assertEqual(self.store.list_works(self.account, tab="latest", day="all")["total"], 2)


# ----------------------------------------------------------------------
# 调度
# ----------------------------------------------------------------------


class ScheduleTest(StoreTestCase):
    def test_new_keyword_is_due_after_its_daily_time(self):
        self.store.save_settings({"collectDailyTime": "00:00"})
        keyword = self.add()
        due = self.store.due_keywords()
        self.assertIn(keyword["id"], due)

    def test_keyword_before_its_daily_time_waits(self):
        self.store.save_settings({"collectDailyTime": "23:59"})
        keyword = self.add()
        self.assertNotIn(keyword["id"], self.store.due_keywords())

    def test_paused_keyword_is_not_due(self):
        self.store.save_settings({"collectDailyTime": "00:00"})
        keyword = self.add()
        self.store.update_keyword(keyword["id"], {"enabled": False})
        self.assertNotIn(keyword["id"], self.store.due_keywords())

    def test_success_schedules_the_next_daily_run(self):
        self.store.save_settings({"collectDailyTime": "00:00"})
        keyword = self.add()
        self.store.record_collection(keyword["id"], status="success")
        saved = self.store.get_keyword(keyword["id"])
        self.assertTrue(saved["collection"]["nextCheckAt"])
        self.assertNotIn(keyword["id"], self.store.due_keywords())

    def test_failed_run_waits_for_manual_retry(self):
        self.store.save_settings({"collectDailyTime": "00:00"})
        keyword = self.add()
        self.store.record_collection(keyword["id"], status="failed", error="网络错误")
        self.assertNotIn(keyword["id"], self.store.due_keywords())
        later = datetime.now(timezone.utc) + timedelta(minutes=10)
        self.assertNotIn(keyword["id"], self.store.due_keywords(now=later))

    def test_blocking_error_pauses_automatic_retry(self):
        self.store.save_settings({"collectDailyTime": "00:00"})
        keyword = self.add()
        self.store.record_collection(keyword["id"], status="auth_required", error="鉴权失败")
        later = datetime.now(timezone.utc) + timedelta(days=1)
        self.assertNotIn(keyword["id"], self.store.due_keywords(now=later))

    def test_collect_disabled_stops_scheduling(self):
        self.store.save_settings({"collectDailyTime": "00:00"})
        keyword = self.add()
        self.store.save_settings({"collectEnabled": False})
        self.assertNotIn(keyword["id"], self.store.due_keywords())

    def test_schedule_snapshot_reports_accounts_needing_ai(self):
        self.add()
        self.store.save_settings({"aiEnabled": True, "aiDailyTime": "00:00"})
        snapshot = self.store.schedule_snapshot()
        self.assertIn(self.account, snapshot["aiAccounts"])
        self.store.set_recommendation_job(self.account, "success")
        self.assertNotIn(self.account, self.store.schedule_snapshot()["aiAccounts"])

    def test_reset_running_clears_interrupted_states(self):
        keyword = self.add()
        self.store.mark_collect_started(keyword["id"])
        self.store.set_recommendation_job(self.account, "running")
        reset = self.store.reset_running()
        self.assertEqual(reset, [keyword["id"]])
        self.assertEqual(self.store.get_keyword(keyword["id"])["collection"]["status"], "idle")
        self.assertEqual(self.store.get_recommendation(self.account)["job"]["status"], "failed")

    def test_ai_due_at_compares_daily_time(self):
        self.assertTrue(ai_due_at({"aiEnabled": True, "aiDailyTime": "00:00"}))
        self.assertFalse(ai_due_at({"aiEnabled": True, "aiDailyTime": "23:59"}))
        self.assertFalse(ai_due_at({"aiEnabled": False, "aiDailyTime": "00:00"}))


# ----------------------------------------------------------------------
# 概览与用量
# ----------------------------------------------------------------------


class OverviewTest(StoreTestCase):
    def test_overview_counts_history_import_separately_from_new_findings(self):
        keyword = self.add()
        self.store.upsert_works(
            keyword["id"],
            [self.work("h1", published=iso(days=5))],
            source="search",
            collected_at=iso(),
            baseline=True,
        )
        self.store.upsert_works(keyword["id"], [self.work("n1")], source="search", collected_at=iso())
        overview = self.store.overview(self.account)
        self.assertEqual(overview["todayNewCount"], 1)
        self.assertEqual(overview["keywordCount"], 1)
        self.assertEqual(overview["enabledKeywordCount"], 1)
        # 历史导入的作品在列表里明确标记，不会冒充新发现。
        detail = self.store.work_detail("h1", self.account)
        self.assertTrue(detail["baseline"])
        self.assertTrue(detail["imported"])
        self.assertFalse(detail["isNew"])

    def test_overview_reports_groups_and_health(self):
        self.add("Codex", group="AI 编程")
        self.add("自动剪辑", group="视频制作")
        overview = self.store.overview(self.account)
        self.assertEqual([group["name"] for group in overview["groups"]], ["AI 编程", "视频制作"])
        self.assertEqual(overview["health"]["key"], "ok")

    def test_health_pauses_when_collection_is_disabled(self):
        self.add()
        self.store.save_settings({"collectEnabled": False})
        self.assertEqual(self.store.overview(self.account)["health"]["key"], "paused")

    def test_duplicate_keyword_returns_the_existing_subscription(self):
        first = self.add("Codex")
        second = self.add("Codex")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(self.store.overview(self.account)["keywordCount"], 1)

    def test_keyword_limit_is_enforced(self):
        with self.assertRaises(ValueError):
            self.store.add_keyword(self.account, "")

    def test_removing_keyword_keeps_works_used_by_other_accounts(self):
        mine = self.add("Codex")
        theirs = self.store.add_keyword(self.other, "Codex")
        self.store.upsert_works(mine["id"], [self.work("shared")], source="search", collected_at=iso())
        self.store.upsert_works(theirs["id"], [self.work("shared")], source="search", collected_at=iso())
        self.store.remove_keyword(mine["id"])
        self.assertEqual(self.store.list_works(self.account, day="all")["total"], 0)
        self.assertEqual(self.store.list_works(self.other, day="all")["total"], 1)

    def test_usage_tracks_request_kinds_with_separate_costs(self):
        self.store.record_requests("search", 2)
        self.store.record_requests("trend", 1)
        usage = self.store.usage()
        self.assertEqual(usage["requests"], 3)
        self.assertEqual(usage["todayBreakdown"], {"search": 2, "trend": 1})
        # 搜索 $0.01、榜单 $0.001：估算必须分开算，不能按同一单价乘总数。
        self.assertAlmostEqual(usage["estimatedCostUsd"], 0.021, places=3)

    def test_usage_view_of_empty_store_is_zero(self):
        usage = usage_view({})
        self.assertEqual(usage["requests"], 0)
        self.assertEqual(usage["estimatedCostUsd"], 0)

    def test_charge_accumulates_points_across_calls(self):
        # 回归：record_charge 在「元 → 积分」重命名后仍引用已删除的 _add_cny，
        # 导致采集数据已返回、关键词状态却永久停在 running。
        self.store.record_charge("1.40", 1)
        self.store.record_charge("1.40", 2)
        usage = self.store.usage()
        self.assertEqual(usage["chargedTotalPoints"], "2.80")
        self.assertEqual(usage["chargedTodayPoints"], "2.80")
        self.assertEqual(usage["lastChargedRequests"], 2)

    def test_trend_is_saved_and_exposed_per_account(self):
        keyword = self.add("Codex")
        self.store.save_trend(keyword["id"], [{"keyword": "Codex 更新", "score": 90, "trends": ["上升"]}])
        rows = self.store.trend_rows(self.account)
        self.assertEqual(rows[0]["keyword"], "Codex")
        self.assertEqual(rows[0]["items"][0]["keyword"], "Codex 更新")
        self.assertEqual(self.store.trend_rows(self.other), [])

    def test_failed_trend_keeps_previous_rows_and_records_the_error(self):
        keyword = self.add("Codex")
        self.store.save_trend(keyword["id"], [{"keyword": "Codex 更新", "score": 90}])
        self.store.save_trend(keyword["id"], [], error="限流")
        view = self.store.get_keyword(keyword["id"])
        self.assertEqual(len(view["trend"]["items"]), 1)
        self.assertEqual(view["trend"]["status"], "failed")
        self.assertEqual(view["trend"]["error"], "限流")


# ----------------------------------------------------------------------
# AI 建议
# ----------------------------------------------------------------------


class RecommendationTest(StoreTestCase):
    def test_recommendation_keeps_first_six_and_survives_dismiss(self):
        self.add()
        items = [{"schemaVersion": 2, "sourceWorkId": str(index), "sourceWork": {"id": str(index), "title": f"建议 {index}"}, "title": f"建议 {index}", "reason": "理由", "references": []} for index in range(8)]
        self.store.save_recommendation(self.account, items)
        view = self.store.get_recommendation(self.account)
        self.assertEqual(len(view["items"]), 6)
        key = view["items"][0]["key"]
        after = self.store.dismiss_recommendation(self.account, key)
        self.assertEqual(len(after["items"]), 6)
        self.assertTrue(after["items"][0]["dismissed"])
        self.assertIn(key, self.store.dismissed_recommendation_keys(self.account))

    def test_references_resolve_to_known_works_only(self):
        keyword = self.add()
        self.store.upsert_works(keyword["id"], [self.work("w1")], source="search", collected_at=iso())
        self.store.save_recommendation(
            self.account,
            [{"schemaVersion": 2, "sourceWorkId": "w1", "sourceWork": {"id": "w1", "title": "建议", "authorName": "作者甲"}, "title": "建议", "reason": "理由", "references": ["w1", "missing"]}],
        )
        view = self.store.get_recommendation(self.account)
        refs = view["items"][0]["references"]
        self.assertEqual([ref["id"] for ref in refs], ["w1"])
        self.assertEqual(refs[0]["authorName"], "作者甲")

    def test_candidate_works_skip_history_import_by_default(self):
        keyword = self.add()
        self.store.upsert_works(keyword["id"], [self.work("base")], source="search", collected_at=iso(), baseline=True)
        self.store.upsert_works(keyword["id"], [self.work("fresh")], source="search", collected_at=iso())
        rows = self.store.recommendation_works(self.account, since=iso(days=1))
        self.assertEqual([row["id"] for row in rows], ["fresh"])
        with_baseline = self.store.recommendation_works(self.account, since=iso(days=1), include_baseline=True)
        self.assertEqual(sorted(row["id"] for row in with_baseline), ["base", "fresh"])

    def test_job_state_is_tracked_per_account(self):
        self.store.set_recommendation_job(self.account, "running")
        self.assertEqual(self.store.get_recommendation(self.account)["job"]["status"], "running")
        self.assertEqual(self.store.get_recommendation(self.other)["job"]["status"], "idle")


class SettingsTest(StoreTestCase):
    def test_settings_round_trip_and_reject_invalid_clock(self):
        saved = self.store.save_settings({"collectEnabled": False, "aiDailyTime": "7:5"})
        self.assertFalse(saved["collectEnabled"])
        # 宽松解析：输入 7:5 补成 07:05；完全非法的值才退回默认时刻。
        self.assertEqual(saved["aiDailyTime"], "07:05")
        self.assertEqual(self.store.save_settings({"aiDailyTime": "25:00"})["aiDailyTime"], "10:30")
        again = self.store.save_settings({"aiDailyTime": "18:00"})
        self.assertEqual(again["aiDailyTime"], "18:00")
        self.assertFalse(again["collectEnabled"])

    def test_data_file_is_valid_json_after_writes(self):
        keyword = self.add()
        self.store.upsert_works(keyword["id"], [self.work("x1")], source="search", collected_at=iso())
        payload = json.loads((self.store._path).read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], 2)
        self.assertIn("keywords", payload)


class ReleaseLoginBlocksTest(StoreTestCase):
    """会话恢复后清掉登录类阻断：关键词、AI 任务与热度榜重试标记各归原位。"""

    def test_release_login_blocks_clears_keyword_job_and_trend(self):
        keyword = self.add()
        self.store.record_collection(keyword["id"], status="auth_required", error="请先登录后再使用该功能。",
                                     error_code="needs_relogin")
        broke = self.add("另一个关键词")
        self.store.record_collection(broke["id"], status="insufficient_balance", error="积分不足，请先订阅套餐。")
        self.store.set_recommendation_job(self.account, "failed", error="请先登录后再使用该功能。",
                                          error_code="needs_relogin")
        self.store.mark_trend_attempt(keyword["text"], now=datetime.now(timezone.utc))
        self.store.save_shared_trend(keyword["text"], [], error="请先登录后再使用该功能。")

        result = self.store.release_login_blocks()
        self.assertEqual(result, {"released": 1, "jobs": 1, "trends": 1})
        released = self.store.get_keyword(keyword["id"])["collection"]
        self.assertEqual(released["status"], "idle")
        self.assertEqual(released["lastError"], "")
        self.assertEqual(released["lastErrorCode"], "")
        self.assertEqual(released["nextCheckAt"], "")
        kept = self.store.get_keyword(broke["id"])["collection"]
        self.assertEqual(kept["status"], "insufficient_balance")
        self.assertEqual(kept["lastError"], "积分不足，请先订阅套餐。")
        job = self.store.get_recommendation(self.account)["job"]
        self.assertEqual(job["status"], "idle")
        self.assertEqual(job["error"], "")
        self.assertEqual(job["errorCode"], "")
        trend = self.store.shared_trend(keyword["text"])
        self.assertEqual(trend["status"], "idle")
        self.assertEqual(trend["error"], "")
        self.assertEqual(trend["lastAttemptAt"], "")

    def test_view_exposes_last_error_code(self):
        keyword = self.add()
        self.store.record_collection(keyword["id"], status="auth_required", error="登录已失效，请重新登录。",
                                     error_code="needs_relogin")
        listed = self.store.keyword_view(self.store._read(), self.store.get_keyword(keyword["id"]))
        self.assertEqual(listed["collection"]["lastErrorCode"], "needs_relogin")


class RadarScheduleGuardTest(unittest.IsolatedAsyncioTestCase):
    """未登录时雷达定时调度整体跳过，不读盘也不启动采集。"""

    async def test_schedule_skips_without_login(self):
        from app import main as main_module

        store = Mock()
        with patch.object(main_module, "radar_store", store), patch.object(main_module, "_workbench_ready", lambda: False):
            await main_module._check_radar_schedule()
        store.schedule_snapshot.assert_not_called()
        store.trend_retry_keywords.assert_not_called()

    async def test_schedule_runs_when_logged_in(self):
        from app import main as main_module

        store = Mock()
        store.schedule_snapshot.return_value = {"dueKeywords": [], "aiAccounts": []}
        store.trend_retry_keywords.return_value = []
        with patch.object(main_module, "radar_store", store), patch.object(main_module, "_workbench_ready", lambda: True):
            await main_module._check_radar_schedule()
        store.schedule_snapshot.assert_called_once()


if __name__ == "__main__":
    unittest.main()

class AllWorksApiTest(unittest.IsolatedAsyncioTestCase):
    async def test_all_tab_is_accepted_and_passes_combined_filters_to_store(self):
        from unittest.mock import AsyncMock
        from app import main
        expected = {"items": [], "total": 0}
        with patch.object(main, "_require_account", new_callable=AsyncMock) as require, patch.object(main, "run_io", new_callable=AsyncMock, return_value=expected) as run:
            result = await main.list_radar_works(accountId="acc-1", tab="all", day="7d", filter="saved", keywordId="k1", page=2, pageSize=24)
        require.assert_awaited_once_with("acc-1")
        run.assert_awaited_once_with(main.radar_store.list_works, "acc-1", tab="all", day="7d", work_filter="saved", keyword_id="k1", keyword_ids=[], min_likes=0, max_likes=None, page=2, page_size=24, offset=None)
        self.assertEqual(result, expected)

    async def test_multiple_keyword_query_forwards_ids_and_keeps_legacy_parameter(self):
        from unittest.mock import AsyncMock
        import httpx
        from app import main
        with patch.object(main, "_require_account", new_callable=AsyncMock), patch.object(main, "run_io", new_callable=AsyncMock, return_value={"items": [], "total": 0}) as run:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
                response = await client.get("/api/radar/works", params={"accountId": "acc-1", "keywordId": "legacy", "keywordIds": " k1, k2,,k1 "})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(run.await_args.kwargs["keyword_id"], "legacy")
                self.assertEqual(set(run.await_args.kwargs["keyword_ids"]), {"k1", "k2"})

    async def test_offset_query_is_validated_and_forwarded(self):
        from unittest.mock import AsyncMock
        import httpx
        from app import main
        with patch.object(main, "_require_account", new_callable=AsyncMock), patch.object(main, "run_io", new_callable=AsyncMock, return_value={"items": [], "total": 0}) as run:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
                response = await client.get("/api/radar/works", params={"accountId": "acc-1", "offset": 20, "pageSize": 12})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(run.await_args.kwargs["offset"], 20)
                self.assertEqual(run.await_args.kwargs["page_size"], 12)
                before = run.await_count
                for value in ("-1", "1.5", "abc"):
                    response = await client.get("/api/radar/works", params={"accountId": "acc-1", "offset": value})
                    self.assertIn(response.status_code, (400, 422))
                self.assertEqual(run.await_count, before)

    async def test_min_likes_query_validation_and_forwarding(self):
        from unittest.mock import AsyncMock
        import httpx
        from app import main
        with patch.object(main, "_require_account", new_callable=AsyncMock), patch.object(main, "run_io", new_callable=AsyncMock, return_value={"items": [], "total": 0}) as run:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
                for value in (0, 50, 100, 300, 500, 1000, 75):
                    response = await client.get("/api/radar/works", params={"accountId": "acc-1", "minLikes": value})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(run.await_args.kwargs["min_likes"], value)
                before = run.await_count
                for value in ("-1", "1.5", "abc"):
                    response = await client.get("/api/radar/works", params={"accountId": "acc-1", "minLikes": value})
                    self.assertIn(response.status_code, (400, 422))
                self.assertEqual(run.await_count, before)

    async def test_max_likes_query_validation_and_forwarding(self):
        from unittest.mock import AsyncMock
        import httpx
        from app import main
        with patch.object(main, "_require_account", new_callable=AsyncMock), patch.object(main, "run_io", new_callable=AsyncMock, return_value={"items": [], "total": 0}) as run:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
                for minimum, maximum in ((0, 0), (0, 49), (50, 99), (100, 299), (300, 499), (500, 999), (1000, 1000)):
                    response = await client.get("/api/radar/works", params={"accountId": "acc-1", "minLikes": minimum, "maxLikes": maximum})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(run.await_args.kwargs["min_likes"], minimum)
                    self.assertEqual(run.await_args.kwargs["max_likes"], maximum)
                before = run.await_count
                for minimum, maximum in ((0, "-1"), (0, "1.5"), (0, "abc"), (100, "99")):
                    response = await client.get("/api/radar/works", params={"accountId": "acc-1", "minLikes": minimum, "maxLikes": maximum})
                    self.assertIn(response.status_code, (400, 422))
                self.assertEqual(run.await_count, before)


class MultiKeywordFilterTest(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.first = self.add("第一关键词")
        self.second = self.add("第二关键词")
        self.unselected = self.add("未选关键词")
        self.foreign = self.store.add_keyword(self.other, "其他账号")
        for i, keyword in enumerate((self.first, self.second, self.unselected, self.foreign)):
            self.store.upsert_works(keyword["id"], [self.work(str(i), likes=100, published=iso(minutes=i))], source="search", collected_at=iso())
        shared = self.work("shared", low_fans=True, likes=150, published=today_stamp())
        self.store.upsert_works(self.first["id"], [shared], source="search", collected_at=iso())
        self.store.upsert_works(self.second["id"], [shared], source="lowfans", collected_at=iso())

    def test_union_deduplicates_before_pagination_and_preserves_legacy_filter(self):
        selected = [self.first["id"], self.second["id"], self.first["id"]]
        data = self.store.list_works(self.account, tab="all", day="all", keyword_ids=selected)
        self.assertEqual(data["total"], 3)
        self.assertEqual({item["id"] for item in data["items"]}, {"0", "1", "shared"})
        paged = [self.store.list_works(self.account, tab="all", day="all", keyword_ids=selected, page=i, page_size=1) for i in (1, 2, 3)]
        self.assertEqual([page["items"][0]["id"] for page in paged], [item["id"] for item in data["items"]])
        self.assertTrue(all(page["total"] == 3 and page["pageCount"] == 3 for page in paged))
        legacy = self.store.list_works(self.account, tab="all", day="all", keyword_id=self.first["id"])
        self.assertEqual(legacy, self.store.list_works(self.account, tab="all", day="all", keyword_ids=[self.first["id"]]))
        both = self.store.list_works(self.account, tab="all", day="all", keyword_id=self.first["id"], keyword_ids=[self.second["id"]])
        self.assertEqual(both, data)

    def test_offset_loading_accepts_changing_batch_sizes_after_filtering(self):
        options = dict(tab="all", day="all", keyword_ids=[self.first["id"], self.second["id"]], min_likes=100, max_likes=299)
        expected = self.store.list_works(self.account, **options)["items"]
        first = self.store.list_works(self.account, **options, offset=0, page_size=2)
        second = self.store.list_works(self.account, **options, offset=first["nextOffset"], page_size=1)
        self.assertEqual(first["items"] + second["items"], expected)
        self.assertEqual((first["total"], first["nextOffset"], first["hasMore"]), (3, 2, True))
        self.assertEqual((second["total"], second["nextOffset"], second["hasMore"]), (3, 3, False))
        exhausted = self.store.list_works(self.account, **options, offset=99, page_size=4)
        self.assertEqual(exhausted["items"], [])
        self.assertFalse(exhausted["hasMore"])

    def test_selected_sources_combined_likes_status_and_account_isolation(self):
        # Low-fans belongs to the second keyword; selecting the first must not borrow it.
        first_only = self.store.list_works(self.account, tab="lowfans", day="all", keyword_ids=[self.first["id"], "missing"])
        self.assertEqual(first_only["total"], 0)
        self.store.set_saved(self.account, "shared", True)
        combined = self.store.list_works(self.account, tab="lowfans", day="today", keyword_ids=[self.first["id"], self.second["id"]], min_likes=100, max_likes=299, work_filter="saved")
        self.assertEqual([item["id"] for item in combined["items"]], ["shared"])
        for selected in (["missing"], [self.foreign["id"]], ["missing", self.foreign["id"]]):
            self.assertEqual(self.store.list_works(self.account, tab="all", day="all", keyword_ids=selected)["total"], 0)
        mixed = self.store.list_works(self.account, tab="all", day="all", keyword_ids=[self.first["id"], self.foreign["id"]])
        self.assertEqual({item["id"] for item in mixed["items"]}, {"0", "shared"})
        self.assertEqual(self.store.list_works(self.account, tab="all", day="all", keyword_ids=[])["total"], 4)

    def test_saved_archived_sources_still_follow_selected_keywords_and_type(self):
        from app.radar_repair import isolate_sources
        from app.radar import source_channels
        self.store.set_saved(self.account, "shared", True)
        source = self.store._read()["works"]["shared"]["sources"][self.second["id"]]
        isolate_sources(self.store, [{"workId": "shared", "keywordId": self.second["id"], "lastSeenAt": source_channels(source)["lowfans"]["lastSeenAt"]}], "multi-filter-test")
        first_selected = [self.first["id"], self.unselected["id"]]
        self.assertEqual(self.store.list_works(self.account, tab="lowfans", day="all", work_filter="saved", keyword_ids=first_selected)["total"], 0)
        self.assertEqual(self.store.list_works(self.account, tab="latest", day="all", work_filter="saved", keyword_ids=first_selected)["total"], 1)
        archived_selected = [self.second["id"], self.unselected["id"]]
        self.assertEqual(self.store.list_works(self.account, tab="lowfans", day="all", work_filter="saved", keyword_ids=archived_selected)["total"], 1)
        self.assertEqual(self.store.list_works(self.account, tab="latest", day="all", work_filter="saved", keyword_ids=archived_selected)["total"], 0)
        self.assertEqual(self.store.list_works(self.account, tab="lowfans", day="all", work_filter="saved")["total"], 1)


class LikesFilterTest(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.keyword = self.add()
        self.values = [None, 0, 49, 50, 99, 100, 299, 300, 499, 500, 999, 1000]
        self.rows = [self.work(str(i), likes=value, published=iso(minutes=i)) for i, value in enumerate(self.values)]
        self.store.upsert_works(self.keyword["id"], self.rows, source="search", collected_at=iso())

    def test_boundaries_missing_values_totals_pagination_and_default_compatibility(self):
        legacy = self.store.list_works(self.account, tab="all", day="all", page_size=50)
        self.assertEqual(legacy, self.store.list_works(self.account, tab="all", day="all", min_likes=0, page_size=50))
        self.assertEqual(legacy["total"], len(self.values))
        for minimum in (0, 50, 100, 300, 500, 1000):
            with self.subTest(minimum=minimum):
                expected = [str(i) for i, value in enumerate(self.values) if minimum == 0 or value is not None and value >= minimum]
                ids = []
                for page in range(1, max(1, (len(expected) + 2) // 3) + 1):
                    result = self.store.list_works(self.account, tab="all", day="all", min_likes=minimum, page=page, page_size=3)
                    self.assertEqual(result["total"], len(expected))
                    self.assertEqual(result["pageCount"], max(1, (len(expected) + 2) // 3))
                    ids.extend(item["id"] for item in result["items"])
                self.assertEqual(ids, expected, "minimum likes must preserve publication ordering")

    def test_inclusive_ranges_partition_known_likes_before_pagination(self):
        seen = []
        for minimum, maximum in ((0, 49), (50, 99), (100, 299), (300, 499), (500, 999), (1000, None), (0, 0)):
            with self.subTest(minimum=minimum, maximum=maximum):
                expected = [str(i) for i, value in enumerate(self.values) if value is not None and value >= minimum and (maximum is None or value <= maximum)]
                ids = []
                for page in range(1, max(1, (len(expected) + 1) // 2) + 1):
                    result = self.store.list_works(self.account, tab="all", day="all", min_likes=minimum, max_likes=maximum, page=page, page_size=2)
                    self.assertEqual(result["total"], len(expected))
                    self.assertEqual(result["pageCount"], max(1, (len(expected) + 1) // 2))
                    ids.extend(item["id"] for item in result["items"])
                self.assertEqual(ids, expected)
                if maximum != 0:
                    seen.extend(ids)
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(set(seen), {str(i) for i, value in enumerate(self.values) if value is not None})
        self.assertEqual(self.store.list_works(self.account, tab="all", day="all", min_likes=1001, max_likes=2000)["total"], 0)

    def test_bounded_range_paginates_after_filtering_interleaved_records(self):
        keyword = self.add("区间分页")
        values = [50, None, 1000, 60, 49, 70, 100, 80, 99]
        rows = [self.work(f"range-page-{i}", likes=value, published=iso(minutes=i)) for i, value in enumerate(values)]
        self.store.upsert_works(keyword["id"], rows, source="search", collected_at=iso())
        ids = []
        for page, expected_size in ((1, 2), (2, 2), (3, 1)):
            result = self.store.list_works(self.account, tab="all", day="all", keyword_id=keyword["id"], min_likes=50, max_likes=99, page=page, page_size=2)
            self.assertEqual((result["total"], result["pageCount"], result["page"]), (5, 3, page))
            self.assertEqual(len(result["items"]), expected_size)
            ids.extend(row["id"] for row in result["items"])
        self.assertEqual(ids, [f"range-page-{i}" for i in (0, 3, 5, 7, 8)])

    def test_combined_filters_deduplication_and_account_isolation(self):
        shared = {**self.rows[-1], "lowFans": True, "publishedAt": today_stamp()}
        self.store.upsert_works(self.keyword["id"], [shared], source="lowfans", collected_at=iso())
        second = self.add("第二关键词")
        self.store.upsert_works(second["id"], [shared], source="search", collected_at=iso())
        other = self.store.add_keyword(self.other, "其他账号")
        self.store.upsert_works(other["id"], [self.work("other", likes=9000)], source="search", collected_at=iso())
        self.store.set_saved(self.account, shared["id"], True)
        result = self.store.list_works(self.account, tab="lowfans", day="today", work_filter="saved", keyword_id=self.keyword["id"], min_likes=1000)
        self.assertEqual([row["id"] for row in result["items"]], [shared["id"]])
        bounded = self.store.list_works(self.account, tab="lowfans", day="today", work_filter="saved", keyword_id=self.keyword["id"], min_likes=500, max_likes=1000)
        self.assertEqual([row["id"] for row in bounded["items"]], [shared["id"]])
        self.assertEqual(self.store.list_works(self.account, tab="lowfans", day="today", work_filter="saved", keyword_id=self.keyword["id"], min_likes=500, max_likes=999)["total"], 0)
        self.assertEqual(self.store.list_works(self.account, tab="all", day="all", min_likes=1000)["total"], 1)
        self.assertEqual(self.store.list_works(self.other, tab="all", day="all", min_likes=1000)["total"], 1)
        self.assertEqual(self.store.list_works(self.other, tab="all", day="all", keyword_id=self.keyword["id"], min_likes=1000)["total"], 0)
        self.assertEqual(self.store.list_works(self.account, tab="lowfans", day="all", keyword_id=second["id"], min_likes=1000)["total"], 0)
        self.store.mark_read(self.account, [shared["id"]])
        self.assertEqual(self.store.list_works(self.account, tab="all", day="all", work_filter="unread", min_likes=1000)["total"], 0)
        self.assertEqual(self.store.list_works(self.account, tab="all", day="yesterday", min_likes=1000)["total"], 0)


class UnifiedCollectionTimeTest(StoreTestCase):
    def test_global_time_replans_all_accounts_without_immediate_collection(self):
        now = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)
        first = self.add()
        second = self.store.add_keyword(self.other, "其他关键词", daily_time="23:00")
        self.store.save_settings({"collectDailyTime": "10:15"}, now=now)
        expected = (now + timedelta(days=1)).replace(hour=10, minute=15)
        for keyword in (first, second):
            saved = self.store.get_keyword(keyword["id"])
            self.assertEqual(saved["dailyTime"], "10:15")
            self.assertEqual(datetime.fromisoformat(saved["collection"]["nextCheckAt"]), expected)
        self.assertEqual(self.store.due_keywords(now=now), [])
        self.assertCountEqual(self.store.due_keywords(now=expected), [first["id"], second["id"]])
        third = self.add("新关键词", daily_time="03:00")
        self.assertEqual(third["dailyTime"], "10:15")
        self.store.update_keyword(third["id"], {"dailyTime": "04:00"})
        self.assertEqual(self.store.get_keyword(third["id"])["dailyTime"], "10:15")

    def test_same_time_save_does_not_postpone_due_collection(self):
        now = datetime.now().astimezone().replace(hour=8, minute=0, second=0, microsecond=0)
        keyword = self.add()
        self.store.save_settings({"collectDailyTime": "10:15"}, now=now)
        due_at = now.replace(hour=10, minute=15)
        before = self.store.get_keyword(keyword["id"])["collection"]["nextCheckAt"]
        self.assertEqual(datetime.fromisoformat(before), due_at)
        self.store.save_settings({"collectDailyTime": "10:15", "collectEnabled": True}, now=due_at)
        self.assertEqual(self.store.get_keyword(keyword["id"])["collection"]["nextCheckAt"], before)
        self.assertIn(keyword["id"], self.store.schedule_snapshot(now=due_at)["dueKeywords"])

    def test_running_completion_and_recovery_use_updated_clock(self):
        now = datetime.now().astimezone().replace(hour=23, minute=59, second=0, microsecond=0)
        keyword = self.add()
        self.store.mark_collect_started(keyword["id"])
        self.store.save_settings({"collectDailyTime": "00:00"}, now=now)
        self.assertEqual(self.store.get_keyword(keyword["id"])["collection"]["status"], "running")
        expected = (now + timedelta(minutes=1)).astimezone(timezone.utc).isoformat()
        self.store.record_collection(keyword["id"], status="success", now=now)
        self.assertEqual(self.store.get_keyword(keyword["id"])["collection"]["nextCheckAt"], expected)
        self.store.schedule_next_check(keyword["id"], now=now)
        self.assertEqual(self.store.get_keyword(keyword["id"])["collection"]["nextCheckAt"], expected)

    def test_legacy_migration_is_persisted_once_and_preserves_status(self):
        keyword = self.add()
        data = json.loads(self.store._path.read_text())
        del data["settings"]["collectDailyTime"]
        data["keywords"][keyword["id"]]["dailyTime"] = "22:00"
        data["keywords"][keyword["id"]]["collection"].update(status="auth_required", nextCheckAt="2000-01-01T00:00:00+00:00")
        self.store._write(data)
        self.assertEqual(self.store.get_settings()["collectDailyTime"], "09:00")
        first = self.store._path.read_bytes()
        saved = self.store.get_keyword(keyword["id"])
        self.assertEqual(saved["dailyTime"], "09:00")
        self.assertEqual(saved["collection"]["status"], "auth_required")
        self.assertEqual(self.store._path.read_bytes(), first)
        self.assertEqual(self.store.due_keywords(now=datetime.now(timezone.utc)+timedelta(days=2)), [])

    def test_invalid_clock_is_rejected_without_changing_settings(self):
        self.store.save_settings({"collectDailyTime": "22:47"})
        for invalid in ("", "24:00", "12:60", "9:00", None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.store.save_settings({"collectDailyTime": invalid})
        self.assertEqual(RadarStore(self.store._workspace_dir).get_settings()["collectDailyTime"], "22:47")
