
from text_transport import make_text_client
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch
from app.text_service import TextClient, TextServiceError
from app.radar_ai import build_account_inputs

class OriginalTopicTest(unittest.IsolatedAsyncioTestCase):
    def item(self, ident="r1"):
        return dict(relevance="direct", sourceWorkId=ident, title="伪造标题", reason="适合当前需求", angle="比较使用成本", evidence="提供的作品标题", reviewEvidence="历史样本不足", references=["r1", "outside"], reviewReferences=["own", "outside"], priority="worth")

    async def call(self, items, source="radar", works=None):
        works = works if works is not None else [dict(id="r1", title="完整原标题" * 30, authorName="作者", metrics={"likes": 5})]
        context = {source + "Works": works, "hookLibrary": [], "review": {"works": [{"id": "own", "metrics": {"views": 8}}]}}
        response = Mock()
        response.json.return_value = {"choices": [{"message": {"content": json.dumps({"items": items})}}]}
        client = make_text_client()
        with patch.object(client, "_post", AsyncMock(return_value=response)) as post:
            result = await getattr(client, "suggest_" + source + "_topics")(context, allowed_references={"r1", "outside"})
        return result, post, context

    async def test_full_original_title_and_frozen_snapshot(self):
        for source in ("monitor", "radar"):
            result, post, context = await self.call([self.item()], source)
            item = result[0]
            self.assertEqual(item["title"], "完整原标题" * 30)
            self.assertEqual(item["schemaVersion"], 2)
            self.assertEqual(item["sourceWorkId"], "r1")
            self.assertEqual(item["references"], ["r1"])
            self.assertEqual([r["id"] for r in item["reviewReferences"]], ["own"])
            self.assertNotIn("hook", item)
            self.assertNotIn("hookLibrary", json.loads(post.call_args.kwargs["json"]["messages"][1]["content"]))
            context[source + "Works"][0]["metrics"]["likes"] = 9
            self.assertEqual(item["sourceWork"]["metrics"]["likes"], 5)

    async def test_bad_batch_is_rejected_including_entries_past_limit(self):
        for bad in (None, self.item("outside"), {**self.item(), "angle": " "}, {**self.item(), "reason": {}}, {**self.item(), "references": "bad"}, {**self.item(), "reviewReferences": None}, {**self.item(), "priority": "invented"}):
            with self.subTest(bad=bad), self.assertRaises(TextServiceError):
                await self.call([self.item()] * 6 + [bad])
        with self.assertRaises(TextServiceError):
            await self.call([self.item()], works=[{"id": "r1", "title": " "}])

    async def test_empty_and_dedupe_and_limits(self):
        self.assertEqual((await self.call([]))[0], [])
        self.assertEqual(len((await self.call([self.item()] * 7))[0]), 1)
        works = [{"id": str(i), "title": f"原标题{i}"} for i in range(8)]
        for source, limit in (("monitor", 3), ("radar", 6)):
            self.assertEqual(len((await self.call([self.item(str(i)) for i in range(8)], source, works))[0]), limit)

    def test_account_review_does_not_access_hook_assets(self):
        workspace, review = Mock(), Mock()
        workspace.list_scripts.return_value = []
        review.recommendation_works.return_value = []
        result = build_account_inputs("a", workspace, review)
        workspace.list_writing_assets.assert_not_called()
        self.assertNotIn("hookLibrary", result)
        self.assertEqual(result["review"]["windowDays"], 30)
