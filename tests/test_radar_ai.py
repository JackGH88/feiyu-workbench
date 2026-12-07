
from text_transport import make_text_client
"""Radar hooks and account review generation contract."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.text_service import RADAR_TOPIC_MAX_TOKENS, TextClient, TextServiceError
from app.radar import RadarStore


class GenerationTest(unittest.IsolatedAsyncioTestCase):
    def context(self):
        return {"hookLibrary": [{"id": f"h{i}", "name": f"类型{i}", "content": "先提出问题", "example": "为什么？"} for i in range(9)],
                "radarWorks": [{"id": "r1", "title": "原始作品标题"}], "review": {"works": [{"id": "own1", "title": "自己的视频", "metrics": {"views": 22}}]}}

    def item(self, source="r1"):
        return {"relevance": "direct", "title": "为什么剪完还不好听？", "reason": "存在需求", "angle": "排查", "audience": "创作者", "evidence": "雷达标题", "priority": "worth", "references": ["r1", "invented"],
                "sourceWorkId": source, "reviewEvidence": "历史样本有限", "reviewReferences": ["own1", "other-account"]}

    async def call(self, entries, context=None):
        response = unittest.mock.Mock()
        response.json.return_value = {"choices": [{"message": {"content": json.dumps({"items": entries})}}]}
        client = make_text_client()
        with patch.object(client, "_post", AsyncMock(return_value=response)) as post:
            result = await client.suggest_radar_topics(context or self.context(), allowed_references={"r1"})
        return result, post

    async def test_original_title_and_snapshots_review(self):
        result, post = await self.call([self.item()])
        self.assertEqual(result[0]["sourceWorkId"], "r1")
        self.assertEqual(result[0]["title"], "原始作品标题")
        self.assertEqual([r["id"] for r in result[0]["reviewReferences"]], ["own1"])
        self.assertEqual(result[0]["references"], ["r1"])
        sent = json.loads(post.call_args.kwargs["json"]["messages"][1]["content"])
        self.assertNotIn("hookLibrary", sent)

    async def test_rejects_invented_source_without_replacing_old_batch(self):
        with self.assertRaises(TextServiceError):
            await self.call([self.item("invented")])

    async def test_empty_library_still_generates(self):
        context = self.context()
        context["hookLibrary"] = []
        result, post = await self.call([self.item()], context)
        self.assertEqual(result[0]["title"], "原始作品标题")
        post.assert_awaited_once()

    async def test_empty_model_result_is_allowed(self):
        result, _ = await self.call([])
        self.assertEqual(result, [])

    async def test_sends_an_explicit_token_budget_for_six_items(self):
        _, post = await self.call([self.item()])
        self.assertEqual(post.call_args.kwargs["json"]["max_tokens"], RADAR_TOPIC_MAX_TOKENS)

    async def test_truncated_output_reports_truncation_not_format(self):
        response = unittest.mock.Mock()
        response.json.return_value = {"choices": [{"message": {"content": "{\"items\":[{\"title\":\"半条"},
                                                  "finish_reason": "length"}]}
        client = make_text_client()
        with patch.object(client, "_post", AsyncMock(return_value=response)):
            with self.assertRaises(TextServiceError) as ctx:
                await client.suggest_radar_topics(self.context(), allowed_references={"r1"})
        self.assertEqual(ctx.exception.code, "radar_topic_truncated")

    async def test_malformed_output_stays_a_format_error(self):
        response = unittest.mock.Mock()
        response.json.return_value = {"choices": [{"message": {"content": "不是 JSON"}}]}
        client = make_text_client()
        with patch.object(client, "_post", AsyncMock(return_value=response)):
            with self.assertRaises(TextServiceError) as ctx:
                await client.suggest_radar_topics(self.context(), allowed_references={"r1"})
        self.assertEqual(ctx.exception.code, "radar_topic_invalid")


class SnapshotTest(unittest.TestCase):
    def test_storage_preserves_analysis_and_source_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            store = RadarStore(Path(folder))
            item = {"title": "建议", "reason": "理由", "schemaVersion": 2, "sourceWorkId": "r1", "sourceWork": {"id": "r1", "title": "建议"}, "reviewEvidence": "样本少", "reviewReferences": [{"id": "own", "title": "原标题", "metrics": {"views": 33}}]}
            analysis = {"review": {"total": 1, "submitted": 1}, "gaps": []}
            store.save_recommendation("a", [item], analysis=analysis)
            view = RadarStore(Path(folder)).get_recommendation("a")
            self.assertEqual(view["analysis"], analysis)
            self.assertEqual(view["items"][0]["sourceWork"], item["sourceWork"])
            self.assertEqual(view["items"][0]["reviewReferences"], item["reviewReferences"])
            self.assertEqual(store.get_recommendation("b")["items"], [])


class AccountInputsTest(unittest.TestCase):
    def test_dynamic_library_account_and_date_scope_and_missing_data(self):
        from datetime import datetime, timezone
        from unittest.mock import Mock
        from app.radar_ai import build_account_inputs
        workspace, review = Mock(), Mock()
        hooks = [{"id": f"h{i}", "name": f"类型{i}", "content": "结构", "builtin": True} for i in range(9)]
        workspace.list_writing_assets.return_value = {"hooks": hooks + [{"id": "custom", "builtin": False}]}
        workspace.list_scripts.return_value = [
            {"id": "s", "accountId": "a", "source": "link", "content": "参考原文不能用", "writingState": {"content": "实际开头"}},
            {"id": "foreign", "accountId": "b", "content": "其他账号不能用"}]
        base = {"accountId": "a", "kind": "video", "publishedAtIso": "2026-09-20T12:00:00+08:00", "metrics": {"views": 12, "completionRate": None}, "factors": {"hook": {"id": "h1", "name": "已标注"}}}
        review.recommendation_works.return_value = [
            {**base, "id": "own", "scriptId": "s"},
            {**base, "id": "missing", "scriptId": "foreign", "factors": {}},
            {**base, "id": "old", "publishedAtIso": "2026-08-01T00:00:00Z"},
            {**base, "id": "other", "accountId": "b"},
            {**base, "id": "future", "publishedAtIso": "2027-01-01T00:00:00Z"},
            {**base, "id": "image", "kind": "image"},
            {**base, "id": "unknown", "publishedAtIso": ""}]
        now = datetime(2026, 9, 21, tzinfo=timezone.utc)
        result = build_account_inputs("a", workspace, review, now=now)
        self.assertNotIn("hookLibrary", result)
        workspace.list_writing_assets.assert_not_called()
        self.assertEqual(result["review"]["submitted"], 2)
        works = result["review"]["works"]
        self.assertEqual([w["id"] for w in works], ["own", "missing"])
        self.assertEqual(works[0]["scriptOpening"], "实际开头")
        self.assertIsNone(works[1]["scriptOpening"])
        self.assertIsNone(works[0]["metrics"]["completionRate"])
        self.assertTrue(result["review"]["gaps"])
        hooks.append({"id": "h10", "name": "新增", "content": "新结构", "builtin": True})
        workspace.list_writing_assets.return_value = {"hooks": hooks}
        self.assertNotIn("hookLibrary", build_account_inputs("a", workspace, review, now=now))
        review.recommendation_works.assert_called_with("a")

    def test_empty_review_and_no_hook_library(self):
        from unittest.mock import Mock
        from app.radar_ai import build_account_inputs
        workspace, review = Mock(), Mock()
        workspace.list_writing_assets.return_value = {"hooks": [{"id": "h", "name": "类型", "content": "结构", "builtin": True}]}
        workspace.list_scripts.return_value = []
        review.recommendation_works.return_value = []
        result = build_account_inputs("a", workspace, review)
        self.assertEqual(result["review"]["works"], [])
        self.assertIn("没有当前账号", result["review"]["gaps"][0])
        workspace.list_writing_assets.return_value = {"hooks": []}
        self.assertEqual(build_account_inputs("a", workspace, review)["review"]["works"], [])
        workspace.list_writing_assets.assert_not_called()


class JobIntegrationTest(unittest.IsolatedAsyncioTestCase):
    async def test_job_wires_snapshots_and_keeps_old_results_on_invalid_source(self):
        from datetime import datetime, timezone
        from unittest.mock import Mock
        from app import main
        with tempfile.TemporaryDirectory() as folder:
            store = RadarStore(Path(folder))
            keyword = store.add_keyword("a", "自动剪辑")
            now = datetime.now(timezone.utc).isoformat()
            store.upsert_works(keyword["id"], [{"id": "r1", "title": "自动剪辑", "publishedAt": now, "metrics": {"likes": 2}}], source="search", collected_at=now)
            workspace, review = Mock(), Mock()
            workspace.list_writing_assets.return_value = {"hooks": [{"id": "h1", "name": "系统类型", "content": "先提问", "builtin": True}]}
            workspace.list_scripts.return_value = []
            workspace.read_account_profile.return_value = {"businessPositioning": "AI", "targetAudience": "创作者"}
            workspace.list_accounts.return_value = [{"id": "a", "name": "测试"}]
            workspace.list_topics.return_value = {"items": []}
            review.recommendation_works.return_value = [{"id": "own1", "accountId": "a", "publishedAtIso": now, "kind": "video", "metrics": {"views": 42}}]
            response = Mock()
            item = GenerationTest().item("r1")
            response.json.return_value = {"choices": [{"message": {"content": json.dumps({"items": [item]})}}]}
            with patch.object(main, "workspace_store", workspace), patch.object(main, "review_store", review), patch.object(main, "radar_store", store), patch.object(main, "load_settings", return_value=Mock()), patch.object(TextClient, "_post", AsyncMock(return_value=response)) as post:
                await main._run_radar_recommendation("a", trigger="manual")
                first = store.get_recommendation("a")
                self.assertEqual(first["job"]["status"], "success")
                self.assertEqual(first["analysis"]["review"]["submitted"], 1)
                self.assertEqual(first["items"][0]["reviewReferences"][0]["metrics"]["views"], 42)
                sent = json.loads(post.call_args.kwargs["json"]["messages"][1]["content"])
                self.assertEqual(len(sent["radarWorks"]), 1)
                self.assertIn("title", sent["radarWorks"][0])
                self.assertIn("publishedAt", sent["radarWorks"][0])
                self.assertNotIn("hookLibrary", sent)
                item["sourceWorkId"] = "made-up"
                response.json.return_value = {"choices": [{"message": {"content": json.dumps({"items": [item]})}}]}
                await main._run_radar_recommendation("a", trigger="schedule")
                failed = store.get_recommendation("a")
                self.assertEqual(failed["job"]["status"], "failed")
                self.assertEqual(failed["items"], first["items"])
                self.assertEqual(failed["analysis"], first["analysis"])
                self.assertEqual(store.get_recommendation("b")["items"], [])
