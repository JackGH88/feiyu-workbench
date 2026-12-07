
from text_transport import make_text_client
import asyncio
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from app.tasks import LocalTaskStore
from app.workspace import WorkspaceStore


class FakeResponse:
    status_code = 200

    def json(self):
        return {"choices": [{"message": {"content": "模型新稿"}}]}


class FakeAsyncClient:
    def __init__(self):
        self.requests = []

    async def post(self, url, **kwargs):
        self.requests.append((url, kwargs))
        return FakeResponse()


class MultiModelRewriteClientTest(unittest.IsolatedAsyncioTestCase):
    async def test_rewrite_passes_public_model_options_and_prompt(self):
        from app.text_service import TextClient

        expected_models = {
            "text-default": "text-default",
            "text-option-2": "text-option-2",
            "text-option-3": "text-option-3",
        }
        for model_key, expected_model in expected_models.items():
            client = FakeAsyncClient()
            result = await make_text_client(client).rewrite("原稿", "同一提示词", model=model_key)

            self.assertEqual(result, "模型新稿")
            payload = client.requests[0][1]["json"]
            self.assertEqual(payload["model"], expected_model)
            self.assertEqual(payload["messages"], [
                {
                    "role": "system",
                    "content": (
                        "同一提示词\n\n"
                        "输出格式要求：仅输出脚本文案纯文本，不要添加标题、编号、Markdown 或说明文字。"
                        "请按语义分段，并用一个空行分隔段落；开场钩子、核心论述和结尾行动号召应分别成段。"
                        "每段控制在 1–2 句、约 35–80 个汉字。"
                    ),
                },
                {"role": "user", "content": "原稿"},
            ])


class MultiModelWorkspaceTest(unittest.TestCase):
    def test_legacy_rewrite_is_exposed_as_text_service_and_other_models_are_pending(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task_dir = root / "task-1"
            task_dir.mkdir()
            (task_dir / "task.json").write_text(json.dumps({
                "taskId": "task-1", "phase": "complete", "message": "处理完成",
            }, ensure_ascii=False), encoding="utf-8")
            (task_dir / "transcript.txt").write_text("原稿", encoding="utf-8")
            (task_dir / "rewrite.json").write_text(json.dumps({"content": "旧 text_service 稿"}, ensure_ascii=False), encoding="utf-8")

            from unittest.mock import patch
            with patch("app.tasks.DOWNLOAD_DIR", root):
                workspace = LocalTaskStore(lambda: None).workspace("task-1")

        self.assertEqual(workspace["rewrites"]["text-default"]["content"], "旧 text_service 稿")
        self.assertEqual(workspace["rewrites"]["text-default"]["status"], "complete")
        self.assertEqual(workspace["rewrites"]["text-option-2"]["status"], "pending")
        self.assertEqual(workspace["rewrites"]["text-option-3"]["status"], "pending")
        self.assertEqual(workspace["rewrite"], "旧 text_service 稿")

    def test_link_script_persists_the_selected_rewrite_model(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_link_script(account["id"], "task-1")

            saved = store.save_selected_rewrite_model(script["id"], "text-option-3")
            restored = store.get_script(script["id"])

        self.assertEqual(saved["selectedRewriteModel"], "text-option-3")
        self.assertEqual(restored["selectedRewriteModel"], "text-option-3")

    def test_reloaded_running_model_becomes_retryable_failure(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task_dir = root / "task-1"
            task_dir.mkdir()
            (task_dir / "task.json").write_text(json.dumps({
                "taskId": "task-1", "phase": "complete", "message": "处理中",
                "rewriteModels": {"text-option-2": {"status": "running"}},
            }, ensure_ascii=False), encoding="utf-8")

            from unittest.mock import patch
            with patch("app.tasks.DOWNLOAD_DIR", root):
                workspace = LocalTaskStore(lambda: None).workspace("task-1")

        self.assertEqual(workspace["rewrites"]["text-option-2"]["status"], "failed")
        self.assertEqual(workspace["rewrites"]["text-option-2"]["errorCode"], "rewrite_interrupted")
