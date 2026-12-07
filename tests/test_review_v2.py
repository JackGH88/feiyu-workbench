"""复盘 V2 的官方日报表、趋势与内容因子测试。

解析用例直接使用 2026-09-18 在「示例用户」后台真实导出的表格
（docs/verification/review-history-2026-09-18），保证解析口径和线上一致。
"""
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main as main_module
from app import review as review_module
from app.main import app
from app.review import (
    ReviewCollectionError,
    ReviewStore,
    factor_window_metrics,
    normalize_douyin_work,
    now_iso,
)
from app.review_reports import (
    REPORT_ACCOUNT_FANS,
    REPORT_ACCOUNT_WORKS,
    REPORT_WORK_FANS,
    REPORT_WORK_VIEWS,
    account_rows_from_payloads,
    item_id_from_url,
    merge_work_rows,
    normalize_report_date,
    parse_report_number,
    read_report,
    work_rows_from_payload,
)
from app.workspace import WorkspaceStore

FIXTURES = Path(__file__).resolve().parent.parent / "docs" / "verification" / "review-history-2026-09-18"
NOW = datetime(2026, 9, 18, 4, 0, tzinfo=timezone.utc)
TODAY = review_module._beijing_today(NOW)


def beijing_day(now=NOW):
    return review_module._beijing_today(now)


def shift(now, days):
    return (now + timedelta(days=days)).isoformat()


def make_raw(title, *, published="2026年09月17日 18:30", duration="00:26", views=100):
    return {
        "title": title,
        "publishedText": published,
        "durationText": duration,
        "statusText": "已发布",
        "metrics": {"播放": str(views), "点赞": "1", "吸粉量": "2"},
    }


def work_record(title, *, published_iso, views=100, fans=2, visibility="public"):
    record = normalize_douyin_work(make_raw(title, views=views), account_id="acc-1", collected_at=now_iso())
    record["publishedText"] = published_iso[:16]
    record["publishedAtIso"] = published_iso
    record["visibility"] = visibility
    record["metrics"]["fansGained"] = fans
    return record


def daily_days(start, *, days=7, views=10, fans=1):
    first = datetime.fromisoformat(start).date()
    return {
        (first + timedelta(days=offset)).isoformat(): {"views": views, "fansGained": fans}
        for offset in range(days)
    }


class ReportParsingTest(unittest.TestCase):
    """后台导出的表格字段和真实数字必须解析正确。"""

    def test_account_works_export(self):
        parsed = read_report(FIXTURES / "douyin-works-history.xlsx")
        self.assertEqual(parsed["kind"], REPORT_ACCOUNT_WORKS)
        rows = parsed["rows"]
        self.assertEqual(len(rows), 7)
        self.assertEqual(rows["2026-09-11"]["views"], 189)
        self.assertEqual(rows["2026-09-13"]["comments"], -1)
        self.assertEqual(rows["2026-09-11"]["avgWatchSeconds"], 7.84)
        self.assertEqual(rows["2026-09-11"]["completionRate5s"], 29.06)

    def test_single_day_query_keeps_the_requested_date(self):
        parsed = read_report(FIXTURES / "douyin-works-sep02.xlsx")
        row = parsed["rows"]["2026-09-02"]
        self.assertEqual(row["views"], 3)
        # 后台在这天给了 0.00% 的完播率：明确零值要保留，不能和缺失混在一起。
        self.assertEqual(row["completionRate5s"], 0.0)
        empty = read_report(FIXTURES / "douyin-works-aug01.xlsx")["rows"]["2026-08-01"]
        self.assertIsNone(empty["completionRate5s"])
        self.assertIsNone(empty["avgWatchSeconds"])
        self.assertEqual(empty["views"], 0)

    def test_account_fans_export_covers_thirty_days(self):
        parsed = read_report(FIXTURES / "douyin-fans-30days.xlsx")
        self.assertEqual(parsed["kind"], REPORT_ACCOUNT_FANS)
        rows = parsed["rows"]
        self.assertEqual(min(rows), "2026-08-19")
        self.assertEqual(max(rows), "2026-09-17")
        self.assertEqual(
            rows["2026-09-11"],
            {"totalFans": 251, "fansNet": 2, "fansGained": 2, "fansLost": 0, "returningFans": 2},
        )

    def test_work_trend_exports_split_platforms(self):
        plays = read_report(FIXTURES / "douyin-sep05-plays.xlsx")
        self.assertEqual(plays["kind"], REPORT_WORK_VIEWS)
        self.assertEqual(plays["rows"]["2026-09-06"], {"views": 416, "viewsDouyin": 412, "viewsDouyinJingxuan": 4})
        fans = read_report(FIXTURES / "douyin-sep05-fans.xlsx")
        self.assertEqual(fans["kind"], REPORT_WORK_FANS)
        self.assertEqual(fans["rows"]["2026-09-06"]["fansGained"], 4)

    def test_hourly_export_is_not_treated_as_daily_data(self):
        with self.assertRaises(ReviewCollectionError) as caught:
            read_report(FIXTURES / "douyin-sep05-hourly.xlsx")
        self.assertEqual(caught.exception.code, "report_unrecognized")

    def test_cell_parsing_keeps_missing_values_empty(self):
        self.assertIsNone(parse_report_number("-"))
        self.assertIsNone(parse_report_number(""))
        self.assertEqual(parse_report_number("1,234"), 1234)
        self.assertEqual(parse_report_number("29.06%"), 29.06)
        self.assertEqual(parse_report_number("7.84s"), 7.84)
        self.assertEqual(parse_report_number("-1"), -1)
        self.assertEqual(normalize_report_date("2026-09-11"), "2026-09-11")
        self.assertEqual(normalize_report_date(""), "")


class ReviewApiParsingTest(unittest.TestCase):
    """后台接口返回的数字要和人工导出的报表对得上。"""

    def test_account_api_payload_matches_the_exported_report(self):
        # 同一账号同一天的导出表格：9 月 11 日播放 189、5 秒完播率 29.06%（fixture 实测）。
        payloads = (
            {
                "metrics": [
                    {"english_metric_name": "play_cnt", "metric_value": 306, "trends": [{"date_time": "20260911", "value": 189}]},
                    {"english_metric_name": "completion_rate_5s", "trends": [{"date_time": "20260911", "value": 0.2906}]},
                    {"english_metric_name": "avg_view_second", "trends": [{"date_time": "20260911", "value": 7.84}]},
                    {"english_metric_name": "publish_cnt", "trends": [{"date_time": "20260911", "value": 0}]},
                ]
            },
            {
                "metrics": [
                    {"english_metric_name": "total_fans_cnt", "trends": [{"date_time": "20260911", "value": 251}]},
                    {"english_metric_name": "new_fans_cnt", "trends": [{"date_time": "20260911", "value": 2}]},
                    {"english_metric_name": "cancel_fans_cnt", "trends": [{"date_time": "20260911", "value": 0}]},
                ]
            },
        )
        rows = account_rows_from_payloads(*payloads)[REPORT_ACCOUNT_WORKS]
        self.assertEqual(
            rows["2026-09-11"],
            {
                "views": 189,
                "completionRate5s": 29.06,
                "avgWatchSeconds": 7.84,
                "submissions": 0,
                "totalFans": 251,
                "fansGained": 2,
                "fansLost": 0,
            },
        )

    def test_work_api_payload_sums_hourly_points_into_days(self):
        # 9 月 9 日 11:00–23:00 的小时值合计 747，和导出报表 9 月 9 日的播放量一致。
        payload = {
            "trend_map": {
                "view_count": {
                    "0": [
                        {"date_time": "2026-09-09 11:00:00", "value": "66.000000"},
                        {"date_time": "2026-09-09 12:00:00", "value": "354.000000"},
                        {"date_time": "2026-09-09 13:00:00", "value": "173.000000"},
                        {"date_time": "2026-09-09 14:00:00", "value": "23.000000"},
                        {"date_time": "2026-09-09 15:00:00", "value": "1.000000"},
                        {"date_time": "2026-09-09 16:00:00", "value": "10.000000"},
                        {"date_time": "2026-09-09 17:00:00", "value": "13.000000"},
                        {"date_time": "2026-09-09 18:00:00", "value": "17.000000"},
                        {"date_time": "2026-09-09 19:00:00", "value": "19.000000"},
                        {"date_time": "2026-09-09 20:00:00", "value": "18.000000"},
                        {"date_time": "2026-09-09 21:00:00", "value": "20.000000"},
                        {"date_time": "2026-09-09 22:00:00", "value": "16.000000"},
                        {"date_time": "2026-09-09 23:00:00", "value": "17.000000"},
                        {"date_time": "2026-09-10 00:00:00", "value": "98.000000"},
                    ]
                },
                "subscribe_count": {"0": [{"date_time": "2026-09-09 12:00:00", "value": "3.000000"}]},
            }
        }
        rows = work_rows_from_payload(payload)
        self.assertEqual(rows["2026-09-09"]["views"], 747)
        self.assertEqual(rows["2026-09-09"]["fansGained"], 3)
        self.assertEqual(rows["2026-09-10"]["views"], 98)

    def test_work_rows_merge_views_and_fans_of_the_same_day(self):
        merged = merge_work_rows({"2026-09-09": {"views": 747}}, {"2026-09-09": {"fansGained": 3}})
        self.assertEqual(merged["2026-09-09"], {"views": 747, "fansGained": 3})

    def test_repeated_metric_groups_are_not_counted_twice(self):
        # 接口按请求的组重复返回同一条曲线：只认第一组，否则当天播放量会翻倍。
        point = {"date_time": "2026-09-09 11:00:00", "value": "747.000000"}
        payload = {"trend_map": {"view_count": {"0": [point], "1": [point], "3": [point]}}}
        self.assertEqual(work_rows_from_payload(payload)["2026-09-09"]["views"], 747)

    def test_work_id_comes_from_the_detail_url(self):
        self.assertEqual(
            item_id_from_url("https://creator.douyin.com/creator-micro/work-management/work-detail/7683024812125506856?tab=1"),
            "7683024812125506856",
        )
        self.assertEqual(item_id_from_url("https://creator.douyin.com/creator-micro/content/manage"), "")

    def test_api_errors_are_reported_without_writing_bad_numbers(self):
        # 接口没给指标时不要凭空造数据：返回空结果，由采集层报「这次没取到」。
        self.assertEqual(account_rows_from_payloads({"metrics": []}), {})
        self.assertEqual(account_rows_from_payloads({}, None), {})
        self.assertEqual(work_rows_from_payload({"trend_map": {}}), {})
        self.assertEqual(work_rows_from_payload({}), {})



    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        self.store = ReviewStore(Path(self._temp_dir.name) / "workspace")
        self.addCleanup(self._temp_dir.cleanup)
        self.account_id = "acc-1"
        self.stamp = now_iso()

    def add_work(self, title, *, published_iso, views=100, fans=2, visibility="public"):
        record = work_record(title, published_iso=published_iso, views=views, fans=fans, visibility=visibility)
        self.store.upsert_works(self.account_id, [record], collected_at=self.stamp)
        return self.store.list_works(self.account_id)[0]["id"]

    def record_work_days(self, work_id, days):
        self.store.record_daily_reports(
            self.account_id,
            work_rows={work_id: {
                "work-views": {day: {"views": entry["views"]} for day, entry in days.items()},
                "work-fans": {day: {"fansGained": entry["fansGained"]} for day, entry in days.items()},
            }},
            collected_at=self.stamp,
        )

    def test_repeating_the_same_report_does_not_double_count(self):
        rows = {"account-works": {"2026-09-16": {"views": 189, "likes": 0}}}
        first = self.store.record_daily_reports(self.account_id, account_rows=rows, collected_at=self.stamp)
        self.assertEqual(first["accountDays"], 1)
        second = self.store.record_daily_reports(self.account_id, account_rows=rows, collected_at=self.stamp)
        self.assertEqual(second["accountDays"], 0)
        view = self.store.daily_view(self.account_id)
        self.assertEqual(view["accountDays"], ["2026-09-16"])
        self.assertEqual(view["accountFirstDay"], "2026-09-16")

    def test_platform_revision_replaces_the_day_without_keeping_the_old_value(self):
        self.store.record_daily_reports(self.account_id, account_rows={"account-works": {"2026-09-16": {"views": 189}}}, collected_at=self.stamp)
        revised = self.store.record_daily_reports(self.account_id, account_rows={"account-works": {"2026-09-16": {"views": 200}}}, collected_at=self.stamp)
        self.assertEqual(revised["accountDays"], 1)
        trend = self.store.trend(self.account_id, days=7, scope="account", now=NOW)
        point = next(item for item in trend["points"] if item["date"] == "2026-09-16")
        self.assertEqual(point["views"], 200)

    def test_daily_reports_of_two_accounts_stay_separate(self):
        self.store.record_daily_reports(self.account_id, account_rows={"account-works": {"2026-09-16": {"views": 189}}}, collected_at=self.stamp)
        self.store.record_daily_reports("acc-2", account_rows={"account-works": {"2026-09-16": {"views": 7}}}, collected_at=self.stamp)
        self.assertEqual(self.store.daily_view(self.account_id)["accountDays"], ["2026-09-16"])
        trend = self.store.trend("acc-2", days=7, scope="account", now=NOW)
        self.assertEqual([point["views"] for point in trend["points"] if point["date"] == "2026-09-16"], [7])

    def test_trend_breaks_the_curve_on_missing_days_and_flags_today(self):
        self.store.record_daily_reports(
            self.account_id,
            account_rows={
                "account-works": {"2026-09-16": {"views": 189, "likes": 0}, beijing_day(): {"views": 12}},
                "account-fans": {"2026-09-16": {"fansGained": 2, "fansNet": 1}},
            },
            collected_at=self.stamp,
        )
        trend = self.store.trend(self.account_id, days=7, scope="account", now=NOW)
        by_date = {point["date"]: point for point in trend["points"]}
        self.assertEqual(len(trend["points"]), 7)
        self.assertEqual(trend["points"][-1]["date"], beijing_day())
        self.assertEqual(by_date["2026-09-16"]["status"], "ok")
        self.assertEqual(by_date["2026-09-16"]["fans"], 2)
        self.assertEqual(by_date["2026-09-15"]["status"], "missing")
        self.assertIsNone(by_date["2026-09-15"]["views"])
        self.assertEqual(by_date[beijing_day()]["status"], "pending")
        self.assertEqual(trend["summary"]["views"], 189)
        self.assertEqual(trend["summary"]["fans"], 2)
        self.assertEqual(trend["summary"]["coveredDays"], 1)
        self.assertEqual(trend["summary"]["avgFansPerDay"], 2.0)

    def test_tracked_scope_sums_works_and_reports_coverage(self):
        first = self.add_work("第一条", published_iso="2026-09-10T10:00:00+00:00")
        second = self.add_work("第二条", published_iso="2026-09-11T10:00:00+00:00")
        self.record_work_days(first, {"2026-09-16": {"views": 30, "fansGained": 3}})
        self.record_work_days(second, {"2026-09-16": {"views": 5, "fansGained": 1}, "2026-09-17": {"views": 2, "fansGained": 0}})
        trend = self.store.trend(self.account_id, days=7, scope="tracked", now=NOW)
        by_date = {point["date"]: point for point in trend["points"]}
        self.assertEqual(by_date["2026-09-16"]["views"], 35)
        self.assertEqual(by_date["2026-09-16"]["fans"], 4)
        self.assertEqual(by_date["2026-09-16"]["trackedWorks"], 2)
        self.assertEqual(by_date["2026-09-17"]["trackedWorks"], 1)
        self.assertEqual(by_date["2026-09-17"]["status"], "ok")
        self.assertEqual(trend["coverage"]["trackedWorks"], 2)

    def test_factor_window_needs_all_seven_days(self):
        days = {day: {"metrics": {"views": 10, "fansGained": 1}} for day in daily_days("2026-08-01")}
        window = factor_window_metrics(days, "2026-08-01T09:20:00+00:00", today=TODAY)
        self.assertTrue(window["ok"])
        self.assertEqual(window["views"], 70)
        partial = {day: value for day, value in days.items() if day != "2026-08-04"}
        missing = factor_window_metrics(partial, "2026-08-01T09:20:00+00:00", today=TODAY)
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["reason"], "缺少窗口内的官方日数据")
        self.assertFalse(factor_window_metrics({}, "", today=TODAY)["ok"])

    def test_recent_work_still_inside_the_window_is_excluded(self):
        work_id = self.add_work("刚发布", published_iso="2026-09-16T10:00:00+00:00")
        self.record_work_days(work_id, daily_days("2026-09-16", days=2))
        overview = self.store.factor_overview(self.account_id, dimension="format", metric="median", days=30, now=NOW)
        self.assertEqual(overview["coverage"]["eligible"], 0)
        self.assertEqual(overview["coverage"]["excluded"][0]["reason"], "还没满 7 个自然日")

    def test_factor_groups_use_median_fans_and_conversion(self):
        first = self.add_work("A", published_iso="2026-08-01T10:00:00+00:00")
        second = self.add_work("B", published_iso="2026-08-02T10:00:00+00:00")
        third = self.add_work("C", published_iso="2026-08-03T10:00:00+00:00")
        self.record_work_days(first, daily_days("2026-08-01", views=100, fans=10))
        self.record_work_days(second, daily_days("2026-08-02", views=300, fans=6))
        self.record_work_days(third, daily_days("2026-08-03", views=50, fans=1))
        self.store.save_work_factors(first, {"hook": {"id": "h1", "name": "结果前置"}, "confirmed": True})
        self.store.save_work_factors(second, {"hook": {"id": "h1", "name": "结果前置"}, "confirmed": True})
        self.store.save_work_factors(third, {"hook": {"id": "h2", "name": "具体数字"}, "confirmed": True})
        median = self.store.factor_overview(self.account_id, dimension="hook", metric="median", days=90, now=NOW)
        groups = {group["name"]: group for group in median["groups"]}
        self.assertEqual(groups["结果前置"]["sampleCount"], 2)
        # A：7 天 ×100 播放 = 700；B：7 天 ×300 播放 = 2100；中位数 = 1400
        self.assertEqual(groups["结果前置"]["value"], 1400.0)
        self.assertTrue(groups["结果前置"]["smallSample"])
        conversion = self.store.factor_overview(self.account_id, dimension="hook", metric="conversion", days=90, now=NOW)
        converted = {group["name"]: group for group in conversion["groups"]}
        # 结果前置：2800 播放带来 112 吸粉 → 40 人/千次；具体数字：350 播放 7 吸粉 → 20
        self.assertEqual(converted["结果前置"]["value"], 40.0)
        self.assertEqual(converted["具体数字"]["value"], 20.0)

    def test_unconfirmed_works_stay_out_of_content_dimensions_but_counted_for_attributes(self):
        first = self.add_work("A", published_iso="2026-08-01T10:00:00+00:00")
        self.record_work_days(first, daily_days("2026-08-01"))
        hook = self.store.factor_overview(self.account_id, dimension="hook", metric="median", days=90, now=NOW)
        self.assertEqual(hook["coverage"]["eligible"], 0)
        self.assertIn({"reason": "待确认", "count": 1}, hook["coverage"]["excluded"])
        self.assertEqual(hook["coverage"]["pendingFactors"], 1)
        fmt = self.store.factor_overview(self.account_id, dimension="format", metric="median", days=90, now=NOW)
        self.assertEqual([group["name"] for group in fmt["groups"]], ["视频"])
        self.assertEqual(fmt["coverage"]["eligible"], 1)

    def test_origin_dimension_comes_from_the_linked_script(self):
        first = self.add_work("仿写", published_iso="2026-08-01T10:00:00+00:00")
        self.record_work_days(first, daily_days("2026-08-01"))
        overview = self.store.factor_overview(
            self.account_id,
            dimension="origin",
            metric="mean",
            days=90,
            origins={first: "reference"},
            now=NOW,
        )
        self.assertEqual([group["name"] for group in overview["groups"]], ["参考链接"])

    def test_confirmed_factor_snapshot_keeps_history_and_pending_list(self):
        work_id = self.add_work("待确认", published_iso="2026-08-01T10:00:00+00:00")
        self.assertEqual([item["workId"] for item in self.store.pending_factor_works(self.account_id)], [work_id])
        saved = self.store.save_work_factors(
            work_id,
            {"topic": {"id": "test", "name": "测试"}, "hook": {"name": "结果前置"}, "origin": "reference", "confirmed": True},
        )
        self.assertTrue(saved["confirmed"])
        self.assertEqual(saved["factors"]["hook"]["name"], "结果前置")
        self.assertEqual(saved["factors"]["origin"], "reference")
        self.assertEqual(self.store.pending_factor_works(self.account_id), [])
        corrected = self.store.save_work_factors(work_id, {"hook": {"name": "具体数字"}}, source="manual")
        self.assertEqual(corrected["factors"]["hook"]["name"], "具体数字")
        self.assertEqual(len(corrected["factors"]["history"]), 2)
        self.assertEqual(corrected["factors"]["topic"]["name"], "测试")

    def test_work_report_targets_skip_old_and_private_works(self):
        # 采集时间与查询时间一致，避免测试随机器日期变化而误判需要刷新。
        self.stamp = NOW.isoformat()
        recent = self.add_work("最近", published_iso=shift(NOW, -3))
        old = work_record("很老的作品", published_iso=shift(NOW, -120))
        old["fingerprint"] = "old-fp"
        private = work_record("私密作品", published_iso=shift(NOW, -2), visibility="private")
        private["metrics"] = {"views": None}
        private["fingerprint"] = "private-fp"
        self.store.upsert_works(self.account_id, [old, private], collected_at=self.stamp)
        targets = self.store.work_report_targets(self.account_id, now=NOW)
        self.assertEqual([target["workId"] for target in targets], [recent])
        self.record_work_days(recent, daily_days((NOW.astimezone().date() - timedelta(days=6)).isoformat(), days=7))
        self.assertEqual(self.store.work_report_targets(self.account_id, now=NOW), [])


class ReviewV2ApiTest(unittest.TestCase):
    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        self.root = Path(self._temp_dir.name)
        self.addCleanup(self._temp_dir.cleanup)
        self.workspace = WorkspaceStore(self.root / "workspace", self.root / "downloads")
        self.store = ReviewStore(self.root / "workspace")
        for target, value in (("app.main.workspace_store", self.workspace), ("app.main.review_store", self.store)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.account_id = self.workspace.create_account("复盘账号", "douyin")["id"]
        self.client = TestClient(app)
        # Keep this work outside 30 days but inside 90 days, regardless of the run date.
        self.today = beijing_day(datetime.now(timezone.utc))
        published = (datetime.fromisoformat(self.today).replace(tzinfo=timezone.utc)
                     - timedelta(days=45)).isoformat()
        record = work_record("一条作品", published_iso=published)
        self.store.upsert_works(self.account_id, [record], collected_at=now_iso())
        self.work_id = self.store.list_works(self.account_id)[0]["id"]
        self.store.record_daily_reports(
            self.account_id,
            account_rows={
                "account-works": {self.today: {"views": 12}},
                "account-fans": {self.today: {"fansGained": 1}},
            },
            work_rows={self.work_id: {
                "work-views": {day: {"views": 10} for day in daily_days(published[:10])},
                "work-fans": {day: {"fansGained": 1} for day in daily_days(published[:10])},
            }},
            collected_at=now_iso(),
        )

    def test_overview_includes_trend_factors_and_catalog(self):
        payload = self.client.get(f"/api/accounts/{self.account_id}/review").json()
        self.assertEqual(payload["trend"]["scope"], "account")
        self.assertEqual(len(payload["trend"]["points"]), 30)
        self.assertEqual(payload["factors"]["dimension"], "hook")
        self.assertTrue(payload["factorCatalog"]["hook"])
        self.assertEqual([item["workId"] for item in payload["pendingFactorWorks"]], [self.work_id])
        self.assertEqual(payload["daily"]["accountDays"], [self.today])

    def test_trend_and_factor_endpoints(self):
        trend = self.client.get(f"/api/accounts/{self.account_id}/review/trend?days=7&scope=tracked").json()
        self.assertEqual(trend["days"], 7)
        self.assertEqual(trend["scope"], "tracked")
        factors = self.client.get(f"/api/accounts/{self.account_id}/review/factors?dimension=format&metric=mean&days=90").json()
        self.assertEqual(factors["metric"], "mean")
        self.assertEqual([group["name"] for group in factors["groups"]], ["视频"])

    def test_factor_confirm_round_trip(self):
        detail = self.client.get(f"/api/review/works/{self.work_id}/factors").json()
        self.assertFalse(detail["confirmed"])
        self.assertTrue(detail["daily"]["ok"])
        self.assertEqual(detail["daily"]["views"], 70)
        response = self.client.put(
            f"/api/review/works/{self.work_id}/factors",
            json={"hook": {"id": "hook-quantified", "name": "量化冲击"}, "confirmed": True},
        )
        self.assertEqual(response.status_code, 200)
        saved = response.json()
        self.assertTrue(saved["confirmed"])
        self.assertEqual(saved["factors"]["hook"]["name"], "量化冲击")
        # 作品发布于 45 天前，默认近 30 天范围之外，近 90 天仍应参与比较。
        listed = self.client.get(f"/api/accounts/{self.account_id}/review/factors?dimension=hook&days=90").json()
        self.assertEqual([group["name"] for group in listed["groups"]], ["量化冲击"])
        self.assertEqual(listed["coverage"]["pendingFactors"], 0)
        outside = self.client.get(f"/api/accounts/{self.account_id}/review/factors?dimension=hook").json()
        self.assertEqual(outside["groups"], [])
        self.assertEqual(outside["coverage"]["outOfRange"], 1)

    def test_factor_confirm_rejects_unknown_fields(self):
        response = self.client.put(
            f"/api/review/works/{self.work_id}/factors",
            json={"hook": {"name": "量化冲击"}, "unexpected": 1},
        )
        self.assertEqual(response.status_code, 422)

    def test_script_suggestions_come_from_the_linked_script(self):
        script = self.workspace.create_script_draft(
            self.account_id,
            {
                "title": "一条作品",
                "contentFormat": "video",
                "hook": {"id": "hook-result-first", "name": "先给答案"},
                "structure": {"id": "structure-video-problem", "name": "痛点解决型"},
            },
        )
        self.store.link_script(self.work_id, script["id"])
        payload = self.client.post(f"/api/review/works/{self.work_id}/factors/suggest", json={"mode": "script"}).json()
        self.assertEqual(payload["suggestions"]["hook"], "先给答案")
        self.assertEqual(payload["suggestions"]["structure"], "痛点解决型")
        self.assertEqual(payload["origin"], "direct")
        batch = self.client.post(f"/api/accounts/{self.account_id}/review/factors/suggest", json={"mode": "script"}).json()
        self.assertIn("catalog", batch)
        self.assertEqual([item["workId"] for item in batch["pending"]], [self.work_id])
        self.assertEqual(batch["pending"][0]["suggestions"]["hook"], "先给答案")
        self.assertFalse(batch["pending"][0]["hasScriptContent"])

    def test_ai_suggestions_require_a_final_draft(self):
        script = self.workspace.create_link_script(self.account_id, "link-task-1", "https://v.douyin.com/example")
        self.store.link_script(self.work_id, script["id"])
        response = self.client.post(f"/api/review/works/{self.work_id}/factors/suggest", json={"mode": "ai"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "review_factor_draft_required")
        script_payload = self.client.post(f"/api/review/works/{self.work_id}/factors/suggest", json={"mode": "script"}).json()
        self.assertEqual(script_payload["origin"], "reference")
        self.assertEqual(script_payload["suggestions"], {})


if __name__ == "__main__":
    unittest.main()
