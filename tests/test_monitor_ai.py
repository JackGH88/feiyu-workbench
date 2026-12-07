
from text_transport import make_text_client
"""Monitor recommendations use the same library constraints as radar."""
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch
from app.text_service import TextClient, TextServiceError

class MonitorGenerationTest(unittest.IsolatedAsyncioTestCase):
    async def test_original_title_review_and_monitor_prompt(self):
        context = {"monitorWorks": [{"id": "m1", "title": "监控原标题"}], "review": {"works": [{"id": "own1", "title": "历史作品", "metrics": {"views": 12}}]}}
        item = {"relevance": "direct", "sourceWorkId": "m1", "reason": "有需求", "angle": "评估成本", "evidence": "监控标题", "priority": "worth", "reviewEvidence": "样本有限", "reviewReferences": ["own1", "foreign"], "references": ["m1", "invalid"]}
        response = Mock()
        response.json.return_value = {"choices": [{"message": {"content": json.dumps({"items": [item]*4})}}]}
        client = make_text_client()
        with patch.object(client, "_post", AsyncMock(return_value=response)) as post:
            items = await client.suggest_monitor_topics(context, allowed_references={"m1"})
            self.assertEqual(items[0]["title"], "监控原标题")
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["reviewReferences"][0]["metrics"]["views"], 12)
            self.assertEqual(len(items[0]["reviewReferences"]), 1)
            self.assertEqual(items[0]["references"], ["m1"])
            prompt = post.call_args.kwargs["json"]["messages"][0]["content"]
            self.assertIn("monitorWorks", prompt)
            self.assertNotIn("radarWorks", prompt)
            self.assertNotIn("hookId", prompt)
            item["sourceWorkId"] = "invented"
            response.json.return_value = {"choices": [{"message": {"content": json.dumps({"items": [item]})}}]}
            with self.assertRaises(TextServiceError):
                await client.suggest_monitor_topics(context, allowed_references={"m1"})

class MonitorJobTest(unittest.IsolatedAsyncioTestCase):
    async def test_context_persistence_and_failure_preserve_previous_batch(self):
        from datetime import datetime, timezone
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from app import main
        from app.monitor import MonitorStore
        now = datetime.now(timezone.utc).isoformat()
        workspace, review = Mock(), Mock()
        workspace.list_writing_assets.return_value = {"hooks": [{"id": "h7", "name": "新增类型", "content": "先提问", "builtin": True}]}
        workspace.list_scripts.return_value = []
        workspace.read_account_profile.return_value = {"businessPositioning": "AI", "targetAudience": "创作者"}
        workspace.list_accounts.return_value = [{"id": "a", "name": "账号A"}]
        workspace.list_topics.return_value = {"items": []}
        review.recommendation_works.return_value = [{"id": "own", "accountId": "a", "publishedAtIso": now, "metrics": {"views": 42}, "factors": {"hook": {"id": "h7", "name": "新增类型"}}}]
        item = {"relevance": "direct", "sourceWorkId": "m0", "reason": "有需求", "angle": "评估成本", "evidence": "监控标题", "priority": "worth", "reviewEvidence": "样本少", "reviewReferences": ["own"], "references": ["m0", "m129"]}
        response = Mock()
        response.json.return_value = {"choices": [{"message": {"content": json.dumps({"items": [item]})}}]}
        with TemporaryDirectory() as folder:
            store = MonitorStore(Path(folder))
            with patch.object(main, "workspace_store", workspace), patch.object(main, "review_store", review), patch.object(main, "monitor_store", store), patch.object(main, "load_settings", return_value=Mock()), patch.object(store, "list_follows", return_value={"items": [{"id": "b"}], "total": 1}), patch.object(store, "recommendation_works", return_value=[{"id": f"m{i}", "title": "素材", "shareUrl": "https://example.test/video"} for i in range(130)]), patch.object(TextClient, "_post", AsyncMock(return_value=response)) as post:
                await main._run_monitor_recommendation("a", trigger="manual")
                first = store.get_recommendation("a")
                self.assertEqual(first["status"], "success")
                self.assertEqual(first["items"][0]["title"], "素材")
                self.assertEqual(first["items"][0]["sourceWorkId"], "m0")
                self.assertEqual(first["items"][0]["reviewReferences"][0]["metrics"]["views"], 42)
                self.assertEqual([ref["id"] for ref in first["items"][0]["references"]], ["m0"])
                self.assertEqual(first["analysis"]["review"]["submitted"], 1)
                sent = json.loads(post.call_args.kwargs["json"]["messages"][1]["content"])
                self.assertEqual(sent["review"]["works"][0]["factors"]["hook"]["id"], "h7")
                self.assertNotIn("betterPerforming", sent["review"])
                self.assertEqual(sent["businessPositioning"], "AI")
                item["sourceWorkId"] = "outside"
                response.json.return_value = {"choices": [{"message": {"content": json.dumps({"items": [item]})}}]}
                await main._run_monitor_recommendation("a", trigger="schedule")
                failed = store.get_recommendation("a")
                self.assertEqual(failed["status"], "failed")
                self.assertEqual(failed["items"], first["items"])
                self.assertEqual(failed["analysis"], first["analysis"])
                self.assertEqual(store.get_recommendation("b")["items"], [])
                self.assertEqual(MonitorStore(Path(folder)).get_recommendation("a")["analysis"], first["analysis"])

class LegacyHookTest(unittest.IsolatedAsyncioTestCase):
    async def test_match_titles_from_dynamic_library(self):
        client = make_text_client()
        response = Mock()
        response.json.return_value = {"choices": [{"message": {"content": json.dumps({"items": [{"key": "k", "hookId": "h9", "reason": "先提出难题"}]})}}]}
        with patch.object(client, "_post", AsyncMock(return_value=response)):
            matches = await client.match_legacy_topic_hooks([{"key": "k", "title": "怎么剪？"}], [{"id": "h9", "name": "提问", "content": "先提问"}])
        self.assertEqual(matches[0]["hook"]["id"], "h9")
        self.assertEqual(matches[0]["title"], "怎么剪？")

    async def test_manual_skip_keeps_history_without_hook_backfill(self):
        from app import main
        from app.monitor import MonitorStore
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            store = MonitorStore(Path(folder))
            before = store.save_recommendation("a", items=[{"key": "k", "title": "怎么剪？", "topicId": "adopted", "sourceWorkId": "m1", "sourceWork": {"id": "m1", "title": "怎么剪？"}, "schemaVersion": 2}], window={}, inputs={}, schema_version=2)
            workspace = Mock()
            workspace.list_writing_assets.return_value = {"hooks": [{"id": "h", "name": "提问", "content": "先提问", "builtin": True}]}
            matches = [{"key": "k", "title": "怎么剪？", "hook": {"id": "h", "name": "提问"}, "hookReason": "旧标题补匹配：提出困惑"}]
            with patch.object(main, "monitor_store", store), patch.object(main, "workspace_store", workspace), patch.object(main, "_monitor_recommendation_context", AsyncMock(return_value={"skip": True, "reason": "没有新作品"})), patch.object(main, "load_settings", return_value=Mock()), patch.object(TextClient, "match_legacy_topic_hooks", AsyncMock(return_value=matches)) as match:
                await main._run_monitor_recommendation("a", trigger="schedule")
                match.assert_not_called()
                await main._run_monitor_recommendation("a", trigger="manual")
                match.assert_not_called()
                after = store.get_recommendation("a")
                self.assertNotIn("hook", after["items"][0])
                self.assertEqual(after["generatedAt"], before["generatedAt"])
                self.assertEqual(after["items"][0]["topicId"], "adopted")
                await main._run_monitor_recommendation("a", trigger="manual")
                match.assert_not_called()
