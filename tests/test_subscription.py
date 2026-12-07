"""工作台订阅与积分接入层：会话、账本、套餐与错误收敛。"""
from __future__ import annotations

import asyncio
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.settings import AppSettings
from app.subscription import (
    invalidate_subscription_cache,
    MOCK_CODE,
    MockPlatform,
    _live_subscription_view,
    PLAN_CATALOG,
    MOCK_SEED_LEDGER,
    PUBLIC_ERROR_MESSAGES,
    SubscriptionError,
    SubscriptionService,
    SubscriptionStore,
    charge_points,
    mask_phone,
    normalize_platform_mode,
    pay_channel_id,
    plan_view,
    plans_view,
    points,
    points_text,
    public_error_code,
)
from app.workspace import WorkspaceStore


def _service(workspace: Path, **overrides: object) -> SubscriptionService:
    settings = replace(AppSettings(workbench_platform_mode="mock"), **overrides)
    return SubscriptionService(SubscriptionStore(workspace), settings)


def run(coroutine):
    """接入层对外全是 async，测试里逐次跑完即可。"""
    return asyncio.run(coroutine)


SEED_COUNT = len(MOCK_SEED_LEDGER)


class PointsMathTest(unittest.TestCase):
    def test_points_use_fixed_point_strings(self):
        self.assertEqual(points_text(682.5), "682.500")
        self.assertEqual(points_text("12"), "12.000")
        self.assertEqual(points_text("0.0004"), "0.000")

    def test_invalid_values_collapse_to_zero(self):
        # 脏数据不能把余额算成负数或抛错。
        self.assertEqual(points(None), points("0"))
        self.assertEqual(points("abc"), points("0"))

    def test_charge_rounds_up_once(self):
        self.assertEqual(charge_points("6.000", 2), points("12.000"))
        self.assertEqual(charge_points("0.200", 1), points("0.200"))
        # 正单价不能被量化成 0：否则付费能力会静默变成免费。
        self.assertEqual(charge_points("0.0001", 1), points("0.001"))
        self.assertEqual(charge_points("6.000", 0), points("0"))

    def test_phone_helpers(self):
        self.assertEqual(mask_phone("13800008000"), "138****8000")
        self.assertEqual(mask_phone("123"), "123")

    def test_pay_channel_normalizes_labels_and_ids(self):
        self.assertEqual(pay_channel_id("微信支付"), "wechat")
        self.assertEqual(pay_channel_id("支付宝"), "alipay")
        self.assertEqual(pay_channel_id("alipay"), "alipay")
        self.assertEqual(pay_channel_id(""), "")
        self.assertEqual(pay_channel_id("信用卡"), "")


class CatalogTest(unittest.TestCase):
    def test_three_plans_match_confirmed_prices_and_points(self):
        view = plans_view()
        self.assertEqual(
            [(item["priceText"], item["points"]) for item in view["items"]],
            [("69.90", "699.000"), ("99.00", "990.000"), ("199.00", "1990.000")],
        )
        self.assertEqual(len(view["items"]), len(PLAN_CATALOG))

    def test_plan_view_exposes_entitlements_and_capabilities(self):
        item = plan_view(PLAN_CATALOG[0])
        self.assertIn("不额外限制创作账号数量", item["entitlements"])
        self.assertIn("生成封面", item["capabilities"])
        self.assertEqual(item["periodType"], "natural_month")

    def test_error_code_falls_back_to_upstream_unavailable(self):
        self.assertEqual(public_error_code("insufficient_points"), "insufficient_points")
        self.assertEqual(public_error_code("something_new"), "upstream_unavailable")

    def test_sms_and_login_codes_keep_their_own_message(self):
        # 登录/验证码失败必须显示真实原因，不能统一压成“服务不可用”。
        for code in (
            "invalid_phone",
            "invalid_code_format",
            "sms_code_invalid",
            "sms_code_expired",
            "sms_code_locked",
            "sms_rate_limited",
            "sms_template_invalid",
            "sms_channel_unavailable",
            "sms_send_failed",
        ):
            self.assertEqual(public_error_code(code), code)
            self.assertIn(code, PUBLIC_ERROR_MESSAGES)
        self.assertEqual(normalize_platform_mode("LIVE"), "live")
        self.assertEqual(normalize_platform_mode("nonsense"), "mock")


class MockFlowTest(unittest.TestCase):
    def setUp(self) -> None:
        clock = patch("app.subscription._now_text", return_value="2026-10-01T12:00:00+08:00")
        clock.start()
        self.addCleanup(clock.stop)
        self._directory = TemporaryDirectory()
        self.workspace = Path(self._directory.name)
        self.service = _service(self.workspace)

    def tearDown(self) -> None:
        self._directory.cleanup()

    def _login(self) -> None:
        code = run(self.service.send_code("13800008000"))
        self.assertTrue(code["sent"])
        result = run(self.service.login("13800008000", MOCK_CODE))
        self.assertTrue(result["registered"])

    def test_login_requires_valid_phone_and_code(self):
        with self.assertRaises(SubscriptionError) as ctx:
            run(self.service.login("138", MOCK_CODE))
        self.assertEqual(ctx.exception.code, "unsupported_input")
        with self.assertRaises(SubscriptionError):
            run(self.service.login("13800008000", "000000"))
        self.assertFalse(self.service.session_view()["loggedIn"])

    def test_balance_requires_login(self):
        with self.assertRaises(SubscriptionError) as ctx:
            run(self.service.balance())
        self.assertEqual(ctx.exception.code, "unauthorized")

    def test_balance_returns_available_and_frozen_separately(self):
        self._login()
        balance = run(self.service.balance())
        self.assertEqual(balance["available"], "682.500")
        self.assertEqual(balance["frozen"], "12.000")

    def test_seeded_ledger_reconciles_with_the_balance(self):
        """演示数据不能自相矛盾：发放减去已消耗和冻结，必须等于可用积分。"""
        self._login()
        items = run(self.service.ledger(page_size=100))["items"]
        granted = sum(points(item["pointsChange"]) for item in items if item["type"] == "grant")
        settled = -sum(points(item["pointsChange"]) for item in items if item["type"] == "settle")
        balance = run(self.service.balance())
        self.assertEqual(granted - settled - points(balance["frozen"]), points(balance["available"]))

    def test_existing_session_without_demo_data_is_reseeded(self):
        """升级到带演示数据的版本后，已登录的旧本地状态不能一直是空列表。"""
        store = SubscriptionStore(self.workspace)
        run(self.service.login("13800008000", MOCK_CODE))
        legacy = store.load()
        legacy["mock"]["ledger"] = []
        legacy["mock"]["orders"] = []
        store.save(legacy)
        fresh = _service(self.workspace)
        self.assertEqual(run(fresh.ledger())["total"], SEED_COUNT)
        self.assertEqual(run(fresh.orders())["total"], 1)
        # 补种结果写回本地，避免每次读取都重算。
        self.assertEqual(len(store.load()["mock"]["ledger"]), SEED_COUNT)

    def test_ledger_is_newest_first(self):
        """列表按时间倒序，最新的一条在最上面。"""
        self._login()
        stamps = [item["createdAt"] for item in run(self.service.ledger(page_size=100))["items"]]
        self.assertEqual(stamps, sorted(stamps, reverse=True))

    def test_spend_deducts_points_and_writes_ledger(self):
        self._login()
        result = run(self.service.spend("svc.cover_image", 2, ref_id="T-1001"))
        self.assertEqual(result["chargedPoints"], "12.000")
        self.assertEqual(run(self.service.balance())["available"], "670.500")
        page = run(self.service.ledger())
        self.assertEqual(page["items"][0]["type"], "settle")
        self.assertEqual(page["items"][0]["pointsChange"], "-12.000")

    def test_spend_without_enough_points_returns_subscribe_hint(self):
        self._login()
        with self.assertRaises(SubscriptionError) as ctx:
            # 封面单价 6 积分，一次生成 200 张需要 1200 积分，超出 682.5。
            run(self.service.spend("svc.cover_image", 200))
        exc = ctx.exception
        self.assertEqual(exc.code, "insufficient_points")
        self.assertTrue(exc.needs_subscription)
        self.assertEqual(exc.details["availablePoints"], "682.500")
        self.assertEqual(exc.details["requiredPoints"], "1200.000")
        self.assertTrue(exc.public_payload()["needsSubscription"])
        # 失败不扣点，也不写流水。
        self.assertEqual(run(self.service.balance())["available"], "682.500")
        self.assertEqual(run(self.service.ledger(page_size=100))["total"], SEED_COUNT)

    def test_purchase_opens_new_period_and_preserves_old_points(self):
        self._login()
        order = run(self.service.purchase("basic"))
        self.assertEqual(order["points"], "699.000")
        self.assertEqual(run(self.service.balance())["available"], "1381.500")
        kinds = [item["type"] for item in run(self.service.ledger())["items"]]
        self.assertEqual(kinds[0], "grant")
        self.assertNotIn("expire", kinds)
        # 冻结积分属于原任务，不随周期清零。
        self.assertEqual(run(self.service.balance())["frozen"], "12.000")
        subscription = run(self.service.subscription())
        self.assertEqual(subscription["planName"], "基础版")
        self.assertEqual(subscription["expiringPoints"], "699.000")
        self.assertFalse(subscription["autoRenew"])

    def test_purchase_rejects_unknown_plan(self):
        self._login()
        with self.assertRaises(SubscriptionError) as ctx:
            run(self.service.purchase("enterprise"))
        self.assertEqual(ctx.exception.code, "unsupported_input")

    def test_orders_are_paginated_and_filterable(self):
        self._login()
        run(self.service.purchase("basic"))
        run(self.service.purchase("pro"))
        page = run(self.service.orders())
        self.assertEqual(page["total"], 3)
        self.assertEqual(page["pageSize"], 10)
        # 新订单在前。
        self.assertEqual(page["items"][0]["planName"], "专业版")

    def test_purchase_records_the_selected_channel(self):
        """弹框里选的支付方式要落到订单上，界面才能显示支付方式。"""
        self._login()
        order = run(self.service.purchase("basic", method="支付宝"))
        self.assertEqual(order["payChannel"], "alipay")
        detail = run(self.service.order(order["orderId"]))
        self.assertEqual(detail["payChannel"], "alipay")

    def test_ledger_pagination_and_type_filter(self):
        self._login()
        for index in range(12):
            run(self.service.spend("svc.data_query", 1, ref_id="T-%04d" % index))
        first = run(self.service.ledger(page=1, page_size=10))
        self.assertEqual(len(first["items"]), 10)
        self.assertEqual(first["pageCount"], 2)
        second = run(self.service.ledger(page=2, page_size=10))
        self.assertEqual(len(second["items"]), 12 + SEED_COUNT - 10)
        # 发放类型只命中初始周期的发放记录。
        self.assertEqual(run(self.service.ledger(entry_type="issued"))["total"], 1)

    def test_ledger_last_period_is_empty(self):
        self._login()
        run(self.service.spend("svc.data_query", 1))
        self.assertEqual(run(self.service.ledger(period="last"))["total"], 0)

    def test_ledger_shows_one_row_per_task(self):
        """同一个任务的冻结与结算是两条流水，但界面上只能出现一行。"""
        self._login()
        store = SubscriptionStore(self.workspace)
        state = store.load()
        state["mock"]["ledger"].extend([
            {"id": "PL-T9001-F", "type": "freeze", "status": "processing", "pointsChange": "-1.400",
             "createdAt": "2026-09-27T16:40:00+08:00", "business": "关键词视频搜索",
             "businessCode": "svc.keyword_search", "refType": "task", "refId": "T-9001"},
            {"id": "PL-T9001-S", "type": "settle", "status": "done", "pointsChange": "-1.400",
             "createdAt": "2026-09-27T16:41:00+08:00", "business": "关键词视频搜索",
             "businessCode": "svc.keyword_search", "refType": "task", "refId": "T-9001"},
        ])
        store.save(state)
        items = run(_service(self.workspace).ledger(page_size=100))["items"]
        rows = [item for item in items if item["refId"] == "T-9001"]
        self.assertEqual(len(rows), 1, "同一任务不能既显示处理中又显示已结算")
        self.assertEqual(rows[0]["type"], "settle")
        self.assertEqual(rows[0]["pointsChange"], "-1.400")
        self.assertEqual(rows[0]["business"], "关键词视频搜索")
        self.assertEqual(rows[0]["createdAt"], "2026-09-27T16:41:00+08:00")

    def test_ledger_keeps_non_task_rows_separate(self):
        """周期发放与周期失效共用 refId 也不能被并成一行。"""
        self._login()
        with patch("app.subscription._now_text", return_value="2026-10-31T12:00:00+08:00"):
            run(self.service.purchase("basic"))
        kinds = [item["type"] for item in run(self.service.ledger())["items"]]
        self.assertEqual(kinds[:2], ["grant", "expire"])

    def test_ledger_marks_an_unsettled_task_as_frozen(self):
        """演示数据里在途的 T-1025 只有冻结流水：金额为负、等结算后才变。"""
        self._login()
        items = run(self.service.ledger(page_size=100))["items"]
        row = [item for item in items if item["refId"] == "T-1025"][0]
        self.assertEqual(row["type"], "freeze")
        self.assertEqual(row["pointsChange"], "-12.000")
        self.assertEqual(row["business"], "封面生成")

    def test_ledger_type_filter_follows_the_task_state(self):
        self._login()
        consumed = run(self.service.ledger(entry_type="consumed", page_size=100))["items"]
        self.assertTrue(consumed)
        self.assertEqual({item["type"] for item in consumed}, {"settle"})
        frozen = run(self.service.ledger(entry_type="frozen", page_size=100))["items"]
        self.assertEqual([item["refId"] for item in frozen], ["T-1025"])

    def test_logout_clears_local_state(self):
        self._login()
        self.assertEqual(run(self.service.logout()), {"loggedOut": True})
        self.assertFalse(self.service.session_view()["loggedIn"])


class MockBatchTest(unittest.TestCase):
    def platform(self, available="92.250", expires="2026-11-10T12:00:00+08:00"):
        return MockPlatform({"accessToken": "mock-test", "subscription": {
            "status": "active", "periodStart": "2026-10-10T12:00:00+08:00",
            "currentPeriodEnd": expires, "periodPoints": "990.000"},
            "points": {"available": available, "frozen": "12.000"}},
            [dict(item) for item in MOCK_SEED_LEDGER], [])

    def buy(self, platform, now="2026-10-31T12:00:00+08:00"):
        plan = {**PLAN_CATALOG[0], "points": "1000.000"}
        with patch("app.subscription._now_text", return_value=now), patch("app.subscription.find_plan", return_value=plan):
            platform.purchase("basic")

    def test_purchase_preserves_92_25_and_new_1000_with_independent_expiry(self):
        platform = self.platform()
        history = [dict(item) for item in platform.ledger]
        self.buy(platform)
        balance = platform.session["points"]
        self.assertEqual(balance["available"], "1092.250")
        self.assertEqual(balance["frozen"], "12.000")
        old, new = balance["cycles"]
        self.assertEqual(old["createdAt"], old["startedAt"])
        self.assertEqual(new["createdAt"], new["startedAt"])
        self.assertEqual(old["expiresAt"], "2026-11-10T12:00:00+08:00")
        self.assertEqual(new["expiresAt"], "2026-11-30T12:00:00+08:00")
        self.assertEqual(platform.subscription_view()["expiringPoints"], "1000.000")
        self.assertEqual(platform.ledger[1:], history)
        with patch("app.subscription._now_text", return_value=old["expiresAt"]):
            restored = MockPlatform.from_state({"mock": platform.dump()})
            self.assertEqual(restored.session["points"]["available"], "1000.000")
            again = MockPlatform.from_state({"mock": restored.dump()})
            self.assertEqual(again.ledger, restored.ledger)
        self.assertEqual(old["expiresAt"], "2026-11-10T12:00:00+08:00")

    def test_expired_history_is_not_restored_by_purchase_or_reload(self):
        platform = self.platform(available="0.000", expires="2026-10-27T12:00:00+08:00")
        self.buy(platform)
        self.assertEqual(platform.session["points"]["available"], "1000.000")
        with patch("app.subscription._now_text", return_value="2026-12-01T12:00:00+08:00"):
            expired = MockPlatform.from_state({"mock": platform.dump()})
            self.assertEqual(expired.session["points"]["available"], "0.000")
            loaded = MockPlatform.from_state({"mock": expired.dump()})
            self.assertEqual(loaded.session["points"]["available"], "0.000")
            self.assertEqual(loaded.ledger, expired.ledger)
        self.buy(expired, "2026-12-01T12:00:00+08:00")
        self.assertEqual(expired.session["points"]["available"], "1000.000")

    def test_legacy_summary_trial_without_expiry_keeps_trial_first_fallback(self):
        platform = self.platform()
        platform.session["points"].update(available="122.250", subscriptionAvailable="92.250", trialAvailable="30.000")
        self.buy(platform)
        platform.session["points"]["cycles"].reverse()
        with patch("app.subscription._now_text", return_value="2026-11-01T12:00:00+08:00"):
            platform.spend("svc.cover_image", 21, ref_id="T-batches")
        new, old = platform.session["points"]["cycles"]
        self.assertEqual(old["available"], "0.000")
        self.assertEqual(new["available"], "996.250")
        self.assertEqual(platform.session["points"]["trialAvailable"], "0.000")
        self.assertEqual(platform.session["points"]["available"], "996.250")

    def test_trial_batch_is_preserved_consumed_and_expires_independently(self):
        platform = self.platform()
        platform.session["points"].update(available="122.250", subscriptionAvailable="92.250", trialAvailable="30.000",
            cycles=[{"id": "trial", "source": "trial_gift", "available": "30.000",
                     "expiresAt": "2026-11-05T12:00:00+08:00"}])
        self.buy(platform)
        with patch("app.subscription._now_text", return_value="2026-11-01T12:00:00+08:00"):
            platform.spend("svc.cover_image", 2, ref_id="T-trial")
        self.assertEqual(platform.session["points"]["trialAvailable"], "18.000")
        self.assertEqual(platform.session["points"]["subscriptionAvailable"], "1092.250")
        with patch("app.subscription._now_text", return_value="2026-11-05T12:00:00+08:00"):
            platform.refresh_batches()
        self.assertEqual(platform.session["points"]["trialAvailable"], "0.000")
        self.assertEqual(platform.session["points"]["available"], "1092.250")

    def test_explicit_batches_spend_global_earliest_expiry_in_both_directions(self):
        for trial_end, expected_subscription, expected_trial in (
            ("2026-11-20T12:00:00+08:00", "80.250", "30.000"),
            ("2026-11-05T12:00:00+08:00", "92.250", "18.000"),
        ):
            with self.subTest(trial_end=trial_end):
                platform = self.platform()
                platform.session["points"].update(available="122.250", subscriptionAvailable="92.250", trialAvailable="30.000",
                    cycles=[{"id": "trial", "source": "trial_gift", "available": "30.000", "expiresAt": trial_end}])
                self.buy(platform)
                with patch("app.subscription._now_text", return_value="2026-11-01T12:00:00+08:00"):
                    platform.spend("svc.cover_image", 2, ref_id="T-global")
                trial, old, new = platform.session["points"]["cycles"]
                self.assertEqual(old["available"], expected_subscription)
                self.assertEqual(trial["available"], expected_trial)
                self.assertEqual(new["available"], "1000.000")
                self.assertEqual(platform.session["points"]["available"], "1110.250")

    def test_summary_trial_with_known_expiry_joins_global_ordering(self):
        platform = self.platform()
        platform.session["points"].update(available="122.250", subscriptionAvailable="92.250", trialAvailable="30.000",
            cycles=[{"id": "trial-metadata", "source": "trial_gift", "expiresAt": "2026-11-20T12:00:00+08:00"}])
        self.buy(platform)
        with patch("app.subscription._now_text", return_value="2026-11-01T12:00:00+08:00"):
            platform.spend("svc.cover_image", 2, ref_id="T-dated-summary")
            platform.refresh_batches()
        self.assertEqual(platform.session["points"]["trialAvailable"], "30.000")
        self.assertEqual(platform.session["points"]["subscriptionAvailable"], "1080.250")
        self.assertEqual(len([c for c in platform.session["points"]["cycles"]
                             if c.get("id") == "legacy-trial-summary"]), 1)

    def test_read_normalizes_status_and_naive_dates_and_spends_stably(self):
        platform = self.platform()
        platform.session["points"]["cycles"] = [
            {"id": batch_id, "source": source, "available": "6.000",
             "expiresAt": "2026-11-10T12:00:00", **created}
            for batch_id, source, created in (
                ("c", "trial_gift", {"startedAt": "2026-09-01T12:00:00",
                                      "createdAt": "2026-10-02T12:00:00"}),
                ("b", "subscription", {"createdAt": "2026-10-01T04:00:00Z"}),
                ("a", "subscription", {"startedAt": "2026-10-01T12:00:00"}),
            )]
        with patch("app.subscription._now_text", return_value="2026-11-01T12:00:00+08:00"):
            platform = MockPlatform.from_state({"mock": platform.dump()})
            self.assertTrue(platform.seeded)
            for batch in platform.session["points"]["cycles"]:
                self.assertEqual(batch["status"], "active")
                self.assertEqual(batch["expiresAt"], "2026-11-10T12:00:00+08:00")
            platform.spend("svc.cover_image", 1, ref_id="T-tie")
            self.assertEqual([c["available"] for c in platform.session["points"]["cycles"]],
                             ["6.000", "6.000", "0.000"])
            platform.spend("svc.cover_image", 1, ref_id="T-next")
            self.assertEqual([c["available"] for c in platform.session["points"]["cycles"]],
                             ["6.000", "0.000", "0.000"])
        with patch("app.subscription._now_text", return_value="2026-11-10T04:00:00Z"):
            platform.refresh_batches()
            self.assertEqual(platform.session["points"]["available"], "0.000")

    def test_seed_remains_historical_after_its_expiry(self):
        with patch("app.subscription._now_text", return_value="2026-10-31T12:00:00+08:00"):
            platform = MockPlatform({}, [], [])
            platform.start_session("13800008000", registered=True)
            self.assertEqual(platform.session["points"]["available"], "0.000")
            self.assertEqual(platform.session["subscription"]["status"], "expired")
            self.assertEqual(platform.ledger[0]["type"], "expire")
            self.assertEqual(platform.ledger[0]["pointsChange"], "-682.500")
            seeded = {entry["id"]: entry for entry in platform.ledger[1:]}
            for original in MOCK_SEED_LEDGER:
                for key, value in original.items():
                    self.assertEqual(seeded[original["id"]][key], value)
            reloaded = MockPlatform.from_state({"mock": platform.dump()})
            self.assertEqual(len(reloaded.ledger), len(MOCK_SEED_LEDGER) + 1)

    def test_same_second_purchases_keep_current_cycle_mapping(self):
        platform = self.platform()
        self.buy(platform)
        self.buy(platform)
        self.assertEqual(platform.session["points"]["available"], "2092.250")
        self.assertEqual(platform.subscription_view()["expiringPoints"], "1000.000")

    def test_natural_month_end_and_year_rollover(self):
        for start, end in (("2028-01-31", "2028-02-29"), ("2026-12-31", "2027-01-31")):
            with self.subTest(start=start):
                platform = self.platform(available="0.000")
                self.buy(platform, start + "T12:00:00+08:00")
                self.assertEqual(platform.session["subscription"]["currentPeriodEnd"], end + "T12:00:00+08:00")

    def test_live_current_cycle_available_is_not_all_batches(self):
        view = {"cycle": {"id": "new", "available": "1000.000"}}
        balance = {"subscriptionAvailable": "1092.250", "cycles": [{"id": "new", "available": "1000.000"}]}
        self.assertEqual(_live_subscription_view(view, balance)["expiringPoints"], "1000.000")
        view["cycle"].pop("available")
        self.assertEqual(_live_subscription_view(view, balance)["expiringPoints"], "1000.000")
        self.assertIsNone(_live_subscription_view(view, {"subscriptionAvailable": "1092.250"})["expiringPoints"])


class LiveModeTest(unittest.TestCase):
    """真实通路：本地不能算余额，也不能绕过渠道直接开通。"""

    def setUp(self) -> None:
        self._directory = TemporaryDirectory()
        self.workspace = Path(self._directory.name)

    def tearDown(self) -> None:
        self._directory.cleanup()

    def test_live_mode_does_not_touch_local_ledger(self):
        service = _service(self.workspace, workbench_platform_mode="live")
        with self.assertRaises(SubscriptionError) as ctx:
            run(service.balance())
        self.assertEqual(ctx.exception.code, "unauthorized")
        # live 模式下购买必须走平台下单，工作台不缓存余额、也不自行开通。
        store = SubscriptionStore(self.workspace)
        store.save({"session": {"accessToken": "t", "phone": "138****8000"}})
        live = SubscriptionService(SubscriptionStore(self.workspace),
                                   replace(AppSettings(), workbench_platform_mode="live"),
                                   http_client=_StubClient([_StubResponse(401, {
                                       "ok": False, "error": {"code": "unauthorized", "message": "登录已失效"},
                                       "requestId": "req-test",
                                   })]))
        with self.assertRaises(SubscriptionError) as ctx:
            run(live.purchase("basic", idempotency_key="wb-order-test"))
        self.assertEqual(ctx.exception.code, "unauthorized")
        self.assertEqual(store.load().get("mock"), None, "真实通路不能写本地模拟账本")

    def test_store_is_written_owner_only(self):
        service = _service(self.workspace)
        run(service.login("13800008000", MOCK_CODE))
        mode = SubscriptionStore(self.workspace).path.stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)


class _StubResponse:
    def __init__(self, status_code: int, payload: object):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class _StubClient:
    """按顺序返回预置响应；用来验证平台返回结构被收敛成界面字段。"""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls: "list[tuple[str, str, dict]]" = []

    async def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if not self._responses:
            raise AssertionError("没有预置更多响应：%s %s" % (method, url))
        return self._responses.pop(0)


def _ok(data):
    return _StubResponse(200, {"ok": True, "data": data})


class LiveShapeAlignmentTest(unittest.TestCase):
    """平台 /workbench/v1 的字段与工作台界面字段不同名：这里锁定收敛结果。"""

    def setUp(self) -> None:
        self._directory = TemporaryDirectory()
        self.workspace = Path(self._directory.name)


class SessionRenewalTest(unittest.TestCase):
    """访问凭证 2 小时过期：应当静默续期，而不是让界面显示已登录、调用却处处报未登录。"""

    def setUp(self) -> None:
        self._directory = TemporaryDirectory()
        self.workspace = Path(self._directory.name)

    def tearDown(self) -> None:
        self._directory.cleanup()

    def _live(self, responses, *, refresh_token: str = "wbr_old"):
        store = SubscriptionStore(self.workspace)
        store.save({"session": {"accessToken": "wbs_expired", "refreshToken": refresh_token,
                                  "phone": "136****2887"}})
        client = _StubClient(responses)
        service = SubscriptionService(store, replace(AppSettings(), workbench_platform_mode="live"),
                                      http_client=client)
        return service, client, store

    def test_expired_access_token_is_renewed_and_the_call_retried(self):
        service, client, store = self._live([
            _StubResponse(401, {"ok": False, "error": {"code": "unauthorized",
                                                     "message": "登录状态已过期，请使用 refreshToken 续期或重新登录。"}}),
            _ok({"accessToken": "wbs_new", "refreshToken": "wbr_new",
                 "accessExpiresAt": "2026-09-28T10:00:00+08:00",
                 "refreshExpiresAt": "2026-10-28T08:00:00+08:00", "sessionId": "S-1"}),
            _ok({"available": "682.500", "frozen": "12.000"}),
        ])
        view = run(service.balance())
        self.assertEqual(view["available"], "682.500")
        paths = [url.split("/workbench/v1")[-1] for _method, url, _kw in client.calls]
        self.assertEqual(paths, ["/points", "/auth/refresh", "/points"])
        session = store.load()["session"]
        self.assertEqual(session["accessToken"], "wbs_new")
        self.assertEqual(session["refreshToken"], "wbr_new", "续期会轮换 refreshToken，必须落盘")
        self.assertEqual(session["phone"], "136****2887")

    def test_rejected_refresh_clears_the_local_session(self):
        """续期凭证也失效时如实回到未登录，不再让左上角挂着一个用不了的手机号。"""
        service, _client, store = self._live([
            _StubResponse(401, {"ok": False, "error": {"code": "unauthorized", "message": "登录状态已过期"}}),
            _StubResponse(401, {"ok": False, "error": {"code": "session_revoked", "message": "会话已撤销"}}),
        ])
        with self.assertRaises(SubscriptionError) as ctx:
            run(service.balance())
        self.assertEqual(ctx.exception.code, "unauthorized")
        self.assertFalse(service.session_view()["loggedIn"])
        self.assertEqual(store.load(), {})

    def test_transient_failure_does_not_log_the_user_out(self):
        """平台暂时不可达/限流不是凭证失效：保留会话，把真实原因抛给调用方。"""
        service, _client, store = self._live([
            _StubResponse(401, {"ok": False, "error": {"code": "unauthorized", "message": "登录状态已过期"}}),
            _StubResponse(503, {"ok": False, "error": {"code": "upstream_unavailable", "message": "平台不可用"}}),
        ])
        with self.assertRaises(SubscriptionError) as ctx:
            run(service.balance())
        self.assertEqual(ctx.exception.code, "upstream_unavailable")
        self.assertTrue(service.session_view()["loggedIn"], "网络抖动不该把用户登出")

    def test_request_without_a_refresh_token_clears_the_session(self):
        service, client, store = self._live([
            _StubResponse(401, {"ok": False, "error": {"code": "unauthorized", "message": "登录状态已过期"}}),
        ], refresh_token="")
        with self.assertRaises(SubscriptionError) as ctx:
            run(service.balance())
        self.assertEqual(ctx.exception.code, "unauthorized")
        self.assertFalse(service.session_view()["loggedIn"])
        self.assertEqual(len(client.calls), 1, "没有续期凭证时不应再打平台")

    def test_a_token_already_renewed_elsewhere_is_reused(self):
        """并发请求里第一个已经续期：其余请求直接复用新凭证，不再轮换一次。"""
        service, client, store = self._live([])
        store.save({"session": {"accessToken": "wbs_new", "refreshToken": "wbr_new",
                                  "phone": "136****2887"}})
        self.assertEqual(run(service._refresh_access_token("wbs_expired")), "wbs_new")
        self.assertEqual(client.calls, [], "已有新凭证时不该再打平台")


class LiveShapeAlignmentTest(unittest.TestCase):
    """平台 /workbench/v1 的字段与工作台界面字段不同名：这里锁定收敛结果。"""

    def setUp(self) -> None:
        invalidate_subscription_cache()
        self._directory = TemporaryDirectory()
        self.workspace = Path(self._directory.name)

    def tearDown(self) -> None:
        self._directory.cleanup()

    def _live(self, responses):
        store = SubscriptionStore(self.workspace)
        store.save({"session": {"accessToken": "wbs_test", "phone": "138****8000"}})
        client = _StubClient(responses)
        service = SubscriptionService(store, replace(AppSettings(), workbench_platform_mode="live"),
                                      http_client=client)
        return service, client

    def test_plans_are_reshaped_for_the_account_cards(self):
        service, client = self._live([_ok({"currency": "CNY", "items": [{
            "code": "pro", "name": "专业版", "amountFen": 9900, "amountText": "99.00",
            "points": "990.000", "periodType": "natural_month", "benefits": ["全部功能"],
            "version": 3, "status": "on", "statusLabel": "已上架",
        }]})])
        view = run(service.plans())
        self.assertEqual(view["items"][0]["planId"], "pro")
        self.assertEqual(view["items"][0]["priceText"], "99.00")
        self.assertEqual(view["items"][0]["priceCents"], 9900)
        self.assertEqual(view["items"][0]["status"], "on_sale")
        self.assertEqual(view["items"][0]["entitlements"], ["全部功能"])

    def test_live_plans_without_session_returns_empty_without_calling_platform(self):
        """平台对 /plans 同样要求会话凭证：未登录时不能匿名请求，否则整页 401。"""
        client = _StubClient([])
        service = SubscriptionService(
            SubscriptionStore(self.workspace),
            replace(AppSettings(), workbench_platform_mode="live"),
            http_client=client,
        )
        view = run(service.plans())
        self.assertEqual(view["items"], [])
        self.assertEqual(client.calls, [])

    def test_points_and_entries_are_reshaped_for_the_ledger_table(self):
        service, _client = self._live([
            _ok({"items": [{
                "id": "PE-1", "kind": "settle", "kindLabel": "结算", "availableDelta": "-0.200",
                "frozenDelta": "0.000", "availableAfter": "682.500", "frozenAfter": "12.000",
                "cycleId": "C-1", "taskId": "T-1", "refType": "task", "refId": "T-1023",
                "note": None, "createdAt": "2026-09-27T16:05:00+08:00",
            }]}),
        ])
        ledger = run(service.ledger())
        self.assertEqual(ledger["items"][0]["type"], "settle")
        self.assertEqual(ledger["items"][0]["pointsChange"], "-0.200")
        self.assertEqual(ledger["items"][0]["business"], "任务消费")
        self.assertEqual(ledger["items"][0]["refId"], "T-1023")

    def test_revoke_entries_and_order_status_use_the_ui_vocabulary(self):
        service, _client = self._live([
            _ok({"items": [{
                "id": "PE-2", "kind": "revoke", "kindLabel": "退款撤销", "availableDelta": "-990.000",
                "frozenDelta": "0.000", "refType": "order", "refId": "WB1", "createdAt": "2026-09-27T17:00:00+08:00",
            }]}),
        ])
        ledger = run(service.ledger())
        self.assertEqual(ledger["items"][0]["type"], "refund_revoke")
        self.assertEqual(ledger["items"][0]["business"], "套餐订阅")

        service, _client = self._live([_ok({"items": [{
            "orderId": "WB1", "planCode": "basic", "planName": "基础版", "amountFen": 6990,
            "points": "699.000", "status": "granted", "payChannel": "wechat",
            "createdAt": "2026-09-27T15:30:00+08:00", "paidAt": "2026-09-27T15:30:12+08:00",
        }]})])
        orders = run(service.orders())
        self.assertEqual(orders["items"][0]["status"], "granted")
        self.assertEqual(orders["items"][0]["priceText"], "69.90")
        self.assertEqual(orders["items"][0]["planId"], "basic")

    def _live_ledger(self, items, total=None):
        payload = {"items": items, "page": 1, "pageSize": 100,
                   "total": len(items) if total is None else total}
        return self._live([_ok(payload)])

    def test_ledger_snapshot_reused_across_pages_and_filters(self):
        service, client = self._live_ledger([])
        run(service.ledger())
        run(service.ledger(page=2))
        run(service.ledger(entry_type="consumed"))
        self.assertEqual(len(client.calls), 1)

    def test_ledger_snapshot_refresh_and_expiry(self):
        service, client = self._live([_ok({"items": [], "total": 0}) for _ in range(3)])
        run(service.ledger())
        run(service.ledger(refresh=True))
        self.assertEqual(len(client.calls), 2)
        with patch("app.subscription.time.monotonic", return_value=10**12):
            run(service.ledger())
        self.assertEqual(len(client.calls), 3)

    def test_ledger_snapshot_invalidation_and_session_isolation(self):
        service, client = self._live([_ok({"items": [], "total": 0}) for _ in range(3)])
        run(service.ledger())
        invalidate_subscription_cache(service.token())
        run(service.ledger())
        service._store.save({"session": {"accessToken": "another-user", "phone": "139****0000"}})
        run(service.ledger())
        self.assertEqual(len(client.calls), 3)

    def test_concurrent_pages_share_one_snapshot(self):
        service, client = self._live_ledger([])
        async def scenario():
            original = service._live_ledger_entries
            async def delayed():
                await asyncio.sleep(0.01)
                return await original()
            with patch.object(service, "_live_ledger_entries", delayed):
                await asyncio.gather(service.ledger(), service.ledger(page=2), service.ledger(entry_type="frozen"))
        run(scenario())
        self.assertEqual(len(client.calls), 1)

    @staticmethod
    def _task_entry(kind, ref_id, *, available, frozen, note, created):
        return {"id": "PE-%s-%s" % (kind, ref_id), "kind": kind, "kindLabel": kind,
                "availableDelta": available, "frozenDelta": frozen,
                "refType": "task", "refId": ref_id, "note": note, "createdAt": created}

    def test_live_ledger_merges_a_task_into_one_settled_row(self):
        """冻结 + 结算 = 一行；金额与时间取结算那条，业务名取任务名而不是「工作台任务结算」。"""
        service, _client = self._live_ledger([
            self._task_entry("settle", "T-1538", available="0.000", frozen="-1.400",
                             note="工作台任务结算", created="2026-09-27T22:11:30+08:00"),
            self._task_entry("freeze", "T-1538", available="-1.400", frozen="1.400",
                             note="任务预冻结 · 关键词视频搜索", created="2026-09-27T22:11:00+08:00"),
            {"id": "PE-G", "kind": "grant", "kindLabel": "发放", "availableDelta": "990.000",
             "frozenDelta": "0.000", "refType": "order", "refId": "WB1",
             "note": "专业版周期发放", "createdAt": "2026-09-27T15:30:00+08:00"},
        ])
        page = run(service.ledger())
        self.assertEqual(page["total"], 2, "冻结与结算合并后只剩任务行和发放行")
        self.assertFalse(page["truncated"])
        row = page["items"][0]
        self.assertEqual(row["refId"], "T-1538")
        self.assertEqual(row["type"], "settle")
        self.assertEqual(row["pointsChange"], "-1.400")
        self.assertEqual(row["business"], "关键词视频搜索")
        self.assertEqual(row["createdAt"], "2026-09-27T22:11:30+08:00")
        self.assertEqual(page["items"][1]["business"], "专业版周期发放")

    def test_live_ledger_keeps_a_task_that_is_only_frozen(self):
        service, _client = self._live_ledger([
            self._task_entry("freeze", "T-1537", available="-1.400", frozen="1.400",
                             note="任务预冻结 · 关键词视频搜索", created="2026-09-27T22:11:00+08:00"),
        ])
        row = run(service.ledger())["items"][0]
        self.assertEqual(row["type"], "freeze")
        self.assertEqual(row["pointsChange"], "-1.400")
        self.assertEqual(row["business"], "关键词视频搜索")

    def test_live_ledger_marks_a_released_task_as_refunded(self):
        """任务失败全额解冻：结果显示已退还，金额是退回的可用积分。"""
        service, _client = self._live_ledger([
            self._task_entry("release", "T-2001", available="1.400", frozen="-1.400",
                             note="任务结束全额解冻", created="2026-09-27T22:20:00+08:00"),
            self._task_entry("freeze", "T-2001", available="-1.400", frozen="1.400",
                             note="任务预冻结 · 关键词视频搜索", created="2026-09-27T22:19:00+08:00"),
        ])
        row = run(service.ledger())["items"][0]
        self.assertEqual(row["type"], "release")
        self.assertEqual(row["pointsChange"], "1.400")
        self.assertEqual(row["business"], "关键词视频搜索")

    def test_live_ledger_marks_an_old_cycle_release_as_expired(self):
        """旧周期释放的额度是失效而不是退回可用，不能谎称已退还。"""
        service, _client = self._live_ledger([
            self._task_entry("expire", "T-2002", available="0.000", frozen="-1.400",
                             note="旧周期释放余量失效", created="2026-09-27T22:25:00+08:00"),
            self._task_entry("freeze", "T-2002", available="-1.400", frozen="1.400",
                             note="任务预冻结 · 关键词视频搜索", created="2026-09-27T22:24:00+08:00"),
        ])
        row = run(service.ledger())["items"][0]
        self.assertEqual(row["type"], "expire")
        self.assertEqual(row["pointsChange"], "-1.400")

    def test_live_ledger_merges_pairs_split_across_platform_pages(self):
        """冻结与结算可能落在不同页；先取全再合并，否则同一任务还是会出现两行。"""
        fillers = [{"id": "PE-N%d" % index, "kind": "grant", "kindLabel": "发放",
                    "availableDelta": "1.000", "frozenDelta": "0.000",
                    "refType": "order", "refId": "WB-%d" % index, "note": "周期发放",
                    "createdAt": "2026-09-01T10:00:00+08:00"} for index in range(248)]
        first_page = [self._task_entry("settle", "T-A", available="0.000", frozen="-1.400",
                                       note="工作台任务结算", created="2026-09-27T22:11:30+08:00")] + fillers[:99]
        second_page = [self._task_entry("freeze", "T-A", available="-1.400", frozen="1.400",
                                        note="任务预冻结 · 关键词视频搜索", created="2026-09-27T22:11:00+08:00")] + fillers[99:198]
        third_page = fillers[198:]
        service, client = self._live([
            _ok({"items": first_page, "page": 1, "pageSize": 100, "total": 250}),
            _ok({"items": second_page, "page": 2, "pageSize": 100, "total": 250}),
            _ok({"items": third_page, "page": 3, "pageSize": 100, "total": 250}),
        ])
        page = run(service.ledger(page_size=100))
        self.assertFalse(page["truncated"])
        self.assertEqual(page["total"], 249, "250 条流水里有两条属于同一个任务")
        self.assertEqual([call[2]["params"]["page"] for call in client.calls], [1, 2, 3])
        merged = [item for item in page["items"] if item["refId"] == "T-A"]
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["type"], "settle")

    def test_live_ledger_reports_truncation_past_the_page_cap(self):
        """流水超过 20 页上限时如实返回 truncated，不假装列表是完整的。"""
        responses = []
        for number in range(1, 21):
            items = [{"id": "PE-%d-%d" % (number, index), "kind": "grant", "kindLabel": "发放",
                      "availableDelta": "1.000", "frozenDelta": "0.000", "refType": "order",
                      "refId": "WB-%d-%d" % (number, index), "note": "周期发放",
                      "createdAt": "2026-09-01T10:00:00+08:00"} for index in range(100)]
            responses.append(_ok({"items": items, "page": number, "pageSize": 100, "total": 2100}))
        service, client = self._live(responses)
        page = run(service.ledger())
        self.assertTrue(page["truncated"])
        self.assertEqual(len(client.calls), 20, "最多取 20 页")

    def test_subscription_view_carries_the_period_summary(self):
        service, _client = self._live([
            _ok({"status": "active", "statusLabel": "生效中", "daysLeft": 30,
                 "plan": {"code": "pro", "name": "专业版", "version": 1},
                 "cycle": {"id": "C-1", "status": "active", "planCode": "pro", "planName": "专业版",
                           "startedAt": "2026-09-27T15:30:00+08:00", "expiresAt": "2026-10-27T15:30:00+08:00",
                           "granted": "990.000", "used": "0.000", "expired": "0.000",
                           "available": "990.000", "frozen": "0.000"},
                 "orderId": "WB1"}),
            _ok({"available": "682.500", "frozen": "12.000"}),
        ])
        view = run(service.subscription())
        self.assertEqual(view["planId"], "pro")
        self.assertEqual(view["planName"], "专业版")
        self.assertEqual(view["periodPoints"], "990.000")
        self.assertEqual(view["currentPeriodEnd"], "2026-10-27T15:30:00+08:00")
        self.assertEqual(view["expiringPoints"], "990.000")

    def test_sms_and_login_follow_the_platform_paths(self):
        service, client = self._live([
            _ok({"sent": True, "expiresIn": 300, "cooldown": 60, "mock": True, "mockCode": "654321"}),
            _ok({"created": True, "accessToken": "wbs_new", "refreshToken": "wbr_new",
                 "user": {"maskedPhone": "138****8000"}}),
        ])
        sent = run(service.send_code("13800008000"))
        self.assertEqual(sent["demoCode"], "654321")
        self.assertEqual(sent["retryAfterSeconds"], 60)
        logged = run(service.login("13800008000", "654321"))
        self.assertTrue(logged["registered"])
        self.assertTrue(service.session_view()["loggedIn"])
        paths = [url.split("/workbench/v1")[-1] for _method, url, _kw in client.calls]
        self.assertEqual(paths, ["/auth/sms/send", "/auth/login"])

    def test_paid_capabilities_require_live_mode(self):
        mock = _service(self.workspace)
        with self.assertRaises(SubscriptionError) as ctx:
            mock.business_client()
        self.assertEqual(ctx.exception.code, "platform_mode_required")

        live = _service(self.workspace, workbench_platform_mode="live")
        with self.assertRaises(SubscriptionError) as ctx:
            live.business_client()
        self.assertEqual(ctx.exception.code, "unauthorized")


class SubscriptionEndpointTest(unittest.TestCase):
    """HTTP 层：路由只做转发，错误码与中文文案按契约收敛，不泄漏平台原文。"""

    def setUp(self) -> None:
        clock = patch("app.subscription._now_text", return_value="2026-10-01T12:00:00+08:00")
        clock.start()
        self.addCleanup(clock.stop)
        self._directory = TemporaryDirectory()
        root = Path(self._directory.name)
        self.store = WorkspaceStore(root / "workspace", root / "downloads")
        self.settings = AppSettings(workbench_platform_mode="mock")
        SubscriptionStore(root / "workspace").clear()
        self.client = TestClient(app)
        self._patcher = patch("app.main.load_settings", lambda *a, **k: self.settings)
        self._store_patcher = patch("app.main.subscription_store", SubscriptionStore(root / "workspace"))
        self._patcher.start()
        self._store_patcher.start()

    def tearDown(self) -> None:
        self._store_patcher.stop()
        self._patcher.stop()
        self._directory.cleanup()

    def test_session_starts_logged_out(self):
        response = self.client.get("/api/subscription/session")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertFalse(body["loggedIn"])
        self.assertEqual(body["mode"], "mock")
        # 不返回任何凭证原文。
        self.assertNotIn("accessToken", response.text)

    def test_overview_before_login_returns_plans_only(self):
        body = self.client.get("/api/subscription/overview").json()
        self.assertFalse(body["loggedIn"])
        self.assertEqual([item["priceText"] for item in body["plans"]["items"]],
                         ["69.90", "99.00", "199.00"])

    def test_login_then_overview_returns_subscription_and_points(self):
        self.client.post("/api/subscription/sms-code", json={"phone": "13800008000"})
        login = self.client.post("/api/subscription/login", json={"phone": "13800008000", "code": MOCK_CODE})
        self.assertEqual(login.status_code, 200)
        body = self.client.get("/api/subscription/overview").json()
        self.assertTrue(body["loggedIn"])
        self.assertEqual(body["points"]["available"], "682.500")
        self.assertEqual(body["points"]["frozen"], "12.000")
        self.assertEqual(body["subscription"]["planName"], "专业版")
        self.assertFalse(body["subscription"]["autoRenew"])

    def test_insufficient_points_response_carries_subscribe_hint(self):
        self.client.post("/api/subscription/login", json={"phone": "13800008000", "code": MOCK_CODE})
        response = self.client.post("/api/subscription/spend",
                                    json={"specId": "svc.cover_image", "units": 200})
        self.assertEqual(response.status_code, 402)
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "insufficient_points")
        self.assertTrue(detail["needsSubscription"])
        self.assertEqual(detail["details"]["availablePoints"], "682.500")

    def test_spend_and_ledger_round_trip(self):
        self.client.post("/api/subscription/login", json={"phone": "13800008000", "code": MOCK_CODE})
        spent = self.client.post("/api/subscription/spend",
                                 json={"specId": "svc.cover_image", "units": 2, "refId": "T-2001"})
        self.assertEqual(spent.json()["chargedPoints"], "12.000")
        page = self.client.get("/api/subscription/ledger").json()
        self.assertEqual(page["items"][0]["refId"], "T-2001")
        self.assertEqual(page["items"][0]["pointsChange"], "-12.000")

    def test_orders_endpoint_paginates(self):
        self.client.post("/api/subscription/login", json={"phone": "13800008000", "code": MOCK_CODE})
        self.client.post("/api/subscription/purchase", json={"planId": "basic"})
        page = self.client.get("/api/subscription/orders").json()
        # 初始演示数据里已有一笔已支付订单。
        self.assertEqual(page["total"], 2)
        order_id = page["items"][0]["orderId"]
        detail = self.client.get("/api/subscription/orders/" + order_id).json()
        self.assertEqual(detail["priceText"], "69.90")
        self.assertEqual(detail["points"], "699.000")

    def test_missing_order_returns_404_with_public_message(self):
        self.client.post("/api/subscription/login", json={"phone": "13800008000", "code": MOCK_CODE})
        response = self.client.get("/api/subscription/orders/WB-MISSING")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"]["code"], "content_unavailable")

    def test_logout_clears_session(self):
        self.client.post("/api/subscription/login", json={"phone": "13800008000", "code": MOCK_CODE})
        self.client.post("/api/subscription/logout")
        self.assertFalse(self.client.get("/api/subscription/session").json()["loggedIn"])

    def test_ledger_requires_login(self):
        response = self.client.get("/api/subscription/ledger")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["detail"]["code"], "unauthorized")


if __name__ == "__main__":
    unittest.main()
