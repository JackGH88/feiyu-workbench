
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
from app.workspace import WorkspaceStore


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


class TitleSettingsTest(unittest.TestCase):
    def test_title_prompt_round_trips_in_its_own_environment_setting(self):
        from app.settings import SettingsUpdate, load_settings, save_settings

        with TemporaryDirectory() as temp_dir:
            env_file = Path(temp_dir) / ".env"
            save_settings(SettingsUpdate(rewriteSystemPrompt="仿写提示词", titleRewriteSystemPrompt="标题提示词"), env_file)
            loaded = load_settings(env_file)

            self.assertEqual(loaded.rewrite_system_prompt, "仿写提示词")
            self.assertEqual(loaded.title_rewrite_system_prompt, "标题提示词")
            self.assertIn('TITLE_REWRITE_SYSTEM_PROMPT="标题提示词"', env_file.read_text(encoding="utf-8"))

    def test_title_settings_endpoint_round_trips_multiline_prompt_without_exposing_secrets(self):
        from app.settings import load_settings, save_settings

        prompt = "第一行标题要求\n第二行保留话题"
        with TemporaryDirectory() as temp_dir:
            env_file = Path(temp_dir) / ".env"
            env_file.write_text("text_service_API_KEY=text_service-secret\nUNRELATED_SETTING=keep\n", encoding="utf-8")
            with patch("app.main.load_settings", side_effect=lambda: load_settings(env_file)), patch(
                "app.main.save_settings", side_effect=lambda values: save_settings(values, env_file)
            ):
                with TestClient(main.app, raise_server_exceptions=False) as client:
                    saved = client.put("/api/title-settings", json={"systemPrompt": prompt})
                    restored = client.get("/api/title-settings")
                    blank = client.put("/api/title-settings", json={"systemPrompt": " \n "})

            self.assertEqual(saved.status_code, 200)
            self.assertEqual(saved.json(), {"systemPrompt": prompt})
            self.assertEqual(restored.json(), {"systemPrompt": prompt})
            self.assertEqual(blank.status_code, 422)
            self.assertFalse(hasattr(load_settings(env_file), "text_service_api_key"))
            self.assertIn("text_service_API_KEY=text_service-secret", env_file.read_text(encoding="utf-8"))
            self.assertIn("TITLE_REWRITE_SYSTEM_PROMPT=\"第一行标题要求\\n第二行保留话题\"", env_file.read_text(encoding="utf-8"))
            self.assertNotIn("text_service-secret", saved.text)
            self.assertNotIn("text_service-secret", restored.text)

    def test_title_settings_endpoint_preserves_quotes_backslashes_equals_and_newlines_exactly(self):
        from app.settings import load_settings, save_settings

        prompts = [
            '"标题必须保留双引号"',
            "'标题必须保留单引号'",
            r"保留反斜杠\\和等号=value",
            "第一行=保留\n第二行\\也保留",
        ]
        with TemporaryDirectory() as temp_dir:
            env_file = Path(temp_dir) / ".env"
            env_file.write_text("text_service_API_KEY=text_service-secret\nUNRELATED_SETTING=keep\n", encoding="utf-8")
            with patch("app.main.load_settings", side_effect=lambda: load_settings(env_file)), patch(
                "app.main.save_settings", side_effect=lambda values: save_settings(values, env_file)
            ):
                with TestClient(main.app) as client:
                    for prompt in prompts:
                        saved = client.put("/api/title-settings", json={"systemPrompt": prompt})
                        restored = client.get("/api/title-settings")
                        self.assertEqual(saved.json(), {"systemPrompt": prompt})
                        self.assertEqual(restored.json(), {"systemPrompt": prompt})

            persisted = env_file.read_text(encoding="utf-8")
            self.assertIn('TITLE_REWRITE_SYSTEM_PROMPT="第一行=保留\\n第二行\\\\也保留"', persisted)
            self.assertFalse(hasattr(load_settings(env_file), "text_service_api_key"))
            self.assertIn("text_service_API_KEY=text_service-secret", env_file.read_text(encoding="utf-8"))


class text_serviceTitleGenerationTest(unittest.IsolatedAsyncioTestCase):
    async def test_generate_cover_titles_requests_flash_json_and_returns_display_text(self):
        from app.text_service import TextClient

        client = FakeAsyncClient({"choices": [{"message": {"content": json.dumps({
            "mainTitle": "通勤显瘦穿搭",
            "subtitle": "三套不费力搭配思路",
        })}}]})

        result = await make_text_client(client).generate_cover_titles(
            title="春日通勤穿搭分享"
        )

        self.assertEqual(result, {"mainTitle": "通勤显瘦穿搭", "subtitle": "三套不费力搭配思路"})
        request = client.requests[0][1]["json"]
        self.assertEqual(request["model"], "text-default")
        self.assertEqual(request["response_format"], {"type": "json_object"})
        self.assertEqual(request["messages"][-1], {"role": "user", "content": "春日通勤穿搭分享"})

    async def test_generate_cover_titles_rejects_overlong_or_multiline_fields(self):
        from app.text_service import TextClient, TextServiceError

        client = FakeAsyncClient({"choices": [{"message": {"content": json.dumps({
            "mainTitle": "超过十二个字的封面主标题内容",
            "subtitle": "包含\n换行的副标题",
        })}}]})

        with self.assertRaises(TextServiceError) as raised:
            await make_text_client(client).generate_cover_titles(title="原标题")

        self.assertEqual(raised.exception.code, "cover_title_generation_invalid")

    async def test_generate_titles_requests_structured_json_and_returns_three_candidates_per_platform(self):
        from app.text_service import TextClient

        client = FakeAsyncClient({"choices": [{"message": {"content": json.dumps({
            "douyin": [
                {"title": "春日通勤穿搭", "description": "三套显瘦通勤穿搭分享。", "topics": ["#通勤穿搭", "#春日穿搭"]},
                {"title": "上班族显瘦搭配", "description": "上班也能轻松好看。", "topics": ["#上班穿搭"]},
                {"title": "三套不费力通勤装", "description": "日常通勤搭配灵感。", "topics": ["#穿搭灵感"]},
            ],
            "channels": [
                {"shortTitle": "春日通勤穿搭", "description": "三套显瘦通勤穿搭分享。", "topics": ["#通勤穿搭"]},
                {"shortTitle": "上班显瘦搭配", "description": "上班也能轻松好看。", "topics": ["#上班穿搭"]},
                {"shortTitle": "通勤装搭配灵感", "description": "日常通勤搭配灵感。", "topics": ["#穿搭灵感"]},
            ],
        })}}]})

        result = await make_text_client(client).generate_titles(
            title="通勤穿搭", topics=["#职场"], system_prompt=AppSettings().title_rewrite_system_prompt
        )

        self.assertEqual([item["id"] for item in result["douyin"]], ["candidate-1", "candidate-2", "candidate-3"])
        self.assertEqual(result["douyin"][0]["description"], "")
        self.assertEqual(result["channels"][0]["shortTitle"], "春日通勤穿搭")
        request = client.requests[0][1]["json"]
        self.assertEqual(request["model"], "text-default")
        self.assertEqual(request["response_format"], {"type": "json_object"})
        self.assertNotIn("仿写稿", request["messages"][0]["content"])
        self.assertEqual(json.loads(request["messages"][1]["content"]), {
            "originalTitle": "通勤穿搭",
            "originalTopics": ["#职场"],
        })

    async def test_generate_titles_rejects_invalid_platform_candidate_response(self):
        from app.text_service import TextClient, TextServiceError

        client = FakeAsyncClient({"choices": [{"message": {"content": json.dumps({
            "douyin": [{"title": "只有一个", "description": "描述", "topics": []}],
            "channels": [
                {"shortTitle": "这是超过三十个字的短标题用于验证模型格式必须被严格拒绝", "description": "描述", "topics": []},
                {"shortTitle": "第二条", "description": "描述", "topics": []},
                {"shortTitle": "第三条", "description": "描述", "topics": []},
            ],
        })}}]})

        with self.assertRaises(TextServiceError) as raised:
            await make_text_client(client).generate_titles(
                title="原标题", topics=[], system_prompt="写标题"
            )

        self.assertEqual(raised.exception.code, "title_generation_invalid")


class TitleEndpointTest(unittest.TestCase):
    def test_cover_title_source_prefers_douyin_publish_draft_then_channels(self):
        source = main._cover_title_source({"titleState": {"platforms": {
            "douyin": {"publishDraft": {"title": "抖音发布标题"}},
            "channels": {"publishDraft": {"shortTitle": "视频号短标题"}},
        }}})
        fallback = main._cover_title_source({"titleState": {"platforms": {
            "douyin": {"publishDraft": {"title": "  "}},
            "channels": {"publishDraft": {"shortTitle": "视频号短标题"}},
        }}})

        self.assertEqual(source, "抖音发布标题")
        self.assertEqual(fallback, "视频号短标题")

    def test_cover_title_generation_endpoint_returns_async_result_without_exposing_source_title(self):
        class FakeCoverTitleClient:
            requested_titles = []

            def __init__(self, *, platform):
                pass

            async def generate_cover_titles(self, *, title):
                self.requested_titles.append(title)
                return {"mainTitle": "通勤显瘦穿搭", "subtitle": "三套不费力搭配思路"}

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("测试账号", "both")
            script = store.create_blank_script(account["id"], "原始标题")
            stored = store.get_script(script["id"])
            stored["titleState"] = {"platforms": {
                "douyin": {"candidates": [], "selectedId": "candidate-1", "publishDraft": {"title": "抖音发布标题", "description": "描述", "topics": []}},
                "channels": {"candidates": [], "selectedId": "candidate-1", "publishDraft": {"shortTitle": "视频号短标题", "description": "描述", "topics": []}},
            }}
            store._write_json(store._script_path(script["id"]), stored)
            with patch("app.main.workspace_store", store), patch(
                "app.main.load_settings", return_value=AppSettings()
            ), patch("app.main.TextClient", FakeCoverTitleClient):
                with TestClient(main.app) as client:
                    started = client.post(f"/api/scripts/{script['id']}/cover-title-generate")
                    time.sleep(0.05)
                    completed = client.get("/api/cover-title-jobs/" + started.json()["jobId"])

        self.assertEqual(started.status_code, 202)
        self.assertEqual(FakeCoverTitleClient.requested_titles, ["抖音发布标题"])
        self.assertEqual(completed.json(), {
            "jobId": started.json()["jobId"], "status": "success",
            "result": {"mainTitle": "通勤显瘦穿搭", "subtitle": "三套不费力搭配思路"}, "error": {},
        })

    def test_cover_title_generation_requires_a_saved_publish_title(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("测试账号", "douyin")
            script = store.create_blank_script(account["id"], "原始标题")
            with patch("app.main.workspace_store", store):
                with TestClient(main.app) as client:
                    response = client.post(f"/api/scripts/{script['id']}/cover-title-generate")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], {
            "code": "cover_title_source_required", "message": "请先在标题阶段生成并确认发布标题。",
        })

    def test_title_source_stops_hashtags_at_chinese_punctuation_and_slashes(self):
        source = main._title_source({"title": "春日通勤 #职场穿搭，显瘦又舒服。#通勤／今日推荐 #上班穿搭"})

        self.assertEqual(source, {
            "title": "春日通勤，显瘦又舒服。／今日推荐",
            "topics": ["#职场穿搭", "#通勤", "#上班穿搭"],
        })

    def _linked_fixture(self, root: Path):
        download_dir = root / "downloads"
        task_dir = download_dir / "title-task"
        task_dir.mkdir(parents=True)
        (task_dir / "video.json").write_text(json.dumps({"title": "春日通勤穿搭 #职场穿搭 #通勤"}, ensure_ascii=False), encoding="utf-8")
        (task_dir / "rewrite.json").write_text(json.dumps({"content": "这里是保存过的仿写稿。"}, ensure_ascii=False), encoding="utf-8")
        store = WorkspaceStore(root / "workspace", download_dir)
        account = store.create_account("测试账号", "douyin")
        script = store.create_link_script(account["id"], "title-task")
        store.mark_link_script(script["id"], "ready")
        task_store = LocalTaskStore(lambda: AppSettings())
        task_store._records["title-task"] = TaskRecord(
            task_id="title-task", share_text="link", phase="complete", directory=task_dir
        )
        return store, script, task_store

    def test_title_generation_state_persists_and_running_jobs_are_interrupted_on_recovery(self):
        with TemporaryDirectory() as temp_dir:
            store, script, _task_store = self._linked_fixture(Path(temp_dir))

            started = store.start_title_generation(script["id"], "title-job-1")
            running_snapshot = store.get_title_status(script["id"])
            interrupted_count = store.interrupt_running_title_generations()
            generation = store.get_title_generation(script["id"])

        self.assertEqual(started["status"], "running")
        self.assertEqual(started["jobId"], "title-job-1")
        self.assertEqual(running_snapshot, {"state": None, "generation": {"jobId": "title-job-1", "status": "running"}})
        self.assertEqual(interrupted_count, 1)
        self.assertEqual(generation, {
            "jobId": "title-job-1",
            "status": "interrupted",
            "error": {
                "code": "title_generation_interrupted",
                "message": "服务重启，标题生成已中断，请重试。",
            },
        })

    def test_title_generation_starts_background_job_and_exposes_persisted_progress(self):
        generated = {
            "douyin": [
                {"id": "candidate-1", "title": "标题一", "description": "描述一", "topics": []},
                {"id": "candidate-2", "title": "标题二", "description": "描述二", "topics": []},
                {"id": "candidate-3", "title": "标题三", "description": "描述三", "topics": []},
            ],
            "channels": [
                {"id": "candidate-1", "shortTitle": "短标题一", "description": "描述一", "topics": []},
                {"id": "candidate-2", "shortTitle": "短标题二", "description": "描述二", "topics": []},
                {"id": "candidate-3", "shortTitle": "短标题三", "description": "描述三", "topics": []},
            ],
        }

        class SlowTitleClient:
            def __init__(self, *, platform):
                pass

            async def generate_titles(self, **_kwargs):
                await asyncio.sleep(0.1)
                return generated

        with TemporaryDirectory() as temp_dir:
            store, script, task_store = self._linked_fixture(Path(temp_dir))
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch(
                "app.main.load_settings", return_value=AppSettings()
            ), patch("app.main.TextClient", SlowTitleClient):
                with TestClient(main.app) as client:
                    started = client.post(f"/api/scripts/{script['id']}/title-generate")
                    running = client.get(f"/api/scripts/{script['id']}/title-state")
                    duplicate = client.post(f"/api/scripts/{script['id']}/title-generate")
                    time.sleep(0.2)
                    completed = client.get(f"/api/scripts/{script['id']}/title-state")

        self.assertEqual(started.status_code, 202)
        self.assertEqual(started.json()["generation"]["status"], "running")
        self.assertEqual(running.json()["state"], None)
        self.assertEqual(running.json()["generation"]["status"], "running")
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.json()["detail"]["code"], "title_generation_conflict")
        self.assertIsNone(completed.json()["generation"])
        self.assertEqual(completed.json()["state"]["platforms"]["douyin"]["candidates"], generated["douyin"])

    def test_title_endpoints_derive_link_source_persist_state_and_protect_custom_publish_draft(self):
        generated = {
            "douyin": [
                {"id": "candidate-1", "title": "春日通勤三套穿搭", "description": "第一条抖音描述", "topics": ["#通勤穿搭"]},
                {"id": "candidate-2", "title": "上班显瘦搭配", "description": "第二条抖音描述", "topics": ["#职场穿搭"]},
                {"id": "candidate-3", "title": "不会出错的通勤装", "description": "第三条抖音描述", "topics": ["#春日穿搭"]},
            ],
            "channels": [
                {"id": "candidate-1", "shortTitle": "通勤三套穿搭", "description": "第一条视频号描述", "topics": ["#通勤穿搭"]},
                {"id": "candidate-2", "shortTitle": "显瘦通勤搭配", "description": "第二条视频号描述", "topics": ["#职场穿搭"]},
                {"id": "candidate-3", "shortTitle": "通勤搭配灵感", "description": "第三条视频号描述", "topics": ["#春日穿搭"]},
            ],
        }
        regenerated = {
            "douyin": [
                {"id": "candidate-1", "title": "新版候选一", "description": "新版抖音描述一", "topics": ["#新版"]},
                {"id": "candidate-2", "title": "新版候选二", "description": "新版抖音描述二", "topics": ["#新版"]},
                {"id": "candidate-3", "title": "新版候选三", "description": "新版抖音描述三", "topics": ["#新版"]},
            ],
            "channels": [
                {"id": "candidate-1", "shortTitle": "视频号新版一", "description": "新版视频号描述一", "topics": ["#新版"]},
                {"id": "candidate-2", "shortTitle": "视频号新版二", "description": "新版视频号描述二", "topics": ["#新版"]},
                {"id": "candidate-3", "shortTitle": "视频号新版三", "description": "新版视频号描述三", "topics": ["#新版"]},
            ],
        }

        class FakeTitleClient:
            inputs = []
            calls = 0

            def __init__(self, *, platform):
                pass

            async def generate_titles(self, **kwargs):
                type(self).inputs.append(kwargs)
                value = generated if type(self).calls == 0 else regenerated
                type(self).calls += 1
                return value

        with TemporaryDirectory() as temp_dir:
            store, script, task_store = self._linked_fixture(Path(temp_dir))
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch(
                "app.main.load_settings", return_value=AppSettings(title_rewrite_system_prompt="写标题")
            ), patch("app.main.TextClient", FakeTitleClient):
                with TestClient(main.app) as client:
                    initial = client.get(f"/api/scripts/{script['id']}/title-state")
                    generated_response = client.post(f"/api/scripts/{script['id']}/title-generate")
                    generated_current = client.get(f"/api/scripts/{script['id']}/title-state")
                    selected = client.patch(f"/api/scripts/{script['id']}/title-selection", json={"platform": "douyin", "candidateId": "candidate-2"})
                    customized = client.put(
                        f"/api/scripts/{script['id']}/publish-draft", json={"platform": "douyin", "title": "我自己写的标题", "description": "自定义抖音描述", "topics": ["#自定义"]}
                    )
                    regenerated_response = client.post(f"/api/scripts/{script['id']}/title-generate")
                    regenerated_current = client.get(f"/api/scripts/{script['id']}/title-state")

            self.assertEqual(initial.status_code, 200)
            self.assertEqual(initial.json(), {
                "state": None,
                "source": {"title": "春日通勤穿搭", "topics": ["#职场穿搭", "#通勤"]},
                "sourceReady": True,
                "generation": None,
            })
            self.assertEqual(generated_response.status_code, 202)
            generated_state = generated_current.json()["state"]
            self.assertEqual(len(generated_state["platforms"]["douyin"]["candidates"]), 3)
            self.assertEqual(len(generated_state["platforms"]["channels"]["candidates"]), 3)
            self.assertEqual(generated_state["platforms"]["douyin"]["selectedId"], "candidate-1")
            self.assertEqual(generated_state["platforms"]["channels"]["publishDraft"], {
                "shortTitle": "通勤三套穿搭", "description": "第一条视频号描述", "topics": ["#通勤穿搭"], "isCustomized": False
            })
            self.assertEqual(FakeTitleClient.inputs[0], {
                "title": "春日通勤穿搭", "topics": ["#职场穿搭", "#通勤"], "system_prompt": "写标题"
            })
            self.assertEqual(selected.json()["state"]["platforms"]["douyin"]["publishDraft"]["title"], "上班显瘦搭配")
            self.assertEqual(customized.json()["state"]["platforms"]["douyin"]["publishDraft"], {
                "title": "我自己写的标题", "description": "自定义抖音描述", "topics": ["#自定义"], "isCustomized": True
            })
            self.assertEqual(regenerated_response.status_code, 202)
            regenerated_state = regenerated_current.json()["state"]
            self.assertEqual(regenerated_state["platforms"]["douyin"]["publishDraft"], customized.json()["state"]["platforms"]["douyin"]["publishDraft"])
            self.assertEqual(regenerated_state["platforms"]["channels"]["publishDraft"]["shortTitle"], "视频号新版一")

    def test_blank_script_generation_uses_its_title_without_saved_content(self):
        generated = {
            "douyin": [
                {"id": "candidate-1", "title": "空白稿标题一", "description": "描述一", "topics": []},
                {"id": "candidate-2", "title": "空白稿标题二", "description": "描述二", "topics": []},
                {"id": "candidate-3", "title": "空白稿标题三", "description": "描述三", "topics": []},
            ],
            "channels": [
                {"id": "candidate-1", "shortTitle": "空白稿一", "description": "描述一", "topics": []},
                {"id": "candidate-2", "shortTitle": "空白稿二", "description": "描述二", "topics": []},
                {"id": "candidate-3", "shortTitle": "空白稿三", "description": "描述三", "topics": []},
            ],
        }

        class FakeTitleClient:
            received = None

            def __init__(self, *, platform):
                pass

            async def generate_titles(self, **kwargs):
                type(self).received = kwargs
                return generated

        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("测试账号", "both")
            script = store.create_blank_script(account["id"], "空白标题")
            with patch("app.main.workspace_store", store), patch(
                "app.main.load_settings", return_value=AppSettings()
            ), patch("app.main.TextClient", FakeTitleClient):
                with TestClient(main.app) as client:
                    initial = client.get(f"/api/scripts/{script['id']}/title-state")
                    generated_response = client.post(f"/api/scripts/{script['id']}/title-generate")

        self.assertEqual(initial.json(), {"state": None, "source": None, "sourceReady": True, "generation": None})
        self.assertEqual(generated_response.status_code, 202)
        self.assertEqual(FakeTitleClient.received["title"], "空白标题")
        self.assertEqual(FakeTitleClient.received["topics"], [])
        self.assertNotIn("rewrite", FakeTitleClient.received)

    def test_link_script_generates_from_downloaded_title_before_transcription_finishes(self):
        generated = {
            "douyin": [
                {"id": "candidate-1", "title": "标题一", "description": "描述一", "topics": []},
                {"id": "candidate-2", "title": "标题二", "description": "描述二", "topics": []},
                {"id": "candidate-3", "title": "标题三", "description": "描述三", "topics": []},
            ],
            "channels": [
                {"id": "candidate-1", "shortTitle": "短标题一", "description": "描述一", "topics": []},
                {"id": "candidate-2", "shortTitle": "短标题二", "description": "描述二", "topics": []},
                {"id": "candidate-3", "shortTitle": "短标题三", "description": "描述三", "topics": []},
            ],
        }

        class FakeTitleClient:
            received = None

            def __init__(self, *, platform):
                pass

            async def generate_titles(self, **kwargs):
                type(self).received = kwargs
                return generated

        with TemporaryDirectory() as temp_dir:
            store, script, task_store = self._linked_fixture(Path(temp_dir))
            task_store._records["title-task"].phase = "preparing_audio"
            store.mark_link_script(script["id"], "processing")
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch(
                "app.main.load_settings", return_value=AppSettings()
            ), patch("app.main.TextClient", FakeTitleClient):
                with TestClient(main.app) as client:
                    state = client.get(f"/api/scripts/{script['id']}/title-state")
                    generated_response = client.post(f"/api/scripts/{script['id']}/title-generate")

        self.assertEqual(state.json()["sourceReady"], True)
        self.assertEqual(generated_response.status_code, 202)
        self.assertEqual(FakeTitleClient.received, {
            "title": "春日通勤穿搭",
            "topics": ["#职场穿搭", "#通勤"],
            "system_prompt": AppSettings().title_rewrite_system_prompt,
        })

    def test_link_script_rejects_title_generation_before_downloaded_metadata_exists(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("测试账号", "douyin")
            script = store.create_link_script(account["id"], "pending-title-task")
            task_store = LocalTaskStore(lambda: AppSettings())
            task_store._records["pending-title-task"] = TaskRecord(
                task_id="pending-title-task", share_text="link", phase="downloading"
            )
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                with TestClient(main.app) as client:
                    state = client.get(f"/api/scripts/{script['id']}/title-state")
                    generated_response = client.post(f"/api/scripts/{script['id']}/title-generate")

        self.assertEqual(state.json()["sourceReady"], False)
        self.assertEqual(generated_response.status_code, 409)
        self.assertEqual(generated_response.json()["detail"]["code"], "title_source_pending")

    def test_invalid_title_generation_leaves_existing_state_intact(self):
        from app.text_service import TextServiceError

        candidates = {
            "douyin": [
                {"id": "candidate-1", "title": "已有标题一", "description": "描述一", "topics": []},
                {"id": "candidate-2", "title": "已有标题二", "description": "描述二", "topics": []},
                {"id": "candidate-3", "title": "已有标题三", "description": "描述三", "topics": []},
            ],
            "channels": [
                {"id": "candidate-1", "shortTitle": "视频号一", "description": "描述一", "topics": []},
                {"id": "candidate-2", "shortTitle": "视频号二", "description": "描述二", "topics": []},
                {"id": "candidate-3", "shortTitle": "视频号三", "description": "描述三", "topics": []},
            ],
        }

        class FakeTitleClient:
            calls = 0

            def __init__(self, *, platform):
                pass

            async def generate_titles(self, **kwargs):
                type(self).calls += 1
                if type(self).calls == 1:
                    return candidates
                raise TextServiceError("title_generation_invalid", "模型返回格式无效。")

        with TemporaryDirectory() as temp_dir:
            store, script, task_store = self._linked_fixture(Path(temp_dir))
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch(
                "app.main.load_settings", return_value=AppSettings()
            ), patch("app.main.TextClient", FakeTitleClient):
                with TestClient(main.app) as client:
                    initial = client.post(f"/api/scripts/{script['id']}/title-generate")
                    failed = client.post(f"/api/scripts/{script['id']}/title-generate")
                    current = client.get(f"/api/scripts/{script['id']}/title-state")

        self.assertEqual(initial.status_code, 202)
        self.assertEqual(failed.status_code, 202)
        self.assertEqual(current.json()["generation"], {
            "jobId": current.json()["generation"]["jobId"],
            "status": "failed",
            "error": {"code": "title_generation_failed", "message": "标题生成失败，已保留现有结果。"},
        })
        self.assertEqual(current.json()["state"]["platforms"]["douyin"]["candidates"], candidates["douyin"])
        self.assertEqual(current.json()["state"]["platforms"]["channels"]["candidates"], candidates["channels"])

    def test_publish_draft_rejects_an_oversized_topic_before_touching_script_state(self):
        with TestClient(main.app) as client:
            response = client.put(
                "/api/scripts/missing-script/publish-draft",
                json={"title": "可发布标题", "topics": ["#" + "x" * 80]},
            )

        self.assertEqual(response.status_code, 422)

    def test_restore_selected_title_replaces_a_custom_publish_draft(self):
        candidates = {
            "douyin": [
                {"id": "candidate-1", "title": "候选一", "description": "描述一", "topics": ["#一"]},
                {"id": "candidate-2", "title": "候选二", "description": "描述二", "topics": ["#二"]},
                {"id": "candidate-3", "title": "候选三", "description": "描述三", "topics": ["#三"]},
            ],
            "channels": [
                {"id": "candidate-1", "shortTitle": "视频号一", "description": "描述一", "topics": ["#一"]},
                {"id": "candidate-2", "shortTitle": "视频号二", "description": "描述二", "topics": ["#二"]},
                {"id": "candidate-3", "shortTitle": "视频号三", "description": "描述三", "topics": ["#三"]},
            ],
        }

        class FakeTitleClient:
            def __init__(self, *, platform):
                pass

            async def generate_titles(self, **_kwargs):
                return candidates

        with TemporaryDirectory() as temp_dir:
            store, script, task_store = self._linked_fixture(Path(temp_dir))
            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch(
                "app.main.load_settings", return_value=AppSettings()
            ), patch("app.main.TextClient", FakeTitleClient):
                with TestClient(main.app) as client:
                    client.post(f"/api/scripts/{script['id']}/title-generate")
                    for _ in range(100):
                        current = client.get(f"/api/scripts/{script['id']}/title-state").json()
                        if current["generation"] is None:
                            break
                        time.sleep(0.01)
                    self.assertIsNone(current["generation"])
                    selected = client.patch(f"/api/scripts/{script['id']}/title-selection", json={"platform": "douyin", "candidateId": "candidate-2"})
                    self.assertEqual(selected.status_code, 200)
                    client.put(
                        f"/api/scripts/{script['id']}/publish-draft",
                        json={"platform": "douyin", "title": "自定义发布标题", "description": "自定义描述", "topics": ["#自定义"]},
                    )
                    restored = client.post(f"/api/scripts/{script['id']}/publish-draft/restore-selected-title", json={"platform": "douyin"})

        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.json()["state"]["platforms"]["douyin"]["publishDraft"], {
            "title": "候选二", "description": "", "topics": ["#二"], "isCustomized": False,
        })

    def test_title_state_lazily_migrates_legacy_douyin_state_without_losing_custom_draft(self):
        with TemporaryDirectory() as temp_dir:
            store, script, _task_store = self._linked_fixture(Path(temp_dir))
            legacy_state = {
                "candidates": [
                    {"id": "candidate-1", "title": "旧标题一", "topics": ["#一"]},
                    {"id": "candidate-2", "title": "旧标题二", "topics": ["#二"]},
                    {"id": "candidate-3", "title": "旧标题三", "topics": ["#三"]},
                ],
                "selectedId": "candidate-2",
                "publishDraft": {"title": "旧自定义标题", "topics": ["#自定义"], "isCustomized": True},
            }
            raw = store.get_script(script["id"])
            raw["titleState"] = legacy_state
            store._write_json(store._script_path(script["id"]), raw)

            migrated = store.get_title_state(script["id"])

        self.assertEqual(migrated["platforms"]["douyin"]["selectedId"], "candidate-2")
        self.assertEqual(migrated["platforms"]["douyin"]["publishDraft"], {
            "title": "旧自定义标题", "description": "", "topics": ["#自定义"], "isCustomized": True,
        })
        self.assertEqual(migrated["platforms"]["channels"], {"candidates": [], "selectedId": None, "publishDraft": None})

    def test_platform_specific_publish_draft_validation_rejects_unknown_platform_and_wrong_fields(self):
        with TestClient(main.app) as client:
            unknown = client.put(
                "/api/scripts/missing-script/publish-draft",
                json={"platform": "other", "title": "标题", "description": "描述", "topics": []},
            )
            missing_short_title = client.put(
                "/api/scripts/missing-script/publish-draft",
                json={"platform": "channels", "description": "描述", "topics": []},
            )
            oversized_description = client.put(
                "/api/scripts/missing-script/publish-draft",
                json={"platform": "douyin", "title": "标题", "description": "x" * 2001, "topics": []},
            )

        self.assertEqual(unknown.status_code, 422)
        self.assertEqual(missing_short_title.status_code, 422)
        self.assertEqual(oversized_description.status_code, 422)

    def test_channels_publish_draft_rejects_blank_description_before_the_workspace_is_changed(self):
        with TestClient(main.app) as client:
            response = client.put(
                "/api/scripts/missing-script/publish-draft",
                json={"platform": "channels", "shortTitle": "标题", "description": "   ", "topics": []},
            )

        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
