"""Radar totals are derived from attributed settlements, never global estimates."""
import asyncio
import tempfile
import unittest
from pathlib import Path

from app.radar import RadarStore


def entry(ident, account="a", amount="1.400", kind="settle", source="radar"):
    return {"id": str(ident), "kind": kind, "taskId": "task-" + str(ident),
            "availableDelta": "0", "frozenDelta": "-" + amount,
            "createdAt": "2026-10-07T00:00:00+00:00",
            "businessContext": {"source": source, "accountId": account}}


class ReaderService:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.session = "session-a"
        self.owner = "user-a"
        self.calls = []
        self.fail_page = None
        self.gate = None

    def ledger_session_key(self):
        return self.session

    async def point_history_reader(self):
        session, owner = self.session, self.owner
        async def page(number):
            self.calls.append(number)
            if self.gate:
                await self.gate.wait()
            if self.session != session or self.fail_page == number:
                raise RuntimeError("unavailable")
            return {"items": self.rows[(number-1)*100:number*100], "total": len(self.rows)}
        return owner, page


class RadarLegacyIsolationTests(unittest.TestCase):
    def test_overview_never_exposes_global_charges(self):
        with tempfile.TemporaryDirectory() as directory:
            store = RadarStore(Path(directory))
            store.record_charge("115.92")
            self.assertIsNone(store.overview("new-account")["usage"]["chargedTotalPoints"])


class RadarBillingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.radar_billing import RadarBillingCache
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = RadarBillingCache(Path(self.tmp.name))

    async def test_account_scope_ai_refund_and_unattributed(self):
        refund = entry("refund", amount="0", kind="adjust")
        refund["availableDelta"] = "0.200"
        rows = [entry("search"), entry("ai", amount="2.001"), entry("b", "b"),
                entry("monitor", source="monitor"), entry("freeze", kind="freeze"),
                entry("release", kind="release"), entry("unknown", account=""), refund]
        service = ReaderService(rows)
        await self.cache.sync(service)
        self.assertEqual(self.cache.view(service, "a")["chargedTotalPoints"], "3.201")
        self.assertEqual(self.cache.view(service, "b")["chargedTotalPoints"], "1.400")
        self.assertEqual(self.cache.view(service, "new")["chargedTotalPoints"], "0.000")
        report = self.cache.report(service)
        self.assertEqual(report["unattributedPoints"], "1.400")
        self.assertEqual(len(report["unattributedEntries"]), 1)

    async def test_full_history_beyond_twenty_pages_and_incremental_dedup(self):
        service = ReaderService([entry(i, amount="0.001") for i in range(2104, 0, -1)])
        await self.cache.sync(service)
        self.assertEqual(self.cache.view(service, "a")["chargedTotalPoints"], "2.104")
        self.assertIn(22, service.calls)
        service.calls.clear()
        service.rows.insert(0, entry("new", amount="0.100"))
        await self.cache.sync(service)
        await self.cache.sync(service)
        self.assertEqual(self.cache.view(service, "a")["chargedTotalPoints"], "2.204")
        self.assertNotIn(2, service.calls)

    async def test_partial_failure_does_not_publish_partial_total(self):
        service = ReaderService([entry(i) for i in range(101)])
        service.fail_page = 2
        await self.cache.sync(service)
        self.assertIsNone(self.cache.view(service, "a")["chargedTotalPoints"])
        self.assertEqual(self.cache.view(service, "a")["syncStatus"], "error")
        service.fail_page = None
        await self.cache.sync(service)
        service.rows = [entry("new" + str(i)) for i in range(101)] + service.rows
        service.fail_page = 2
        await self.cache.sync(service)
        self.assertEqual(self.cache.view(service, "a")["chargedTotalPoints"], "141.400")
        self.assertEqual(self.cache.view(service, "a")["syncStatus"], "error")

    async def test_switch_service_user_during_sync_never_reuses_old_total(self):
        service = ReaderService([entry("a")])
        await self.cache.sync(service)
        service.gate = asyncio.Event()
        job = asyncio.create_task(self.cache.sync(service))
        await asyncio.sleep(0)
        service.session, service.owner = "session-b", "user-b"
        service.rows = []
        self.assertIsNone(self.cache.view(service, "a")["chargedTotalPoints"])
        service.gate.set()
        await job
        await self.cache.sync(service)
        self.assertEqual(self.cache.view(service, "a")["chargedTotalPoints"], "0.000")

    async def test_concurrent_sync_coalesces_and_cache_survives_restart(self):
        service = ReaderService([entry("a")])
        service.gate = asyncio.Event()
        jobs = [asyncio.create_task(self.cache.sync(service)) for _ in range(4)]
        await asyncio.sleep(0)
        service.gate.set()
        await asyncio.gather(*jobs)
        self.assertEqual(service.calls.count(1), 2)  # page plus stable-head verification
        from app.radar_billing import RadarBillingCache
        cache = RadarBillingCache(Path(self.tmp.name))
        service.fail_page = 1
        await cache.sync(service)
        self.assertEqual(cache.view(service, "a")["chargedTotalPoints"], "1.400")

    async def test_bad_settlement_keeps_previous_verified_total(self):
        service = ReaderService([entry("valid")])
        await self.cache.sync(service)
        service.rows.insert(0, entry("invalid", amount="NaN"))
        await self.cache.sync(service)
        self.assertEqual(self.cache.view(service, "a")["chargedTotalPoints"], "1.400")
        self.assertEqual(self.cache.view(service, "a")["syncStatus"], "error")

    async def test_incremental_page_gap_is_not_published_as_complete(self):
        service = ReaderService([entry("old")])
        await self.cache.sync(service)
        original = service.point_history_reader
        async def incomplete_reader():
            owner, read = await original()
            async def page(number):
                return {"items": [entry("new"), entry("old")], "total": 3}
            return owner, page
        service.point_history_reader = incomplete_reader
        await self.cache.sync(service)
        self.assertEqual(self.cache.view(service, "a")["chargedTotalPoints"], "1.400")
        self.assertEqual(self.cache.view(service, "a")["syncStatus"], "error")

    async def test_head_movement_during_scan_restarts_without_double_count(self):
        service = ReaderService([entry(i, amount="0.001") for i in range(105)])
        reader = service.point_history_reader
        async def shifting_reader():
            owner, read = await reader()
            changed = False
            async def page(number):
                nonlocal changed
                result = await read(number)
                if number == 2 and not changed:
                    service.rows.insert(0, entry("new", amount="0.100"))
                    changed = True
                return result
            return owner, page
        service.point_history_reader = shifting_reader
        await self.cache.sync(service)
        self.assertEqual(self.cache.view(service, "a")["chargedTotalPoints"], "0.205")

    async def test_overview_uses_settlements_even_after_keyword_deletion(self):
        from unittest.mock import patch
        import app.main as main
        service = ReaderService([entry("a", amount="2.001"), entry("b", "b")])
        store = RadarStore(Path(self.tmp.name))
        store.record_charge("115.92")
        keyword = store.add_keyword("a", "same keyword")
        store.add_keyword("b", "same keyword")
        await self.cache.sync(service)
        store.remove_keyword(keyword["id"])
        with patch.object(main, "radar_store", store), patch.object(main, "radar_billing", self.cache), \
             patch.object(main, "_subscription_service", return_value=service):
            a = await main._radar_account_overview("a")
            b = await main._radar_account_overview("b")
        self.assertEqual(a["usage"]["chargedTotalPoints"], "2.001")
        self.assertEqual(b["usage"]["chargedTotalPoints"], "1.400")
        self.assertEqual(a["keywordCount"], 0)

    async def test_unknown_source_is_not_assigned_even_with_matching_account_id(self):
        service = ReaderService([entry("old", source="")])
        await self.cache.sync(service)
        self.assertEqual(self.cache.view(service, "a")["chargedTotalPoints"], "0.000")
        self.assertEqual(self.cache.report(service)["unattributedPoints"], "1.400")


class LedgerReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_reader_is_get_only_and_rejects_session_switch(self):
        import httpx
        from dataclasses import replace
        from app.settings import AppSettings
        from app.subscription import SubscriptionService, SubscriptionStore, SubscriptionError
        with tempfile.TemporaryDirectory() as directory:
            store = SubscriptionStore(Path(directory))
            store.save({"session": {"accessToken": "test-user-a"}})
            paths = []
            def handle(request):
                self.assertEqual(request.method, "GET")
                paths.append(request.url.path)
                data = {"user": {"id": "user-a"}} if request.url.path.endswith("/auth/me") else {"items": [], "total": 0}
                return httpx.Response(200, json={"ok": True, "data": data})
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
                service = SubscriptionService(store, replace(AppSettings(), workbench_platform_mode="live",
                    workbench_api_base_url="https://billing.invalid"), http_client=http)
                owner, read = await service.point_history_reader()
                self.assertNotIn("test-user-a", owner)
                self.assertEqual((await read(21))["total"], 0)
                store.save({"session": {"accessToken": "test-user-b"}})
                with self.assertRaises(SubscriptionError):
                    await read(22)
                self.assertEqual(len(paths), 2)

    async def test_identity_switch_while_me_returns_is_rejected(self):
        import httpx
        from dataclasses import replace
        from app.settings import AppSettings
        from app.subscription import SubscriptionService, SubscriptionStore, SubscriptionError
        with tempfile.TemporaryDirectory() as directory:
            store = SubscriptionStore(Path(directory))
            store.save({"session": {"accessToken": "test-a"}})
            def handle(request):
                store.save({"session": {"accessToken": "test-b"}})
                return httpx.Response(200, json={"ok": True, "data": {"user": {"id": "a"}}})
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
                service = SubscriptionService(store, replace(AppSettings(), workbench_platform_mode="live",
                    workbench_api_base_url="https://billing.invalid"), http_client=http)
                with self.assertRaises(SubscriptionError):
                    await service.point_history_reader()
