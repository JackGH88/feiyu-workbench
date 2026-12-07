"""Attribution must survive caching, concurrency, retries and ledger merging."""
import asyncio
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace

from app import main, workbench
from app.subscription import _live_entry_view, _merge_task_rows


def test_shared_query_keeps_first_account_and_retry_identity():
    async def run():
        workbench.reset_query_dedupe()
        calls = []
        async def submit(**kwargs):
            calls.append(kwargs)
            await asyncio.sleep(0.01)
            if len(calls) == 1:
                from app.subscription import SubscriptionError
                raise SubscriptionError("rate_limited", details={"retryAfterSeconds": 0})
            return {"id": "T-test"}
        client = SimpleNamespace(data_query=submit)
        service = SimpleNamespace(token=lambda: "test-session", business_client=lambda: client)
        with patch.object(workbench, "quote_with_retry", AsyncMock(return_value={"quoteId": "Q", "pointsAmount": "1"})), patch.object(
            workbench, "_finish", AsyncMock(return_value={"payload": {"items": []}, "taskId": "T-test", "chargedPoints": "1", "frozenPoints": "0"})), patch.object(workbench.asyncio, "sleep", wraps=asyncio.sleep):
            results = await asyncio.gather(*[
                workbench.query_data(service, "posts", {"sec_user_id": "same"}, business_context={"source": "monitor", "accountId": account})
                for account in ("A", "B")])
            reused = await workbench.query_data(service, "posts", {"sec_user_id": "same"}, business_context={"accountId": "C"})
        assert len(calls) == 2  # first attempt and its retry, no second-account submission
        assert all(call["business_context"]["accountId"] == "A" for call in calls)
        assert calls[0]["idempotency_key"] == calls[1]["idempotency_key"]
        assert results[1]["chargedPoints"] == reused["chargedPoints"] == "0.000"
        workbench.reset_query_dedupe()
    asyncio.run(run())


def test_ledger_release_keeps_original_context_and_old_rows_work():
    base = {"refType": "task", "refId": "T", "createdAt": "2026-09-28", "availableDelta": "-1", "note": "任务预冻结 · 博主资料"}
    freeze = _live_entry_view({**base, "id": "freeze", "kind": "freeze", "businessContext": {"accountId": "A", "source": "monitor"},
                               "interface": {"path": "/workbench/v1/data/query", "taskId": "T", "capability": "profile"}})
    release = _live_entry_view({**base, "id": "release", "kind": "release", "availableDelta": "1", "note": "任务退款"})
    row = _merge_task_rows([release, freeze])[0]
    assert row["businessContext"]["accountId"] == "A"
    assert row["interface"]["capability"] == "profile"
    assert row["type"] == "release"
    assert _live_entry_view({**base, "kind": "settle"})["businessContext"] == {}


def test_context_comes_from_explicit_account_not_active_ui():
    async def run():
        store = SimpleNamespace(list_accounts=lambda: [{"id": "A", "name": "同名账号"}, {"id": "B", "name": "同名账号"}])
        with patch.object(main, "workspace_store", store):
            first, second, scheduled = await asyncio.gather(
                main._business_context("monitor", account_id="A", blogger={"secUserId": "sec", "nickname": "博主"}),
                main._business_context("radar", account_id="B", keyword="AI"),
                main._business_context("monitor", trigger="schedule", blogger={"secUserId": "sec"}))
        assert first["accountId"] == "A" and second["accountId"] == "B"
        assert first["accountName"] == second["accountName"] == "同名账号"
        assert scheduled["trigger"] == "schedule" and "accountId" not in scheduled
        assert first["targetId"] == scheduled["targetId"] == "sec"
    asyncio.run(run())


def test_text_transport_keeps_source_without_changing_billing_scene():
    from app.text_service import TextClient
    async def run():
        calls = []
        async def transport(**kwargs):
            calls.append(kwargs)
            return {"content": "ok", "finishReason": "stop"}
        for source in ("monitor", "radar"):
            client = TextClient(platform=transport)
            client.business_context = {"source": source, "accountId": source + "-account"}
            await client._post_via_platform(scene="radar_topics", json={"messages": []})
        assert [call["business_context"]["source"] for call in calls] == ["monitor", "radar"]
        assert all(call["scene"] == "radar_topics" for call in calls)
    asyncio.run(run())


def test_script_operations_snapshot_owning_account():
    async def run():
        store = SimpleNamespace(list_accounts=lambda: [{"id": "owner", "name": "脚本账号"}, {"id": "other", "name": "另一个账号"}])
        with patch.object(main, "workspace_store", store):
            for action in ("generate_title", "generate_cover_title", "generate_cover"):
                context = await main._script_business_context({"accountId": "owner"}, action)
                assert context == {"source": "script", "trigger": "manual", "accountId": "owner", "accountName": "脚本账号", "action": action}
    asyncio.run(run())


def test_review_calls_record_work_account_and_distinct_actions():
    async def run():
        work = {"accountId": "owner", "title": "测试视频", "metrics": {}}
        store = SimpleNamespace(list_accounts=lambda: [{"id": "owner", "name": "复盘账号"}], read_account_profile=lambda _: {})
        client = SimpleNamespace(review_work=AsyncMock(return_value={}), suggest_factors=AsyncMock(return_value={}))
        candidates = {"scriptContent": "最终稿", "source": "script", "origin": {}, "scriptTitle": "脚本"}
        with patch.object(main, "workspace_store", store), patch.object(main, "_review_work_or_404", return_value=work), patch.object(main, "_text_service_client", return_value=client), patch.object(main, "_review_script_and_topic_lookups", AsyncMock(return_value=({}, {}))), patch.object(main, "_review_script_candidates", return_value=candidates), patch.object(main, "_review_factor_catalog", return_value={"topic": [], "hook": [], "structure": []}):
            await main.suggest_review_work("work")
            assert client.business_context == {"source": "review", "trigger": "manual", "accountId": "owner", "accountName": "复盘账号", "action": "review_video"}
            await main.suggest_review_work_factors("work", main.ReviewFactorSuggestRequest(mode="ai"))
            assert client.business_context["action"] == "suggest_factors"
            assert client.business_context["accountId"] == "owner"
            await main.suggest_review_work_factors("work", main.ReviewFactorSuggestRequest(mode="script"))
            assert client.suggest_factors.await_count == 1
    asyncio.run(run())


def test_transcription_ledger_updates_one_task_without_merging_independent_tasks():
    context = {"source": "breakdown", "action": "transcribe_video", "accountId": "A", "accountName": "账号甲"}
    def entry(task, kind, amount):
        return _live_entry_view({"id": task + kind, "refType": "task", "refId": task, "kind": kind,
            "availableDelta": amount, "frozenDelta": amount, "createdAt": "2026-09-28", "note": "视频转文案", "businessContext": context})
    for terminal, amount in (("settle", "-1"), ("release", "30")):
        rows = _merge_task_rows([entry("T1", "freeze", "-30"), entry("T1", terminal, amount), entry("T2", "freeze", "-30")])
        assert len(rows) == 2
        by_id = {row["refId"]: row for row in rows}
        assert by_id["T1"]["type"] == terminal
        assert by_id["T2"]["type"] == "freeze"
        assert by_id["T1"]["businessContext"] == context


def test_breakdown_analysis_records_account_and_own_action():
    async def run():
        store = SimpleNamespace(
            get_breakdown=lambda _: {"taskId": "local", "accountId": "owner"},
            set_breakdown_analysis_status=lambda *a, **k: None,
            read_account_profile=lambda _: {},
            list_accounts=lambda: [{"id": "owner", "name": "拆解账号"}],
            save_breakdown_analysis=lambda *a: {"saved": True},
        )
        client = SimpleNamespace(analyze_breakdown=AsyncMock(return_value={}))
        tasks = SimpleNamespace(workspace=lambda _: {"phase": "complete", "transcript": "测试文案"})
        with patch.object(main, "workspace_store", store), patch.object(main, "task_store", tasks), patch.object(main, "_text_service_client", return_value=client):
            assert await main._run_breakdown_analysis("context-test") == {"saved": True}
        assert client.business_context == {"source": "breakdown", "trigger": "manual", "accountId": "owner", "accountName": "拆解账号", "action": "analyze_structure"}
    asyncio.run(run())
