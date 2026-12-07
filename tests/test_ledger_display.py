from copy import deepcopy
from unittest.mock import Mock

from app.ledger_display import enrich_monitor_labels


def test_enrich_history_without_mutating_cache_or_overwriting_snapshots():
    source = {"items": [
        {"businessContext": {"source": "monitor", "targetId": "sec"}},
        {"businessContext": {"source": "monitor", "targetId": "sec", "targetName": "旧昵称"}},
        {"businessContext": {"source": "radar", "targetId": "video", "targetName": "视频标题"}},
        {"businessContext": {"source": "monitor", "targetId": "missing"}},
    ], "total": 4}
    original = deepcopy(source)
    lookup = Mock(side_effect=lambda identity: {"nickname": "新昵称", "uniqueId": "handle"} if identity == "sec" else None)
    result = enrich_monitor_labels(source, lookup)
    contexts = [row["businessContext"] for row in result["items"]]
    assert contexts[0]["targetName"] == "新昵称"
    assert contexts[1]["targetName"] == "旧昵称"
    assert contexts[1]["targetHandle"] == "handle"
    assert contexts[2] == source["items"][2]["businessContext"]
    assert "targetName" not in contexts[3]
    assert source == original
    assert lookup.call_count == 2


def test_ledger_endpoint_fills_old_record_from_saved_monitor_profile():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch
    from app import main

    source = {"items": [{"businessContext": {"source": "monitor", "targetId": "MS4wDemo"}}]}
    service = SimpleNamespace(ledger=AsyncMock(return_value=source))
    store = SimpleNamespace(blogger_by_sec_user=Mock(return_value={"nickname": "秋曦", "uniqueId": "qiu"}))
    with patch.object(main, "_subscription_service", return_value=service), patch.object(main, "monitor_store", store):
        result = asyncio.run(main.get_subscription_ledger())
    context = result["items"][0]["businessContext"]
    assert context["targetName"] == "秋曦"
    assert context["targetHandle"] == "qiu"
    assert "targetName" not in source["items"][0]["businessContext"]
