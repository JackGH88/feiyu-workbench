import json
import unittest
from text_transport import make_text_client

class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeAsyncClient:
    def __init__(self, response):
        self.response = response
        self.requests = []

    async def post(self, url, **kwargs):
        self.requests.append((url, kwargs))
        return self.response


class TextServiceTest(unittest.IsolatedAsyncioTestCase):
    async def test_review_suggestions_tolerate_extra_items_and_wrapper_objects(self):
        """模型多写几条或包一层对象时要能救回来，不能整条失败。"""
        from app.text_service import TextClient, REVIEW_SUGGESTION_TEXT_LIMIT

        generated = {
            "observations": ["播放 352"] * 8,
            "hypotheses": [{"text": "开头可能没留住人"}],
            "nextSteps": ["下一条先放对比画面"],
            "extraNoise": "模型多写的说明字段",
        }
        client = FakeAsyncClient(
            FakeResponse(200, {"choices": [{"message": {"content": json.dumps(generated)}}]})
        )
        result = await make_text_client(client).review_work({"work": {}})

        self.assertEqual(len(result["observations"]), 5, "超出上限的条数被裁掉而不是报错")
        self.assertEqual(result["hypotheses"], ["开头可能没留住人"])
        self.assertEqual(result["nextSteps"], ["下一条先放对比画面"])

        long_text = "长" * (REVIEW_SUGGESTION_TEXT_LIMIT + 40)
        client = FakeAsyncClient(
            FakeResponse(200, {"choices": [{"message": {"content": json.dumps({"observations": [long_text], "hypotheses": [], "nextSteps": []})}}]})
        )
        truncated = await make_text_client(client).review_work({"work": {}})
        self.assertEqual(len(truncated["observations"][0]), REVIEW_SUGGESTION_TEXT_LIMIT)

    async def test_review_suggestions_fail_only_when_nothing_is_usable(self):
        from app.text_service import TextClient, TextServiceError

        client = FakeAsyncClient(
            FakeResponse(200, {"choices": [{"message": {"content": '{"observations": [], "hypotheses": [], "nextSteps": []}'}}]})
        )
        with self.assertRaises(TextServiceError) as ctx:
            await make_text_client(client).review_work({"work": {}})
        self.assertEqual(ctx.exception.code, "review_suggestion_invalid")

    async def test_rewrite_rejects_empty_platform_content(self):
        from app.text_service import TextClient, TextServiceError

        client = FakeAsyncClient(FakeResponse(200, {"choices": []}))
        with self.assertRaises(TextServiceError) as raised:
            await make_text_client(client).rewrite("原稿", "改写")

        self.assertEqual(raised.exception.code, "model_empty_response")
