import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app import main as main_module
from app.review import (
    ReviewCollectionError,
    ReviewStore,
    build_manual_topic_fields,
    collect_douyin_works,
    compute_next_run,
    default_config,
    normalize_douyin_work,
    parse_metric,
    summarize,
)
from app.workspace import WorkspaceStore


MANAGE_URL = "https://creator.douyin.com/creator-micro/content/manage"


def make_raw(title, *, published="2026年09月17日 18:30", duration="00:26", metrics=None, status="已发布"):
    return {
        "title": title,
        "publishedText": published,
        "durationText": duration,
        "statusText": status,
        "metrics": metrics if metrics is not None else {},
    }


def full_metrics(views):
    return {
        "播放": str(views),
        "点赞": "12",
        "评论": "3",
        "分享": "2",
        "收藏": "7",
        "完播率": "24.8%",
        "2秒跳出率": "27.3%",
        "吸粉量": "5",
    }


class FakePage:
    """按脚本返回抓取结果的假页面，用来验证采集流程而不启动真实浏览器。"""

    def __init__(self, payload, *, ready_after=1, url=MANAGE_URL):
        self._payload = payload
        self._ready_after = ready_after
        self.url = url
        self.goto_urls = []
        self.scrolls = 0
        self.extract_calls = 0
        self.request = None

    def goto(self, url):
        self.goto_urls.append(url)

    def evaluate(self, script):
        if "scrollTop" in script:
            self.scrolls += 1
            return {"target": "list", "top": 1, "height": 2}
        self.extract_calls += 1
        if self.extract_calls < self._ready_after:
            return {"works": [], "hasList": False, "bodyText": "加载中，请稍候..."}
        payload = self._payload
        if callable(payload):
            payload = payload(self.extract_calls)
        return payload


class MetricParsingTest(unittest.TestCase):
    def test_missing_platform_values_stay_empty_instead_of_zero(self):
        self.assertIsNone(parse_metric("views", "-"))
        self.assertIsNone(parse_metric("views", "--"))
        self.assertIsNone(parse_metric("views", "—"))
        self.assertIsNone(parse_metric("completionRate", "--"))
        self.assertEqual(parse_metric("views", "0"), 0)

    def test_counts_percentages_and_image_average(self):
        self.assertEqual(parse_metric("views", "1.2万"), 12000)
        self.assertEqual(parse_metric("views", "1,024"), 1024)
        self.assertEqual(parse_metric("completionRate", "24.8%"), 24.8)
        self.assertEqual(parse_metric("avgImagesViewed", "3.5 张"), 3.5)

    def test_normalize_strips_private_prefix_and_keeps_kind(self):
        record = normalize_douyin_work(
            {**make_raw("新手小白一键开播", published="2024年06月13日 11:54", status="私密"), "privateBadge": True},
            account_id="acc-1",
            collected_at="2026-09-18T00:00:00+00:00",
        )
        self.assertEqual(record["title"], "新手小白一键开播")
        self.assertEqual(record["visibility"], "private")
        self.assertEqual(record["durationSeconds"], 26)
        self.assertFalse(any(value is not None for value in record["metrics"].values()))

        image_record = normalize_douyin_work(
            {"title": "入冬八件套", "imageCount": "8 张", "publishedText": "2023年12月13日 16:31"},
            account_id="acc-1",
            collected_at="2026-09-18T00:00:00+00:00",
        )
        self.assertEqual(image_record["kind"], "image")

    def test_private_badge_marks_the_work_without_touching_the_title(self):
        """「私密」是标题外的徽标；标题里出现同样的字不能算私密作品。"""
        badged = normalize_douyin_work(
            {**make_raw("#家乡特产 #黑糯米"), "privateBadge": True},
            account_id="acc-1",
            collected_at="2026-09-18T00:00:00+00:00",
        )
        self.assertEqual(badged["visibility"], "private")
        self.assertEqual(badged["title"], "#家乡特产 #黑糯米")

        titled = normalize_douyin_work(
            make_raw("私密内容怎么合规发布", status="已发布"),
            account_id="acc-1",
            collected_at="2026-09-18T00:00:00+00:00",
        )
        self.assertEqual(titled["visibility"], "public")
        self.assertEqual(titled["title"], "私密内容怎么合规发布")


class CollectionFlowTest(unittest.TestCase):
    def collect(self, page, **kwargs):
        kwargs.setdefault("scope", "all")
        # 空状态判定会等后台真正出现列表，测试里不等这个真实等待。
        kwargs.setdefault("list_ready_timeout_seconds", 0.05)
        return collect_douyin_works(page, account_id="acc-1", sleep=lambda _seconds: None, **kwargs)

    def test_navigation_failures_have_actionable_and_accurate_messages(self):
        from playwright.sync_api import Error, TimeoutError
        cases = [
            (TimeoutError("Page.goto: Timeout 30000ms exceeded."), "page_load_timeout", "加载超时"),
            (Error("Page.goto: net::ERR_PROXY_CONNECTION_FAILED"), "proxy_connection_failed", "代理连接失败"),
            (Error("Page.goto: net::ERR_TUNNEL_CONNECTION_FAILED"), "proxy_connection_failed", "代理连接失败"),
            (Error("Page.goto: net::ERR_CONNECTION_CLOSED"), "network_connection_failed", "连接中断"),
            (Error("Page.goto: net::ERR_NAME_NOT_RESOLVED"), "network_connection_failed", "网络连接异常"),
        ]
        for error, code, message in cases:
            with self.subTest(code=code, error=str(error)):
                page = FakePage({})
                with patch.object(page, "goto", side_effect=error):
                    with self.assertRaises(ReviewCollectionError) as ctx:
                        self.collect(page)
                self.assertEqual(ctx.exception.code, code)
                self.assertIn(message, ctx.exception.message)
                self.assertIn("已保留上一次的数据", ctx.exception.message)
                if code != "proxy_connection_failed":
                    self.assertNotIn("代理连接失败", ctx.exception.message)

    def test_unrelated_navigation_errors_are_not_mislabeled_as_network(self):
        page = FakePage({})
        with patch.object(page, "goto", side_effect=RuntimeError("unexpected bug")):
            with self.assertRaisesRegex(RuntimeError, "unexpected bug"):
                self.collect(page)

    def test_opens_content_manage_and_waits_for_list(self):
        payload = {
            "works": [make_raw("第一条", metrics=full_metrics(518))],
            "hasList": True,
            "bodyText": "内容管理",
        }
        page = FakePage(payload, ready_after=2)
        result = self.collect(page)

        self.assertEqual(page.goto_urls, [MANAGE_URL])
        self.assertEqual(len(result["works"]), 1)
        self.assertEqual(result["works"][0]["metrics"]["views"], 518)

    def test_login_required_is_reported_not_treated_as_empty_list(self):
        page = FakePage(
            {"works": [], "hasList": False, "bodyText": "登录后查看更多"},
            url="https://creator.douyin.com/login",
        )
        with self.assertRaises(ReviewCollectionError) as ctx:
            self.collect(page)
        self.assertEqual(ctx.exception.code, "login_required")

    def test_scope_stops_scrolling_once_older_work_is_seen(self):
        payload = {
            "works": [
                make_raw("新作品", published=datetime.now(timezone.utc).strftime("%Y年%m月%d日 %H:%M"), metrics=full_metrics(100)),
                make_raw("旧作品", published="2023年09月02日 21:40", metrics=full_metrics(50)),
            ],
            "hasList": True,
            "bodyText": "内容管理",
        }
        page = FakePage(payload)
        result = self.collect(page, scope="recent30")

        self.assertEqual([work["title"] for work in result["works"]], ["新作品"])
        self.assertEqual(page.scrolls, 0)

    def test_repeated_cards_are_deduplicated_by_fingerprint(self):
        payload = {
            "works": [
                make_raw("重复作品", metrics=full_metrics(10)),
                make_raw("重复作品", metrics=full_metrics(10)),
            ],
            "hasList": True,
            "bodyText": "内容管理",
        }
        page = FakePage(payload)
        result = self.collect(page)
        self.assertEqual(len(result["works"]), 1)

    def test_account_without_works_is_not_reported_as_a_selector_failure(self):
        page = FakePage({"works": [], "hasList": False, "bodyText": "内容管理 暂无作品 去发布作品"})
        result = self.collect(page)
        self.assertEqual(result["works"], [])
        self.assertEqual(result["rounds"], 0)

    def test_page_without_cards_or_empty_state_is_reported_as_unavailable(self):
        """页面改版不能写成「0 条作品」，否则会把采集失败记成运营数据。"""
        page = FakePage({"works": [], "hasList": False, "bodyText": "内容管理 作品排行 …"})
        with self.assertRaises(ReviewCollectionError) as ctx:
            self.collect(page)
        self.assertEqual(ctx.exception.code, "list_unavailable")


class TopicDraftTest(unittest.TestCase):
    """复盘转选题：预填要能用，且不写入会失效的临时地址。"""

    def test_title_drops_hashtags_and_materials_stay_empty(self):
        work = normalize_douyin_work(
            make_raw(
                "text_service调价：缓存价格暴涨11倍 8月17日起 #text_service #AI #text_service调价",
                metrics=full_metrics(352),
            ),
            account_id="acc-1",
            collected_at="2026-09-18T00:00:00+00:00",
        )
        work["note"] = "下一条先展示成片里的实际对比"
        work["coverUrl"] = "https://p11-sign.douyinpic.com/x.webp?x-expires=1790874000"
        fields = build_manual_topic_fields(work, week_start="2026-09-14")

        self.assertNotIn("#", fields["title"])
        self.assertTrue(fields["title"].endswith("（优化版）"))
        self.assertLessEqual(len(fields["title"]), 160)
        self.assertEqual(fields["materials"], "", "签名封面链接过期后就是死链，不能当素材")
        self.assertEqual(fields["category"], "test")
        self.assertEqual(fields["weekStart"], "2026-09-14")
        self.assertIn("下一条先展示成片里的实际对比", fields["outline"])
        self.assertIn("播放 352", fields["outline"])
        self.assertIn("2026年09月17日 18:30", fields["outline"])

    def test_long_title_is_truncated_instead_of_carrying_the_whole_caption(self):
        work = normalize_douyin_work(
            make_raw("很长的一条口播文案" * 12, metrics=full_metrics(10)),
            account_id="acc-1",
            collected_at="2026-09-18T00:00:00+00:00",
        )
        fields = build_manual_topic_fields(work)
        self.assertIn("…", fields["title"])
        self.assertLessEqual(len(fields["title"]), 160)


class ReviewCollectionJobTest(unittest.TestCase):
    """首次采集建立完整索引，之后才按设置的范围更新。"""

    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        self.root = Path(self._temp_dir.name)
        self.store = ReviewStore(self.root / "workspace")
        self.account_id = "acc-1"
        patcher = patch("app.main.review_store", self.store)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self._temp_dir.cleanup()

    def run_job(self, scopes, *, blocking=None):
        async def fake_blocking(fn, account_id, platform, scope):
            if blocking is not None:
                return blocking(fn, account_id, platform, scope)
            if fn is main_module._review_collect_blocking:
                scopes.append(scope)
            return {"works": [], "rounds": 1, "truncated": False, "elapsed": 0.1}

        with patch("app.main._run_review_blocking", fake_blocking):
            asyncio.run(main_module._run_review_collection(self.account_id, trigger="manual"))

    def test_collection_preserves_existing_browser_after_reports(self):
        from unittest.mock import AsyncMock, Mock
        events = []
        async def reports(*args, **kwargs):
            events.append("reports")
            return ({}, "")
        def close(account_id):
            self.assertEqual(account_id, self.account_id)
            self.assertTrue(self.store.get_config(account_id)["running"])
            events.append("close")
        with patch("app.main._run_review_blocking", AsyncMock(return_value={"works": []})), \
             patch("app.main._review_sync_account_reports", reports), \
             patch("app.main._remember_review_onboarding"), \
             patch("app.main.publisher_service", Mock(close_account_browser=close)):
            asyncio.run(main_module._run_review_collection(self.account_id, trigger="manual"))
        self.assertEqual(events, ["reports"])
        self.assertEqual(self.store.get_config(self.account_id)["status"], "success")

    def test_first_collection_indexes_everything_then_follows_the_scope(self):
        self.store.save_config(self.account_id, {"enabled": True, "scope": "recent30"})
        scopes = []
        self.run_job(scopes)
        self.assertEqual(scopes, ["all"])
        self.assertTrue(self.store.get_config(self.account_id)["lastResult"]["firstRun"])

        raw = make_raw("已入库作品", metrics=full_metrics(10))
        raw["fingerprint"] = "fp-1"
        self.store.upsert_works(
            self.account_id,
            [normalize_douyin_work(raw, account_id=self.account_id, collected_at="2026-09-18T00:00:00+00:00")],
            collected_at="2026-09-18T00:00:00+00:00",
        )
        self.store.save_config(self.account_id, {"scope": "recent90"})
        scopes = []
        self.run_job(scopes)
        self.assertEqual(scopes, ["recent90"])
        self.assertFalse(self.store.get_config(self.account_id)["lastResult"]["firstRun"])


    def test_second_collection_also_backfills_missing_daily_reports(self):
        """第二次采集除了作品列表，还要按缺口补官方逐日明细。"""
        self.store.save_config(self.account_id, {"enabled": True, "scope": "recent30"})
        raw = make_raw("已入库作品", metrics=full_metrics(10))
        record = normalize_douyin_work(raw, account_id=self.account_id, collected_at="2026-09-18T00:00:00+00:00")
        self.store.upsert_works(self.account_id, [record], collected_at="2026-09-18T00:00:00+00:00")
        work_id = self.store.list_works(self.account_id)[0]["id"]
        targets_seen = []
        scopes = []

        async def blocking(fn, account_id, platform, scope):
            if fn is main_module._review_collect_blocking:
                scopes.append(scope)
                return {"works": [], "rounds": 1, "truncated": False, "elapsed": 0.1}
            targets_seen.extend(scope)
            return {"rows": {}, "reports": [], "errors": []}

        with patch("app.main._run_review_blocking", blocking):
            asyncio.run(main_module._run_review_collection(self.account_id, trigger="schedule"))

        self.assertEqual(scopes, ["recent30"])
        self.assertEqual([target["workId"] for target in targets_seen], [work_id])
        self.assertTrue(targets_seen[0]["missingDays"] > 0)
        self.assertFalse(targets_seen[0]["hasWindow"])
        self.assertEqual(self.store.get_config(self.account_id)["lastResult"]["trigger"], "schedule")


class ReviewStoreTest(unittest.TestCase):



    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        self.root = Path(self._temp_dir.name)
        self.store = ReviewStore(self.root / "workspace")
        self.account_id = "acc-1"
        self.other_account_id = "acc-2"

    def tearDown(self):
        self._temp_dir.cleanup()

    def work(self, title, *, views, metrics=True, collected_at="2026-09-18T00:00:00+00:00"):
        raw = make_raw(title, metrics=full_metrics(views) if metrics else {"播放": "-"})
        raw["fingerprint"] = f"fp-{title}-{views}"
        record = normalize_douyin_work(raw, account_id=self.account_id, collected_at=collected_at)
        record["fingerprint"] = f"fp-{title}"
        return record

    def test_snapshots_grow_only_when_metrics_change(self):
        work = self.work("第一条", views=100)
        first = self.store.upsert_works(self.account_id, [work], collected_at="2026-09-18T00:00:00+00:00")
        self.assertEqual(first, {"created": 1, "updated": 0, "unchanged": 0, "total": 1})

        same = self.store.upsert_works(self.account_id, [work], collected_at="2026-09-18T01:00:00+00:00")
        self.assertEqual(same["unchanged"], 1)
        self.assertEqual(self.store.list_works(self.account_id)[0]["snapshotCount"], 1)

        changed = self.store.upsert_works(
            self.account_id,
            [self.work("第一条", views=200)],
            collected_at="2026-09-18T02:00:00+00:00",
        )
        self.assertEqual(changed["updated"], 1)
        detail = self.store.get_work(self.store.list_works(self.account_id)[0]["id"])
        self.assertEqual(detail["snapshotCount"], 2)
        self.assertEqual(detail["metrics"]["views"], 200)

    def test_accounts_stay_isolated(self):
        self.store.upsert_works(self.account_id, [self.work("A 账号作品", views=10)], collected_at="2026-09-18T00:00:00+00:00")
        other = self.work("B 账号作品", views=20)
        other["accountId"] = self.other_account_id
        self.store.upsert_works(self.other_account_id, [other], collected_at="2026-09-18T00:00:00+00:00")

        self.assertEqual([work["title"] for work in self.store.list_works(self.account_id)], ["A 账号作品"])
        self.assertEqual([work["title"] for work in self.store.list_works(self.other_account_id)], ["B 账号作品"])
        self.assertEqual(self.store.delete_account(self.account_id), 1)
        self.assertEqual(self.store.list_works(self.account_id), [])
        self.assertEqual(len(self.store.list_works(self.other_account_id)), 1)

    def test_deleting_an_account_also_drops_its_cover_cache(self):
        self.store.upsert_works(self.account_id, [self.work("A 账号作品", views=10)], collected_at="2026-09-18T00:00:00+00:00")
        cover_dir = self.store.covers_dir / self.account_id
        cover_dir.mkdir(parents=True, exist_ok=True)
        (cover_dir / "a.jpg").write_bytes(b"cover")
        other_dir = self.store.covers_dir / self.other_account_id
        other_dir.mkdir(parents=True, exist_ok=True)
        (other_dir / "b.jpg").write_bytes(b"cover")

        self.store.delete_account(self.account_id)

        self.assertFalse(cover_dir.exists(), "账号删除后封面缓存不该留下")
        self.assertTrue(other_dir.exists(), "其他账号的封面缓存不受影响")

    def test_cover_file_rejects_paths_outside_the_account_folder(self):
        cover_dir = self.store.covers_dir / self.account_id
        cover_dir.mkdir(parents=True, exist_ok=True)
        (cover_dir / "a.jpg").write_bytes(b"cover")
        self.assertTrue(self.store.cover_file(self.account_id, "a.jpg"))
        self.assertIsNone(self.store.cover_file(self.account_id, "../other/b.jpg"))
        self.assertIsNone(self.store.cover_file(self.account_id, "missing.jpg"))
        self.assertIsNone(self.store.cover_file("", "a.jpg"))

    def test_config_validation_and_schedule(self):
        with self.assertRaises(ValueError):
            self.store.save_config(self.account_id, {"intervalMinutes": 45})
        with self.assertRaises(ValueError):
            self.store.save_config(self.account_id, {"dailyTime": "25:00"})

        config = self.store.save_config(self.account_id, {"enabled": True, "intervalMinutes": 30, "scope": "recent90"})
        self.assertTrue(config["enabled"])
        self.assertEqual(config["intervalMinutes"], 30)
        self.assertEqual(config["scope"], "recent90")
        self.assertAlmostEqual(
            datetime.fromisoformat(config["nextRunAt"]),
            datetime.now(timezone.utc) + timedelta(minutes=30),
            delta=timedelta(minutes=1),
        )
        self.assertEqual(self.store.due_account_ids(), [])

        # 到点之后进入待采集，采集中不重复触发。
        self.store.record_status(self.account_id, "running", "正在采集")
        bucket_config = {"enabled": True, "intervalMinutes": 30, "nextRunAt": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()}
        self.store.save_config(self.account_id, {"enabled": True, "intervalMinutes": 30})
        self.assertEqual(self.store.due_account_ids(), [])

        interrupted = self.store.reset_running()
        self.assertEqual(interrupted, [self.account_id])
        self.assertEqual(self.store.get_config(self.account_id)["status"], "idle")

        # 手动把下一次执行时间改到过去，模拟服务停机期间错过的任务。
        data = {"version": 1, "accounts": {self.account_id: {"config": bucket_config, "works": [], "history": []}}}
        self.store._write(data)
        self.assertEqual(self.store.due_account_ids(), [self.account_id])
        self.assertEqual(self.store.due_account_ids(respect_retry_delay=True), [self.account_id])

    def test_next_run_for_daily_mode_is_in_the_future(self):
        config = {**default_config(), "enabled": True, "mode": "daily", "dailyTime": "12:30"}
        moment = datetime(2026, 9, 18, 13, 0, tzinfo=timezone.utc)
        next_run = datetime.fromisoformat(compute_next_run(config, now=moment))
        self.assertEqual(next_run.date().isoformat(), "2026-09-19")
        self.assertEqual((next_run.hour, next_run.minute), (12, 30))

    def test_note_review_and_script_link(self):
        self.store.upsert_works(self.account_id, [self.work("第一条", views=10)], collected_at="2026-09-18T00:00:00+00:00")
        work_id = self.store.list_works(self.account_id)[0]["id"]

        saved = self.store.save_note(work_id, note="下一条先展示成片", reviewed=True)
        self.assertEqual(saved["note"], "下一条先展示成片")
        self.assertTrue(saved["reviewedAt"])
        self.assertEqual(self.store.get_config(self.account_id)["pendingReviewCount"], 0)

        linked = self.store.link_script(work_id, "script-1")
        self.assertEqual(linked["scriptId"], "script-1")
        self.store.unlink_script("script-1")
        self.assertEqual(self.store.get_work(work_id)["scriptId"], "")

    def test_summary_counts_only_works_with_platform_values(self):
        self.store.upsert_works(
            self.account_id,
            [self.work("有数据", views=100), self.work("无数据", views=0, metrics=False)],
            collected_at="2026-09-18T00:00:00+00:00",
        )
        summary = summarize(self.store.list_works(self.account_id))
        self.assertEqual(summary["workCount"], 2)
        self.assertEqual(summary["worksWithData"], 1)
        self.assertEqual(summary["metricTotals"]["views"], 100)
        self.assertEqual(summary["worksPendingReview"], 2)


class ReviewSchedulerTest(unittest.IsolatedAsyncioTestCase):
    """定时采集的触发路径必须真的能创建任务（线程池里没有事件循环）。"""

    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        root = Path(self._temp_dir.name)
        self.store = ReviewStore(root / "workspace")
        self.account_id = "acc-1"
        patcher = patch("app.main.review_store", self.store)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self._temp_dir.cleanup()

    async def test_due_account_starts_a_scheduled_collection(self):
        self.store.save_config(self.account_id, {"enabled": True, "intervalMinutes": 30})
        data = {
            "version": 1,
            "accounts": {
                self.account_id: {
                    "config": {
                        "enabled": True,
                        "mode": "interval",
                        "intervalMinutes": 30,
                        "nextRunAt": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
                        "status": "idle",
                    },
                    "works": [],
                    "history": [],
                }
            },
        }
        self.store._write(data)

        started = []

        def fake_start(account_id, *, trigger):
            started.append((account_id, trigger))
            return "started"

        with patch("app.main._start_review_collection", fake_start):
            await main_module._check_review_schedule()

        self.assertEqual(started, [(self.account_id, "schedule")])

    async def test_not_due_account_is_left_alone(self):
        self.store.save_config(self.account_id, {"enabled": False})
        started = []
        with patch("app.main._start_review_collection", lambda *a, **k: started.append(a)):
            await main_module._check_review_schedule()
        self.assertEqual(started, [])

    async def test_collection_runs_on_the_event_loop_thread(self):
        """create_task 只有在事件循环线程里才有效，这里守住这条约束。"""
        self.store.save_config(self.account_id, {"enabled": True})
        data = {
            "version": 1,
            "accounts": {
                self.account_id: {
                    "config": {"enabled": True, "mode": "interval", "intervalMinutes": 60, "nextRunAt": "", "status": "idle"},
                    "works": [],
                    "history": [],
                }
            },
        }
        self.store._write(data)
        calls = []

        async def fake_collection(account_id, *, trigger):
            calls.append((account_id, trigger))

        with patch("app.main._run_review_collection", fake_collection):
            outcome = main_module._start_review_collection(self.account_id, trigger="schedule")
            self.assertEqual(outcome, "started")
            await asyncio.sleep(0)

        self.assertEqual(calls, [(self.account_id, "schedule")])


class ReviewApiTest(unittest.TestCase):
    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        root = Path(self._temp_dir.name)
        self.workspace = WorkspaceStore(root / "workspace", root / "downloads")
        self.account = self.workspace.create_account("复盘账号", "both")
        self.other_account = self.workspace.create_account("另一个账号", "both")
        self.store = ReviewStore(root / "workspace")
        for target, value in (("app.main.workspace_store", self.workspace), ("app.main.review_store", self.store)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.account_id = self.account["id"]

    def tearDown(self):
        self._temp_dir.cleanup()

    def seed_work(self, title="第一条", views=518):
        raw = make_raw(title, metrics=full_metrics(views))
        raw["fingerprint"] = f"fp-{title}"
        record = normalize_douyin_work(raw, account_id=self.account_id, collected_at="2026-09-18T00:00:00+00:00")
        self.store.upsert_works(self.account_id, [record], collected_at="2026-09-18T00:00:00+00:00")
        return self.store.list_works(self.account_id)[0]["id"]

    def test_overview_reports_queued_job_before_running_status_is_saved(self):
        from unittest.mock import Mock
        job = Mock()
        job.done.return_value = False
        with patch.dict(main_module._review_jobs, {self.account_id: job}):
            result = asyncio.run(main_module.get_account_review(self.account_id))
        self.assertTrue(result["config"]["running"])

    def test_overview_returns_options_and_summary(self):
        self.seed_work()
        with TestClient(app) as client:
            response = client.get(f"/api/accounts/{self.account_id}/review")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["platform"], "douyin")
        self.assertEqual(body["summary"]["metricTotals"]["views"], 518)
        self.assertIn(60, body["options"]["intervalMinutes"])
        self.assertEqual(body["config"]["enabled"], False)

    def test_config_endpoint_rejects_unsupported_interval(self):
        with TestClient(app) as client:
            ok = client.put(f"/api/accounts/{self.account_id}/review/config", json={"enabled": True, "intervalMinutes": 30})
            bad = client.put(f"/api/accounts/{self.account_id}/review/config", json={"intervalMinutes": 45})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["status"], "idle")
        self.assertEqual(bad.status_code, 400)

    def test_manual_collect_reports_conflict_when_running(self):
        with TestClient(app) as client, patch("app.main._start_review_collection", return_value="running"):
            response = client.post(f"/api/accounts/{self.account_id}/review/collect")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "review_collection_running")

    def test_collect_starts_without_touching_the_browser(self):
        with TestClient(app) as client, patch("app.main._start_review_collection", return_value="started") as starter:
            response = client.post(f"/api/accounts/{self.account_id}/review/collect")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "queued")
        self.assertEqual(starter.call_args.args[0], self.account_id)

    def test_note_script_link_experience_and_topic_draft(self):
        work_id = self.seed_work()
        script = self.workspace.create_blank_script(self.account_id, "来源脚本")
        with TestClient(app) as client:
            note = client.put(f"/api/review/works/{work_id}/note", json={"note": "下一条先展示成片", "reviewed": True})
            linked = client.put(f"/api/review/works/{work_id}/script", json={"scriptId": script["id"]})
            cross = client.put(f"/api/review/works/{work_id}/script", json={"scriptId": "not-a-script"})
            draft = client.post(f"/api/review/works/{work_id}/topic-draft", json={})
            experience = client.post(f"/api/review/works/{work_id}/experience")

        self.assertEqual(note.status_code, 200)
        self.assertTrue(note.json()["reviewedAt"])
        self.assertEqual(linked.json()["scriptId"], script["id"])
        self.assertEqual(cross.status_code, 404)
        self.assertIn("下一条先展示成片", draft.json()["fields"]["outline"])
        self.assertEqual(draft.json()["fields"]["category"], "test")
        self.assertEqual(experience.status_code, 200)
        self.assertEqual(experience.json()["created"], 1)
        pending = self.workspace.list_pending_experiences(self.account_id)
        self.assertEqual(len(pending["content"]), 1)
        self.assertIn("第一条", pending["content"][0]["evidence"])

    def test_experience_requires_a_note_first(self):
        work_id = self.seed_work()
        with TestClient(app) as client:
            response = client.post(f"/api/review/works/{work_id}/experience")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "review_note_required")


if __name__ == "__main__":
    unittest.main()
