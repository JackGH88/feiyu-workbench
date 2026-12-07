
from text_transport import make_text_client
import asyncio
import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

import app.main as main
from app.settings import AppSettings
from app.tasks import LocalTaskStore, TaskRecord
from app.workspace import DEFAULT_ACCOUNT_PROFILE, DEFAULT_WRITING_PROMPTS, WorkspaceStore


class FakeResponse:
    def __init__(self, payload):
        self.status_code = 200
        self._payload = payload

    def json(self):
        return self._payload


class FakeAsyncClient:
    def __init__(self, payload):
        self.payload = payload
        self.requests = []

    async def post(self, url, **kwargs):
        self.requests.append((url, kwargs))
        return FakeResponse(self.payload)


def _structure(topic="通勤穿搭选题"):
    return {
        "topic": topic,
        "sections": [
            {"name": "开场钩子", "purpose": "制造悬念", "keyPoint": "这条视频其实不是我拍的"},
            {"name": "方法拆解", "purpose": "给出可复制步骤", "keyPoint": "三步交给智能体完成"},
        ],
    }


class text_serviceStructureGenerationTest(unittest.IsolatedAsyncioTestCase):
    async def test_analyze_structure_requests_flash_chat_json_with_profile_and_memory(self):
        from app.text_service import TextClient

        client = FakeAsyncClient({"choices": [{"message": {"content": json.dumps(_structure())}}]})

        result = await make_text_client(client).analyze_structure(
            "  原视频文案内容  ",
            system_prompt="拆解爆款结构",
            account_profile={"businessPositioning": "卖 AI 效率工具", "targetAudience": "个体创作者"},
            memory_preferences=["结构要 5 个环节以内"],
        )

        self.assertEqual(result, _structure())
        url, request = client.requests[0][0], client.requests[0][1]["json"]
        self.assertEqual(url, "https://platform.example/text")
        self.assertEqual(request["model"], "text-default")
        self.assertEqual(request["response_format"], {"type": "json_object"})
        self.assertIn("拆解爆款结构", request["messages"][0]["content"])
        self.assertIn("仅返回 JSON", request["messages"][0]["content"])
        self.assertEqual(json.loads(request["messages"][1]["content"]), {
            "originalTranscript": "原视频文案内容",
            "accountProfile": {"businessPositioning": "卖 AI 效率工具", "targetAudience": "个体创作者"},
            "memoryPreferences": ["结构要 5 个环节以内"],
        })

    async def test_analyze_structure_rejects_invalid_payloads(self):
        from app.text_service import TextClient, TextServiceError

        invalid_sections = [
            {"name": "钩子", "purpose": "抓注意力", "keyPoint": "反问开场"},
            {"name": "正文", "purpose": "展开", "keyPoint": "三点论"},
        ]
        invalid_payloads = [
            "这不是 JSON",
            {"topic": "选题"},
            {"topic": "选题", "sections": invalid_sections, "extra": 1},
            {"topic": "选" * 121, "sections": invalid_sections},
            {"topic": "选题", "sections": [invalid_sections[0]]},
            {"topic": "选题", "sections": [{"name": "钩子", "purpose": "抓注意力"}, invalid_sections[1]]},
            {"topic": "选题", "sections": [{"name": "名" * 21, "purpose": "抓注意力", "keyPoint": "反问"}, invalid_sections[1]]},
            {"topic": "换行\n选题", "sections": invalid_sections},
        ]

        for payload in invalid_payloads:
            content = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
            client = FakeAsyncClient({"choices": [{"message": {"content": content}}]})
            with self.assertRaises(TextServiceError) as raised:
                await make_text_client(client).analyze_structure(
                    "原视频文案", system_prompt="拆解结构"
                )
            self.assertEqual(raised.exception.code, "writing_structure_invalid")

    async def test_analyze_structure_requires_a_transcript(self):
        from app.text_service import TextClient, TextServiceError

        client = FakeAsyncClient({"choices": []})
        with self.assertRaises(TextServiceError) as raised:
            await make_text_client(client).analyze_structure("   ", system_prompt="拆解结构")

        self.assertEqual(raised.exception.code, "transcript_required")
        self.assertEqual(client.requests, [])

    async def test_write_content_requests_flash_chat_plain_text_with_structure_and_memory(self):
        from app.text_service import TextClient

        client = FakeAsyncClient({"choices": [{"message": {"content": "第一段口播。\n\n第二段口播。"}}]})

        result = await make_text_client(client).write_content(
            topic="通勤穿搭选题",
            sections=_structure()["sections"],
            system_prompt="写口播脚本",
            account_profile={"businessPositioning": "卖 AI 效率工具", "targetAudience": "个体创作者"},
            memory_preferences=["口语化、口语节奏"],
        )

        self.assertEqual(result, "第一段口播。\n\n第二段口播。")
        url, request = client.requests[0][0], client.requests[0][1]["json"]
        self.assertEqual(url, "https://platform.example/text")
        self.assertEqual(request["model"], "text-default")
        self.assertIsNone(request["response_format"])
        self.assertIn("写口播脚本", request["messages"][0]["content"])
        self.assertEqual(json.loads(request["messages"][1]["content"]), {
            "topic": "通勤穿搭选题",
            "sections": _structure()["sections"],
            "accountProfile": {"businessPositioning": "卖 AI 效率工具", "targetAudience": "个体创作者"},
            "memoryPreferences": ["口语化、口语节奏"],
        })

    async def test_write_content_requires_a_structure(self):
        from app.text_service import TextClient, TextServiceError

        async def never_called(**_kwargs):
            raise AssertionError("结构为空时不应发起请求")

        client = FakeAsyncClient({"choices": []})
        client.post = never_called
        for topic, sections in (("", _structure()["sections"]), ("选题", [])):
            with self.assertRaises(TextServiceError) as raised:
                await make_text_client(client).write_content(
                    topic=topic, sections=sections, system_prompt="写脚本"
                )
            self.assertEqual(raised.exception.code, "writing_structure_required")

    async def test_write_content_sends_the_anti_similarity_constraint_by_default(self):
        from app.text_service import WRITING_ANTI_SIMILARITY_REQUIREMENT, TextClient

        client = FakeAsyncClient({"choices": [{"message": {"content": "第一段口播。"}}]})

        await make_text_client(client).write_content(
            topic="通勤穿搭选题",
            sections=_structure()["sections"],
            system_prompt="写口播脚本",
        )

        url, request = client.requests[0][0], client.requests[0][1]["json"]
        system_prompt = request["messages"][0]["content"]
        self.assertEqual(url, "https://platform.example/text")
        self.assertEqual(request["model"], "text-default")
        self.assertTrue(system_prompt.startswith("写口播脚本"))
        self.assertIn(WRITING_ANTI_SIMILARITY_REQUIREMENT, system_prompt)
        self.assertIn("输出格式要求", system_prompt)

    async def test_write_content_drops_the_anti_similarity_constraint_when_disabled(self):
        from app.text_service import WRITING_ANTI_SIMILARITY_REQUIREMENT, TextClient

        client = FakeAsyncClient({"choices": [{"message": {"content": "第一段口播。"}}]})

        await make_text_client(client).write_content(
            topic="通勤穿搭选题",
            sections=_structure()["sections"],
            system_prompt="写口播脚本",
            anti_similarity=False,
        )

        system_prompt = client.requests[0][1]["json"]["messages"][0]["content"]
        self.assertIn("写口播脚本", system_prompt)
        self.assertNotIn(WRITING_ANTI_SIMILARITY_REQUIREMENT, system_prompt)
        self.assertNotIn("去同质化要求", system_prompt)
        self.assertIn("输出格式要求", system_prompt)


class WritingWorkspaceTest(unittest.TestCase):
    def _linked_fixture(self, root: Path, *, with_transcript: bool = True):
        download_dir = root / "downloads"
        task_dir = download_dir / "writing-task"
        task_dir.mkdir(parents=True)
        if with_transcript:
            (task_dir / "transcript.txt").write_text(
                "这条视频其实不是我拍的，你看到的人确实是我，声音也是我的。\n\n我只是提前把脚本准备好了。",
                encoding="utf-8",
            )
        store = WorkspaceStore(root / "workspace", download_dir)
        account = store.create_account("测试账号", "douyin")
        script = store.create_link_script(account["id"], "writing-task")
        store.mark_link_script(script["id"], "ready")
        # Written after the explicit script so the lazy migration does not claim the
        # task under the "unclassified" account first.
        (task_dir / "video.json").write_text(
            json.dumps({"title": "这条视频不是我拍的 #AI剪辑"}, ensure_ascii=False), encoding="utf-8"
        )
        task_store = LocalTaskStore(lambda: AppSettings())
        task_store._records["writing-task"] = TaskRecord(
            task_id="writing-task", share_text="link", phase="complete", directory=task_dir
        )
        return store, account, script, task_store

    def _seed_structure(self, store: WorkspaceStore, script: dict) -> None:
        raw = store.get_script(script["id"])
        raw["writingState"] = {"structure": {**_structure(), "updatedAt": "2026-09-14T00:00:00Z"}, "content": ""}
        store._write_json(store._script_path(script["id"]), raw)

    def test_account_profile_presets_are_written_on_first_read(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("测试账号", "douyin")

            first = store.read_account_profile(account["id"])
            profiles_path = root / "workspace" / "account-profiles.json"
            persisted = json.loads(profiles_path.read_text(encoding="utf-8"))
            second = store.read_account_profile(account["id"])

        self.assertEqual(first, DEFAULT_ACCOUNT_PROFILE)
        self.assertEqual(second, DEFAULT_ACCOUNT_PROFILE)
        self.assertEqual(persisted, {account["id"]: DEFAULT_ACCOUNT_PROFILE})

    def test_account_memory_defaults_prompts_per_node_and_appends_preferences(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("测试账号", "douyin")

            defaults = store.read_account_memory(account["id"])
            recorded = store.record_writing_prompt(account["id"], "structure", "  按 5 段拆结构  ")
            store.record_writing_prompt(account["id"], "structure", "按 3 段拆结构")
            preferences = store.append_writing_memory(account["id"], "structure", "选题要贴近通勤场景")
            memory = store.read_account_memory(account["id"])

        self.assertEqual(defaults["structure"]["prompt"], DEFAULT_WRITING_PROMPTS["structure"])
        self.assertEqual(defaults["content"]["prompt"], DEFAULT_WRITING_PROMPTS["content"])
        self.assertEqual(defaults["structure"]["preferences"], [])
        self.assertEqual(recorded, "按 5 段拆结构")
        self.assertEqual(memory["structure"]["prompt"], "按 3 段拆结构")
        self.assertEqual([item["text"] for item in memory["structure"]["promptHistory"]], ["按 5 段拆结构", "按 3 段拆结构"])
        self.assertEqual([item["text"] for item in memory["structure"]["preferences"]], ["选题要贴近通勤场景"])
        self.assertEqual([item["text"] for item in preferences], ["选题要贴近通勤场景"])
        self.assertTrue(all(item["createdAt"] for item in memory["structure"]["promptHistory"]))

    def test_account_memory_persists_the_anti_similarity_toggle_per_node(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("测试账号", "douyin")
            memory_path = root / "workspace" / "account-memory.json"

            defaults = store.read_account_memory(account["id"])
            store.record_writing_prompt(account["id"], "content", "写口播脚本", False)
            disabled = store.read_account_memory(account["id"])
            disabled_on_disk = json.loads(memory_path.read_text(encoding="utf-8"))[account["id"]]["content"]["antiSimilarity"]
            # 只保存提示词、不带开关时，沿用上一次的选择。
            store.record_writing_prompt(account["id"], "content", "再短一点的口播脚本")
            carried = store.read_account_memory(account["id"])
            # 结构环节与内容环节各存各的开关。
            store.record_writing_prompt(account["id"], "structure", "按 5 段拆结构", False)
            structure_disabled = store.read_account_memory(account["id"])
            store.record_writing_prompt(account["id"], "content", "写口播脚本", True)
            restored = store.read_account_memory(account["id"])

        self.assertTrue(defaults["structure"]["antiSimilarity"])
        self.assertTrue(defaults["content"]["antiSimilarity"])
        self.assertIs(disabled_on_disk, False)
        self.assertFalse(disabled["content"]["antiSimilarity"])
        self.assertFalse(carried["content"]["antiSimilarity"])
        self.assertFalse(structure_disabled["structure"]["antiSimilarity"])
        self.assertFalse(structure_disabled["content"]["antiSimilarity"])
        self.assertFalse(restored["structure"]["antiSimilarity"])
        self.assertTrue(restored["content"]["antiSimilarity"])

    def test_writing_generation_state_persists_and_running_jobs_are_interrupted_on_recovery(self):
        with TemporaryDirectory() as temp_dir:
            store, _account, script, _task_store = self._linked_fixture(Path(temp_dir))

            started = store.start_writing_generation(script["id"], "writing-job-1", "structure")
            running_snapshot = store.get_writing_status(script["id"])
            interrupted_count = store.interrupt_running_writing_generations()
            generation = store.get_writing_generation(script["id"])

        self.assertEqual(started, {"jobId": "writing-job-1", "status": "running", "node": "structure"})
        self.assertEqual(running_snapshot, {
            "state": {"structure": None, "content": ""},
            "generation": {"jobId": "writing-job-1", "status": "running", "node": "structure"},
        })
        self.assertEqual(interrupted_count, 1)
        self.assertEqual(generation, {
            "jobId": "writing-job-1",
            "status": "interrupted",
            "node": "structure",
            "error": {
                "code": "writing_generation_interrupted",
                "message": "服务重启，脚本生成已中断，请重试。",
            },
        })

    def test_update_stage_allows_completed_link_scripts_and_rejects_others(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store, _account, script, _task_store = self._linked_fixture(root)
            blank_account = store.create_account("空白账号", "douyin")
            blank = store.create_blank_script(blank_account["id"], "空白标题")
            processing = store.create_link_script(blank_account["id"], "processing-task")

            updated = store.update_stage(script["id"], "write")
            with self.assertRaises(ValueError):
                store.update_stage(blank["id"], "write")
            with self.assertRaises(ValueError):
                store.update_stage(processing["id"], "write")

        self.assertEqual(updated["stage"], "write")


class WritingEndpointTest(unittest.TestCase):
    def _linked_fixture(self, root: Path, *, with_transcript: bool = True):
        return WritingWorkspaceTest()._linked_fixture(root, with_transcript=with_transcript)

    def test_writing_state_exposes_state_source_prompts_profile_and_memory(self):
        with TemporaryDirectory() as temp_dir:
            store, _account, script, task_store = self._linked_fixture(Path(temp_dir))
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                with TestClient(main.app) as client:
                    response = client.get(f"/api/scripts/{script['id']}/writing-state")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["state"], {"structure": None, "content": ""})
        self.assertIsNone(payload["generation"])
        self.assertEqual(payload["source"], {"ready": True})
        self.assertEqual(payload["prompts"], {
            "structure": DEFAULT_WRITING_PROMPTS["structure"],
            "content": DEFAULT_WRITING_PROMPTS["content"],
        })
        self.assertEqual(payload["profile"], DEFAULT_ACCOUNT_PROFILE)
        self.assertEqual(payload["memory"]["structure"]["preferences"], [])
        self.assertTrue(payload["memory"]["structure"]["antiSimilarity"])
        self.assertTrue(payload["memory"]["content"]["antiSimilarity"])

    def test_writing_state_reports_transcript_not_ready_without_a_transcript(self):
        with TemporaryDirectory() as temp_dir:
            store, _account, script, task_store = self._linked_fixture(Path(temp_dir), with_transcript=False)
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                with TestClient(main.app) as client:
                    state = client.get(f"/api/scripts/{script['id']}/writing-state")
                    generated = client.post(
                        f"/api/scripts/{script['id']}/writing-generate",
                        json={"node": "structure", "prompt": "拆结构"},
                    )

        self.assertEqual(state.json()["source"], {"ready": False})
        self.assertEqual(generated.status_code, 409)
        self.assertEqual(generated.json()["detail"]["code"], "writing_transcript_pending")

    def test_writing_generate_requires_an_existing_structure_for_content(self):
        with TemporaryDirectory() as temp_dir:
            store, _account, script, task_store = self._linked_fixture(Path(temp_dir))
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                with TestClient(main.app) as client:
                    response = client.post(
                        f"/api/scripts/{script['id']}/writing-generate",
                        json={"node": "content", "prompt": "写脚本"},
                    )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "writing_structure_pending")

    def test_writing_generate_structure_persists_result_prompt_and_memory_injection(self):
        class FakeWritingClient:
            inputs = []

            def __init__(self, *, platform):
                pass

            async def analyze_structure(self, transcript, **kwargs):
                type(self).inputs.append({"transcript": transcript, **kwargs})
                return _structure()

        with TemporaryDirectory() as temp_dir:
            store, _account, script, task_store = self._linked_fixture(Path(temp_dir))
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch(
                "app.main.load_settings", return_value=AppSettings()
            ), patch("app.main.TextClient", FakeWritingClient):
                with TestClient(main.app) as client:
                    started = client.post(
                        f"/api/scripts/{script['id']}/writing-generate",
                        json={"node": "structure", "prompt": "  拆解爆款结构  "},
                    )
                    time.sleep(0.2)
                    completed = client.get(f"/api/scripts/{script['id']}/writing-state")

        self.assertEqual(started.status_code, 202)
        self.assertEqual(started.json()["generation"]["status"], "running")
        self.assertEqual(started.json()["generation"]["node"], "structure")
        self.assertEqual(FakeWritingClient.inputs[0]["transcript"],
                         "这条视频其实不是我拍的，你看到的人确实是我，声音也是我的。\n\n我只是提前把脚本准备好了。")
        self.assertEqual(FakeWritingClient.inputs[0]["system_prompt"], "拆解爆款结构")
        self.assertEqual(FakeWritingClient.inputs[0]["account_profile"], DEFAULT_ACCOUNT_PROFILE)
        self.assertEqual(FakeWritingClient.inputs[0]["memory_preferences"], [])
        self.assertIsNone(completed.json()["generation"])
        self.assertEqual(completed.json()["state"]["structure"]["topic"], "通勤穿搭选题")
        self.assertEqual(len(completed.json()["state"]["structure"]["sections"]), 2)
        self.assertEqual(completed.json()["prompts"]["structure"], "拆解爆款结构")
        memory = completed.json()["memory"]["structure"]
        self.assertEqual([item["text"] for item in memory["promptHistory"]], ["拆解爆款结构"])

    def test_writing_generate_content_uses_structure_profile_and_memory_preferences(self):
        class FakeWritingClient:
            inputs = []

            def __init__(self, *, platform):
                pass

            async def write_content(self, **kwargs):
                type(self).inputs.append(kwargs)
                return "第一段口播。\n\n第二段口播。"

        with TemporaryDirectory() as temp_dir:
            store, account, script, task_store = self._linked_fixture(Path(temp_dir))
            WritingWorkspaceTest()._seed_structure(store, script)
            store.append_writing_memory(account["id"], "content", "多讲具体例子")
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch(
                "app.main.load_settings", return_value=AppSettings()
            ), patch("app.main.TextClient", FakeWritingClient):
                with TestClient(main.app) as client:
                    edited = {"topic": "修改后的选题", "sections": [
                        {"name": "新开头", "purpose": "说明结果", "keyPoint": "先展示成果"}]}
                    saved = client.put(f"/api/scripts/{script['id']}/writing-structure", json=edited)
                    self.assertEqual(saved.status_code, 200)
                    started = client.post(
                        f"/api/scripts/{script['id']}/writing-generate",
                        json={"node": "content", "prompt": "写口播脚本"},
                    )
                    time.sleep(0.2)
                    completed = client.get(f"/api/scripts/{script['id']}/writing-state")

        self.assertEqual(started.status_code, 202)
        self.assertEqual(started.json()["generation"]["node"], "content")
        self.assertEqual(FakeWritingClient.inputs[0]["topic"], "修改后的选题")
        self.assertEqual(FakeWritingClient.inputs[0]["sections"], edited["sections"])
        self.assertEqual(FakeWritingClient.inputs[0]["system_prompt"], "写口播脚本")
        self.assertEqual(FakeWritingClient.inputs[0]["memory_preferences"], ["多讲具体例子"])
        self.assertTrue(FakeWritingClient.inputs[0]["anti_similarity"])
        self.assertEqual(completed.json()["state"]["content"], "第一段口播。\n\n第二段口播。")
        self.assertEqual(completed.json()["state"]["structure"]["topic"], "修改后的选题")

    def test_writing_generate_content_forwards_and_persists_the_anti_similarity_toggle(self):
        class FakeWritingClient:
            inputs = []

            def __init__(self, *, platform):
                pass

            async def write_content(self, **kwargs):
                type(self).inputs.append(kwargs)
                return "重新表达过的口播脚本。"

        with TemporaryDirectory() as temp_dir:
            store, account, script, task_store = self._linked_fixture(Path(temp_dir))
            WritingWorkspaceTest()._seed_structure(store, script)
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch(
                "app.main.load_settings", return_value=AppSettings()
            ), patch("app.main.TextClient", FakeWritingClient):
                with TestClient(main.app) as client:
                    started = client.post(
                        f"/api/scripts/{script['id']}/writing-generate",
                        json={"node": "content", "prompt": "写口播脚本", "antiSimilarity": False},
                    )
                    time.sleep(0.2)
                    state = client.get(f"/api/scripts/{script['id']}/writing-state")
                    persisted = store.read_account_memory(account["id"])

        self.assertEqual(started.status_code, 202)
        self.assertFalse(FakeWritingClient.inputs[0]["anti_similarity"])
        self.assertEqual(state.json()["state"]["content"], "重新表达过的口播脚本。")
        self.assertFalse(state.json()["memory"]["content"]["antiSimilarity"])
        self.assertTrue(state.json()["memory"]["structure"]["antiSimilarity"])
        self.assertFalse(persisted["content"]["antiSimilarity"])

    def test_writing_generate_rejects_a_second_job_while_one_is_running(self):
        class SlowWritingClient:
            def __init__(self, *, platform):
                pass

            async def analyze_structure(self, transcript, **_kwargs):
                await asyncio.sleep(0.3)
                return _structure()

        with TemporaryDirectory() as temp_dir:
            store, _account, script, task_store = self._linked_fixture(Path(temp_dir))
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch(
                "app.main.load_settings", return_value=AppSettings()
            ), patch("app.main.TextClient", SlowWritingClient):
                with TestClient(main.app) as client:
                    started = client.post(
                        f"/api/scripts/{script['id']}/writing-generate",
                        json={"node": "structure", "prompt": "拆结构"},
                    )
                    duplicate = client.post(
                        f"/api/scripts/{script['id']}/writing-generate",
                        json={"node": "structure", "prompt": "拆结构"},
                    )

        self.assertEqual(started.status_code, 202)
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.json()["detail"]["code"], "writing_generation_conflict")

    def test_writing_generate_failure_keeps_existing_structure(self):
        from app.text_service import TextServiceError

        class FailingWritingClient:
            def __init__(self, *, platform):
                pass

            async def analyze_structure(self, transcript, **_kwargs):
                raise TextServiceError("writing_structure_invalid", "模型返回格式无效。")

        with TemporaryDirectory() as temp_dir:
            store, _account, script, task_store = self._linked_fixture(Path(temp_dir))
            WritingWorkspaceTest()._seed_structure(store, script)
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch(
                "app.main.load_settings", return_value=AppSettings()
            ), patch("app.main.TextClient", FailingWritingClient):
                with TestClient(main.app) as client:
                    started = client.post(
                        f"/api/scripts/{script['id']}/writing-generate",
                        json={"node": "structure", "prompt": "拆结构"},
                    )
                    time.sleep(0.2)
                    current = client.get(f"/api/scripts/{script['id']}/writing-state")

        self.assertEqual(started.status_code, 202)
        self.assertEqual(current.json()["generation"]["status"], "failed")
        self.assertEqual(current.json()["generation"]["error"], {
            "code": "writing_structure_invalid", "message": "脚本生成失败，已保留现有结果。",
        })
        self.assertEqual(current.json()["state"]["structure"]["topic"], "通勤穿搭选题")

    def test_writing_memory_requires_explicit_rule_and_rejects_empty_node(self):
        with TemporaryDirectory() as temp_dir:
            store, _account, script, task_store = self._linked_fixture(Path(temp_dir))
            WritingWorkspaceTest()._seed_structure(store, script)
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                with TestClient(main.app) as client:
                    empty_content = client.post(
                        f"/api/scripts/{script['id']}/writing-memory", json={"node": "content", "rule": "开头先提问"}
                    )
                    missing_rule = client.post(
                        f"/api/scripts/{script['id']}/writing-memory", json={"node": "structure"}
                    )
                    self.assertEqual(missing_rule.status_code, 422)
                    for invalid_rule in ("   ", main._writing_structure_memory_text(store.get_writing_state(script["id"])["structure"])):
                        rejected = client.post(
                            f"/api/scripts/{script['id']}/writing-memory",
                            json={"node": "structure", "rule": invalid_rule},
                        )
                        self.assertEqual(rejected.status_code, 400)
                    structure_memory = client.post(
                        f"/api/scripts/{script['id']}/writing-memory", json={"node": "structure", "rule": "开头先提问"}
                    )
                    memory = client.get(f"/api/scripts/{script['id']}/writing-state").json()["memory"]

        self.assertEqual(empty_content.status_code, 409)
        self.assertEqual(empty_content.json()["detail"]["code"], "writing_memory_empty")
        self.assertEqual(structure_memory.status_code, 200)
        self.assertEqual(structure_memory.json()["node"], "structure")
        self.assertEqual("开头先提问", structure_memory.json()["preferences"][0]["text"])
        self.assertEqual(len(memory["structure"]["preferences"]), 1)
        self.assertEqual(memory["content"]["preferences"], memory["structure"]["preferences"])

    def test_structure_edits_persist_without_replacing_content_and_feed_memory(self):
        with TemporaryDirectory() as temp_dir:
            store, _account, script, task_store = self._linked_fixture(Path(temp_dir))
            WritingWorkspaceTest()._seed_structure(store, script)
            store.save_writing_content(script["id"], "保留原正文")
            edited = {"topic": "新选题", "sections": [
                {"name": "新增段", "purpose": "新作用", "keyPoint": "新要点"}]}
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                with TestClient(main.app) as client:
                    url = f"/api/scripts/{script['id']}/writing-structure"
                    saved = client.put(url, json=edited)
                    self.assertEqual(saved.status_code, 200)
                    reloaded = client.get(f"/api/scripts/{script['id']}/writing-state").json()["state"]
                    self.assertEqual(reloaded["structure"]["sections"], edited["sections"])
                    self.assertEqual(reloaded["structure"]["topic"], "新选题")
                    self.assertEqual(reloaded["content"], "保留原正文")
                    memory = client.post(f"/api/scripts/{script['id']}/writing-memory", json={"node": "structure", "rule": "每段只讲一个要点"})
                    self.assertEqual("每段只讲一个要点", memory.json()["preferences"][0]["text"])
                    for bad in ({"topic": " ", "sections": edited["sections"]},
                                {"topic": "新选题", "sections": []},
                                {"topic": "新选题", "sections": [{"name": "段", "purpose": "", "keyPoint": "点"}]}):
                        self.assertEqual(client.put(url, json=bad).status_code, 422)
                    store.start_writing_generation(script["id"], "busy-edit-test", "structure")
                    self.assertEqual(client.put(url, json=edited).status_code, 409)

    def test_writing_content_autosaves_and_blank_scripts_are_rejected(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store, _account, script, task_store = self._linked_fixture(root)
            blank_account = store.create_account("空白账号", "douyin")
            blank = store.create_blank_script(blank_account["id"], "空白标题")
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                with TestClient(main.app) as client:
                    saved = client.put(
                        f"/api/scripts/{script['id']}/writing-content",
                        json={"content": "手写保存的脚本内容。"},
                    )
                    rejected = client.put(
                        f"/api/scripts/{blank['id']}/writing-content", json={"content": "x"}
                    )
                    reloaded = client.get(f"/api/scripts/{script['id']}/writing-state")

        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["state"]["content"], "手写保存的脚本内容。")
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(reloaded.json()["state"]["content"], "手写保存的脚本内容。")

    def test_stage_patch_allows_write_only_for_ready_link_scripts(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store, _account, script, task_store = self._linked_fixture(root)
            blank_account = store.create_account("空白账号", "douyin")
            blank = store.create_blank_script(blank_account["id"], "空白标题")
            processing = store.create_link_script(blank_account["id"], "processing-task")
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                with TestClient(main.app) as client:
                    updated = client.patch(f"/api/scripts/{script['id']}/stage", json={"stage": "write"})
                    blank_response = client.patch(f"/api/scripts/{blank['id']}/stage", json={"stage": "write"})
                    processing_response = client.patch(
                        f"/api/scripts/{processing['id']}/stage", json={"stage": "write"}
                    )
                    unknown = client.patch(f"/api/scripts/{script['id']}/stage", json={"stage": "budget"})

        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["stage"], "write")
        self.assertEqual(blank_response.status_code, 400)
        self.assertEqual(
            blank_response.json()["detail"]["message"],
            "这条脚本还没有可用的原视频文案，先从「拆解视频」加入选题。",
        )
        self.assertEqual(processing_response.status_code, 400)
        self.assertEqual(
            processing_response.json()["detail"]["message"],
            "这条脚本还没有可用的原视频文案，先从「拆解视频」加入选题。",
        )
        self.assertEqual(unknown.status_code, 422)

    def test_writing_generate_rejects_blank_prompt_and_blank_scripts(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store, _account, script, task_store = self._linked_fixture(root)
            blank_account = store.create_account("空白账号", "douyin")
            blank = store.create_blank_script(blank_account["id"], "空白标题")
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                with TestClient(main.app) as client:
                    blank_prompt = client.post(
                        f"/api/scripts/{script['id']}/writing-generate",
                        json={"node": "structure", "prompt": "   "},
                    )
                    link_only = client.post(
                        f"/api/scripts/{blank['id']}/writing-generate",
                        json={"node": "structure", "prompt": "拆结构"},
                    )

        self.assertEqual(blank_prompt.status_code, 422)
        self.assertEqual(link_only.status_code, 400)

    def test_writing_prompt_saves_per_account_node_without_generating(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store, account, script, task_store = self._linked_fixture(root)
            blank_account = store.create_account("空白账号", "douyin")
            blank = store.create_blank_script(blank_account["id"], "空白标题")
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                with TestClient(main.app) as client:
                    saved = client.put(
                        f"/api/scripts/{script['id']}/writing-prompt",
                        json={"node": "structure", "prompt": "  先讲痛点再拆结构  "},
                    )
                    content_saved = client.put(
                        f"/api/scripts/{script['id']}/writing-prompt",
                        json={"node": "content", "prompt": "写口播脚本", "antiSimilarity": False},
                    )
                    blank_prompt = client.put(
                        f"/api/scripts/{script['id']}/writing-prompt",
                        json={"node": "structure", "prompt": "   "},
                    )
                    blank_saved = client.put(
                        f"/api/scripts/{blank['id']}/writing-prompt",
                        json={"node": "content", "prompt": "写内容"},
                    )
                    state = client.get(f"/api/scripts/{script['id']}/writing-state")
                    blank_state = client.get(f"/api/scripts/{blank['id']}/writing-state")

            memory = store.read_account_memory(account["id"])

        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json(), {"node": "structure", "prompt": "先讲痛点再拆结构", "antiSimilarity": True})
        self.assertEqual(content_saved.json(), {"node": "content", "prompt": "写口播脚本", "antiSimilarity": False})
        self.assertEqual(state.json()["prompts"]["structure"], "先讲痛点再拆结构")
        self.assertIsNone(state.json()["generation"])
        self.assertEqual([item["text"] for item in memory["structure"]["promptHistory"]], ["先讲痛点再拆结构"])
        self.assertFalse(memory["content"]["antiSimilarity"])
        self.assertEqual(blank_prompt.status_code, 422)
        # The prompt lives on the account + node, so any script can configure it — the
        # 编辑 stage writes it for scripts that never reach 编写.
        self.assertEqual(blank_saved.status_code, 200)
        self.assertEqual(blank_saved.json()["prompt"], "写内容")
        self.assertEqual(
            blank_state.json()["prompts"]["content"], "写内容",
            "a blank script's account keeps the prompt it configured",
        )


if __name__ == "__main__":
    unittest.main()
