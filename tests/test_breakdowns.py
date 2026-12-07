import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from app.text_service import TextServiceError
import app.main as main
from app.main import app
from app.tasks import LocalTaskStore
from app.workspace import WorkspaceStore


WEEK = "2026-09-14"
ANALYSIS = {
    "topic": "用 AI 把一周工作资料整理成可复用模板",
    "audience": "每天处理大量资料、又被整理拖住的职场人",
    "hook": "开头先抛出「你以为在整理资料，其实在重复劳动」，用反常识制造停留。",
    "sections": [
        {"name": "开场钩子", "purpose": "建立反常识悬念", "keyPoint": "整理不是勤快，是没建模板"},
        {"name": "方法演示", "purpose": "给出可复制的步骤", "keyPoint": "三步把资料变成模板"},
    ],
}


class BreakdownStoreTest(unittest.TestCase):
    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        root = Path(self._temp_dir.name)
        self.workspace_dir = root / "workspace"
        self.store = WorkspaceStore(self.workspace_dir, root / "downloads")
        self.account = self.store.create_account("账号", "both")
        self.other_account = self.store.create_account("另一个账号", "both")

    def tearDown(self):
        self._temp_dir.cleanup()

    def test_records_persist_per_account_and_reuse_one_task(self):
        created = self.store.create_breakdown(self.account["id"], "task-1", "https://v.douyin.com/x")
        reopened = WorkspaceStore(self.workspace_dir, Path(self._temp_dir.name) / "downloads")
        listed = reopened.list_breakdowns(self.account["id"])["items"]
        duplicated = reopened.create_breakdown(self.account["id"], "task-1", "https://v.douyin.com/x")

        self.assertEqual(created["analysisStatus"], "idle")
        self.assertIsNone(created["analysis"])
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["taskId"], "task-1")
        self.assertEqual(listed[0]["shareText"], "https://v.douyin.com/x")
        self.assertEqual(duplicated["id"], created["id"])
        self.assertEqual(reopened.list_breakdowns(self.other_account["id"])["items"], [])

    def test_legacy_titles_resolve_from_cached_video_in_list_and_detail(self):
        record = self.store.create_breakdown(self.account["id"], "legacy-task", "https://www.iesdouyin.com/share/video/123456/?x=1")
        (self.workspace_dir / "monitor-data.json").write_text(json.dumps({"works": {
            "123456": {"id": "123456", "title": "原视频的真实标题", "shareUrl": "https://www.douyin.com/video/123456"}
        }}), encoding="utf-8")
        self.assertEqual(self.store.list_breakdowns(self.account["id"])["items"][0]["title"], "原视频的真实标题")
        self.assertEqual(self.store.get_breakdown(record["id"])["title"], "原视频的真实标题")
        self.store.rename_breakdown(record["id"], "显式传入的视频标题")
        self.assertEqual(self.store.get_breakdown(record["id"])["title"], "显式传入的视频标题")

    def test_title_can_be_recovered_from_douyin_share_caption(self):
        share = "7.66 05/20 sEu:/ W@m.da :6pm Agent时代，复刻视频！# AI工具 https://v.douyin.com/example/ 复制此链接，打开Dou音搜索，直接观看视频！"
        record = self.store.create_breakdown(self.account["id"], "caption-task", share)
        self.assertEqual(record["title"], "Agent时代，复刻视频！# AI工具")
        plain_link = self.store.create_breakdown(self.account["id"], "plain-task", "https://v.douyin.com/example/")
        self.assertEqual(plain_link["title"], "")

    def test_legacy_titles_resolve_from_local_video_metadata(self):
        record = self.store.create_breakdown(self.account["id"], "local-task")
        directory = Path(self._temp_dir.name) / "downloads" / "local-task"
        directory.mkdir(parents=True)
        (directory / "video.json").write_text(json.dumps({"title": "素材标题"}), encoding="utf-8")
        self.assertEqual(self.store.list_breakdowns(self.account["id"])["items"][0]["title"], "素材标题")

    def test_records_reject_an_unsafe_task_id_and_unknown_records(self):
        with self.assertRaisesRegex(ValueError, "拆解任务标识无效"):
            self.store.create_breakdown(self.account["id"], "../escape")
        with self.assertRaisesRegex(KeyError, "拆解记录不存在"):
            self.store.get_breakdown("missing")
        with self.assertRaisesRegex(ValueError, "账号不存在"):
            self.store.list_breakdowns("missing-account")

    def test_analysis_must_be_complete_before_it_is_stored(self):
        record = self.store.create_breakdown(self.account["id"], "task-1")
        partial = {**ANALYSIS}
        partial.pop("audience")

        with self.assertRaisesRegex(ValueError, "拆解分析结果无效"):
            self.store.save_breakdown_analysis(record["id"], partial)
        with self.assertRaisesRegex(ValueError, "拆解分析结果无效"):
            self.store.save_breakdown_analysis(record["id"], {**ANALYSIS, "sections": []})
        self.assertIsNone(self.store.get_breakdown(record["id"])["analysis"])

        saved = self.store.save_breakdown_analysis(record["id"], ANALYSIS)
        self.assertEqual(saved["analysisStatus"], "complete")
        self.assertEqual(saved["analysis"]["topic"], ANALYSIS["topic"])
        self.assertEqual(len(saved["analysis"]["sections"]), 2)

    def test_deleting_a_record_keeps_its_topic_and_linked_script(self):
        record = self.store.create_breakdown(self.account["id"], "task-1", "https://v.douyin.com/x")
        topic = self.store.create_topic(self.account["id"], {"title": "拆解出来的选题", "weekStart": WEEK})
        self.store.link_breakdown_topic(record["id"], topic["id"])
        script = self.store.create_script_from_topic(topic["id"])["script"]

        self.store.delete_breakdown(record["id"])

        self.assertEqual(self.store.list_breakdowns(self.account["id"])["items"], [])
        self.assertEqual(self.store.list_topics(self.account["id"])["items"][0]["id"], topic["id"])
        self.assertEqual(self.store.get_script(script["id"])["breakdownId"], record["id"])

    def test_a_topic_from_a_breakdown_keeps_its_reference_transcript(self):
        record = self.store.create_breakdown(self.account["id"], "task-1")
        topic = self.store.create_topic(self.account["id"], {"title": "带拆解的选题", "weekStart": WEEK})
        unrelated = self.store.create_topic(self.account["id"], {"title": "手动选题", "weekStart": WEEK})
        self.store.link_breakdown_topic(record["id"], topic["id"])

        linked_script = self.store.create_script_from_topic(topic["id"])["script"]
        manual_script = self.store.create_script_from_topic(unrelated["id"])["script"]

        self.assertEqual(linked_script["breakdownId"], record["id"])
        self.assertEqual(linked_script["source"], "blank")
        self.assertNotIn("breakdownId", manual_script)
        self.assertEqual(self.store.breakdown_for_topic(topic["id"])["id"], record["id"])
        self.assertIsNone(self.store.breakdown_for_topic(unrelated["id"]))


class BreakdownApiTest(unittest.TestCase):
    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        root = Path(self._temp_dir.name)
        self.store = WorkspaceStore(root / "workspace", root / "downloads")
        self.account = self.store.create_account("账号", "both")
        self.patcher = patch("app.main.workspace_store", self.store)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def tearDown(self):
        self._temp_dir.cleanup()

    def test_create_breakdown_starts_a_task_without_touching_the_script_list(self):
        task = MagicMock()
        task.task_id = "task-1"
        fake_tasks = MagicMock()
        fake_tasks.create.return_value = task

        with patch("app.main.task_store", fake_tasks), patch("app.main._schedule_breakdown_task") as schedule:
            with TestClient(app) as client:
                created = client.post(
                    f"/api/accounts/{self.account['id']}/breakdowns",
                    json={"shareText": "https://v.douyin.com/x", "title": "从监控传入的标题"},
                )
                listed = client.get(f"/api/accounts/{self.account['id']}/breakdowns")

        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.json()["taskId"], "task-1")
        self.assertEqual(listed.json()["items"][0]["title"], "从监控传入的标题")
        self.assertEqual(listed.json()["items"][0]["id"], created.json()["id"])
        self.assertEqual(self.store.list_scripts(self.account["id"]), [])
        schedule.assert_called_once_with("task-1", created.json()["id"])

    def test_unknown_account_and_missing_link_are_rejected_before_downloading(self):
        fake_tasks = MagicMock()
        with patch("app.main.task_store", fake_tasks):
            with TestClient(app) as client:
                missing_account = client.post("/api/accounts/missing/breakdowns", json={"shareText": "https://v.douyin.com/x"})
                no_link = client.post(f"/api/accounts/{self.account['id']}/breakdowns", json={"shareText": ""})
                both_sources = client.post(
                    f"/api/accounts/{self.account['id']}/breakdowns",
                    json={"shareText": "https://v.douyin.com/x", "mediaId": "CM-1"},
                )

        self.assertEqual(missing_account.status_code, 400)
        self.assertEqual(missing_account.json()["detail"]["code"], "workspace_validation_failed")
        # 链接与本地素材二选一：都不给或都给都在本地拦掉，不会去调用平台。
        self.assertEqual(no_link.status_code, 400)
        self.assertEqual(no_link.json()["detail"]["code"], "breakdown_source_required")
        self.assertEqual(both_sources.status_code, 400)
        self.assertEqual(both_sources.json()["detail"]["code"], "breakdown_source_required")
        fake_tasks.create.assert_not_called()

    def test_upload_source_skips_link_parsing_and_uses_the_staged_media(self):
        """本地音视频来源：引用暂存素材号，任务不带分享链接。"""
        task = MagicMock()
        task.task_id = "task-upload"
        fake_tasks = MagicMock()
        fake_tasks.create.return_value = task
        staged = {"mediaId": "CM-1", "name": "local.mp4", "path": "/tmp/local.mp4",
                  "sizeBytes": 10, "durationSeconds": 27.25}

        with patch("app.main.task_store", fake_tasks), patch(
            "app.main.resolve_staged", return_value=staged
        ), patch("app.main._schedule_breakdown_task") as schedule:
            with TestClient(app) as client:
                created = client.post(
                    f"/api/accounts/{self.account['id']}/breakdowns", json={"mediaId": "CM-1"}
                )

        self.assertEqual(created.status_code, 200)
        _, kwargs = fake_tasks.create.call_args
        self.assertEqual(kwargs.get("source"), "upload")
        self.assertEqual(kwargs.get("media_path"), "/tmp/local.mp4")
        self.assertEqual(fake_tasks.create.call_args.args[0], "local.mp4", "上传来源不应带分享链接")
        schedule.assert_called_once_with("task-upload", created.json()["id"])

    def test_failed_upload_exposes_only_reusable_media_identity(self):
        fake_tasks = MagicMock()
        fake_tasks.workspace.return_value = {"phase": "failed", "source": "upload"}
        fake_tasks.get.return_value = MagicMock(media_path="/tmp/CM-retry.mp4", media_name="原视频.mp4")
        staged = {"mediaId": "CM-retry", "name": "CM-retry.mp4", "path": "/tmp/CM-retry.mp4", "durationSeconds": 8}
        with patch("app.main.task_store", fake_tasks), patch("app.main.resolve_staged", return_value=staged):
            view = main._breakdown_task_view({"taskId": "task-upload"})
        self.assertEqual(view["task"]["retryMedia"], {"mediaId": "CM-retry", "name": "原视频.mp4", "durationSeconds": 8})
        self.assertNotIn("path", view["task"]["retryMedia"])

    def test_missing_staged_media_is_reported_before_creating_a_task(self):
        fake_tasks = MagicMock()
        with patch("app.main.task_store", fake_tasks), patch("app.main.resolve_staged", return_value=None):
            with TestClient(app) as client:
                response = client.post(
                    f"/api/accounts/{self.account['id']}/breakdowns", json={"mediaId": "CM-missing"}
                )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "media_unavailable")
        fake_tasks.create.assert_not_called()

    def test_retry_reruns_the_same_task_without_creating_or_reparsing(self):
        """重新拆解就地重跑同一条任务：调用 reset_for_retry 并复用原解析结果，不新建记录。"""
        record = self.store.create_breakdown(self.account["id"], "task-retry", "https://v.douyin.com/x")
        fake_tasks = MagicMock()
        fake_tasks.workspace.return_value = {"taskId": "task-retry", "phase": "failed", "source": "link"}
        with patch("app.main.task_store", fake_tasks), patch("app.main._schedule_breakdown_task") as schedule:
            with TestClient(app) as client:
                retried = client.post(f"/api/breakdowns/{record['id']}/retry")

        self.assertEqual(retried.status_code, 200)
        fake_tasks.reset_for_retry.assert_called_once_with("task-retry")
        fake_tasks.create.assert_not_called()
        schedule.assert_called_once_with("task-retry", record["id"])
        self.assertEqual(self.store.get_breakdown(record["id"])["analysisStatus"], "pending")

    def test_retry_reports_a_readable_error_when_the_task_is_not_failed(self):
        record = self.store.create_breakdown(self.account["id"], "task-running")
        fake_tasks = MagicMock()
        fake_tasks.reset_for_retry.side_effect = ValueError("仅可重试处理失败的任务。")
        with patch("app.main.task_store", fake_tasks), patch("app.main._schedule_breakdown_task") as schedule:
            with TestClient(app) as client:
                response = client.post(f"/api/breakdowns/{record['id']}/retry")

        self.assertEqual(response.status_code, 400)
        self.assertIn("失败", response.json()["detail"]["message"])
        schedule.assert_not_called()

    def test_get_breakdown_merges_the_transcript_and_reports_missing_media(self):
        record = self.store.create_breakdown(self.account["id"], "task-1")
        fake_tasks = MagicMock()
        fake_tasks.workspace.return_value = {
            "taskId": "task-1",
            "phase": "complete",
            "transcript": "这就是原视频文案",
            "transcriptSegments": [{"start": 0, "end": 2, "text": "这就是原视频文案"}],
            "videoFile": "task-1/video.mp4",
            "title": "参考视频标题",
        }

        with patch("app.main.task_store", fake_tasks):
            with TestClient(app) as client:
                loaded = client.get(f"/api/breakdowns/{record['id']}")
                fake_tasks.workspace.side_effect = KeyError("task-1")
                missing = client.get(f"/api/breakdowns/{record['id']}")
                unknown = client.get("/api/breakdowns/missing")

        self.assertEqual(loaded.status_code, 200)
        self.assertEqual(loaded.json()["task"]["transcript"], "这就是原视频文案")
        self.assertEqual(loaded.json()["title"], "参考视频标题")
        self.assertEqual(missing.json()["task"]["errorCode"], "task_record_missing")
        self.assertEqual(unknown.status_code, 404)

    def test_analyze_requires_a_ready_transcript_and_stores_a_complete_report(self):
        record = self.store.create_breakdown(self.account["id"], "task-1")
        fake_tasks = MagicMock()
        fake_tasks.workspace.return_value = {"taskId": "task-1", "phase": "complete", "transcript": ""}
        analyze = AsyncMock(return_value=ANALYSIS)

        with patch("app.main.task_store", fake_tasks), patch("app.main.TextClient") as client_class:
            client_class.return_value.analyze_breakdown = analyze
            with TestClient(app) as client:
                early = client.post(f"/api/breakdowns/{record['id']}/analyze")

        self.assertEqual(early.status_code, 400)
        self.assertEqual(early.json()["detail"]["code"], "workspace_validation_failed")
        analyze.assert_not_awaited()

        fake_tasks.workspace.return_value = {"taskId": "task-1", "phase": "complete", "transcript": "原视频文案"}
        with patch("app.main.task_store", fake_tasks), patch("app.main.TextClient") as client_class:
            client_class.return_value.analyze_breakdown = analyze
            with TestClient(app) as client:
                analysed = client.post(f"/api/breakdowns/{record['id']}/analyze")

        self.assertEqual(analysed.status_code, 200)
        self.assertEqual(analysed.json()["analysisStatus"], "complete")
        self.assertEqual(analysed.json()["analysis"]["audience"], ANALYSIS["audience"])
        self.assertEqual(analyze.await_args.args[0], "原视频文案")

    def test_background_pipeline_automatically_analyzes_once_transcript_is_ready(self):
        import asyncio
        from app.main import run_task_for_breakdown
        record = self.store.create_breakdown(self.account["id"], "task-auto")
        fake_tasks = MagicMock()
        fake_tasks.run = AsyncMock()
        fake_tasks.get.return_value.phase = "complete"
        fake_tasks.workspace.return_value = {"phase": "complete", "transcript": "自动分析的原文", "title": "视频标题"}
        analyze = AsyncMock(return_value=ANALYSIS)
        with patch("app.main.task_store", fake_tasks), patch("app.main.TextClient") as client_class:
            client_class.return_value.analyze_breakdown = analyze
            asyncio.run(run_task_for_breakdown("task-auto", record["id"]))
        analyze.assert_awaited_once()
        self.assertEqual(self.store.get_breakdown(record["id"])["analysisStatus"], "complete")
        fake_tasks.run.assert_awaited_once_with("task-auto", auto_rewrite=False)

    def test_concurrent_analysis_is_rejected_and_retry_reuses_transcript(self):
        import asyncio
        from app.main import _run_breakdown_analysis
        from fastapi import HTTPException
        record = self.store.create_breakdown(self.account["id"], "task-once")
        fake_tasks = MagicMock()
        fake_tasks.workspace.return_value = {"phase": "complete", "transcript": "原文"}
        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()
            async def model(*args, **kwargs):
                entered.set()
                await release.wait()
                return ANALYSIS
            with patch("app.main.task_store", fake_tasks), patch("app.main.TextClient") as client_class:
                client_class.return_value.analyze_breakdown = AsyncMock(side_effect=model)
                job = asyncio.create_task(_run_breakdown_analysis(record["id"]))
                await entered.wait()
                try:
                    with self.assertRaises(HTTPException) as raised:
                        await _run_breakdown_analysis(record["id"])
                    self.assertEqual(raised.exception.status_code, 409)
                finally:
                    release.set()
                    await job
                client_class.return_value.analyze_breakdown.assert_awaited_once()
                self.store.set_breakdown_analysis_status(record["id"], "failed", error="temporary")
                await _run_breakdown_analysis(record["id"])
                self.assertEqual(client_class.return_value.analyze_breakdown.await_count, 2)
        asyncio.run(scenario())
        fake_tasks.run.assert_not_called()
        self.assertEqual(self.store.get_breakdown(record["id"])["analysisStatus"], "complete")

    def test_empty_transcript_does_not_leave_automatic_analysis_pending(self):
        import asyncio
        from app.main import run_task_for_breakdown
        record = self.store.create_breakdown(self.account["id"], "task-empty")
        self.store.set_breakdown_analysis_status(record["id"], "pending")
        fake_tasks = MagicMock()
        fake_tasks.run = AsyncMock()
        fake_tasks.get.return_value.phase = "complete"
        fake_tasks.workspace.return_value = {"phase": "complete", "transcript": "", "title": ""}
        with patch("app.main.task_store", fake_tasks), patch("app.main.TextClient") as model:
            asyncio.run(run_task_for_breakdown("task-empty", record["id"]))
        self.assertEqual(self.store.get_breakdown(record["id"])["analysisStatus"], "failed")
        model.assert_not_called()

    def test_startup_terminalizes_a_persisted_interrupted_transcription(self):
        import json
        from app.tasks import TaskRecord
        record = self.store.create_breakdown(self.account["id"], "task-interrupted")
        self.store.set_breakdown_analysis_status(record["id"], "pending")
        downloads = Path(self._temp_dir.name) / "downloads"
        directory = downloads / "task-interrupted"
        directory.mkdir(parents=True)
        saved = TaskRecord(task_id="task-interrupted", share_text="", phase="transcribing")
        (directory / "task.json").write_text(json.dumps(saved.public_view()))
        restored = LocalTaskStore(lambda: None)
        with patch("app.tasks.DOWNLOAD_DIR", downloads), patch("app.main.task_store", restored):
            with TestClient(app):
                task = restored.get("task-interrupted")
                self.assertEqual(task.phase, "failed")
                self.assertEqual(task.failed_phase, "transcribing")
                self.assertEqual(task.error_code, "breakdown_interrupted")
        self.assertEqual(self.store.get_breakdown(record["id"])["analysisStatus"], "failed")

    def test_restart_interrupts_pending_and_running_but_not_old_idle_records(self):
        records = [self.store.create_breakdown(self.account["id"], "task-" + str(i)) for i in range(3)]
        self.store.set_breakdown_analysis_status(records[0]["id"], "pending")
        self.store.set_breakdown_analysis_status(records[1]["id"], "running")
        self.assertEqual(len(self.store.interrupt_running_breakdown_analyses()), 2)
        self.assertEqual(self.store.get_breakdown(records[0]["id"])["analysisStatus"], "failed")
        self.assertIn("重启", self.store.get_breakdown(records[1]["id"])["analysisError"])
        self.assertEqual(self.store.get_breakdown(records[2]["id"])["analysisStatus"], "idle")

    def test_analyze_reports_platform_model_unavailability(self):
        record = self.store.create_breakdown(self.account["id"], "task-1")
        fake_tasks = MagicMock()
        fake_tasks.workspace.return_value = {"taskId": "task-1", "phase": "complete", "transcript": "原视频文案"}
        analyze = AsyncMock(side_effect=TextServiceError("model_unavailable", "尚未配置。"))

        with patch("app.main.task_store", fake_tasks), patch("app.main.TextClient") as client_class:
            client_class.return_value.analyze_breakdown = analyze
            with TestClient(app) as client:
                failed = client.post(f"/api/breakdowns/{record['id']}/analyze")

        self.assertEqual(failed.status_code, 400)
        self.assertEqual(failed.json()["detail"]["code"], "model_unavailable")
        self.assertEqual(self.store.get_breakdown(record["id"])["analysisStatus"], "failed")

    def test_adding_a_breakdown_to_topics_requires_an_analysis_and_links_back(self):
        record = self.store.create_breakdown(self.account["id"], "task-1", "https://v.douyin.com/x")

        with TestClient(app) as client:
            too_early = client.post(f"/api/breakdowns/{record['id']}/topic", json={"category": "daily", "weekStart": WEEK})

        self.assertEqual(too_early.status_code, 400)
        self.assertEqual(self.store.list_topics(self.account["id"])["items"], [])

        self.store.save_breakdown_analysis(record["id"], ANALYSIS)
        with TestClient(app) as client:
            added = client.post(f"/api/breakdowns/{record['id']}/topic", json={
                "category": "daily", "format": "video", "weekStart": WEEK,
            })

        topic = added.json()["topic"]
        self.assertEqual(added.status_code, 200)
        self.assertEqual(topic["title"], ANALYSIS["topic"])
        self.assertEqual(topic["category"], "daily")
        self.assertEqual(topic["weekStart"], WEEK)
        self.assertIn("受众：" + ANALYSIS["audience"], topic["outline"])
        self.assertIn("开场钩子 → 方法演示", topic["outline"])
        # 分享链接只用来取视频，不当成「准备素材」带进选题。
        self.assertEqual(topic["materials"], "")
        self.assertEqual(added.json()["breakdown"]["topicId"], topic["id"])
        self.assertEqual(self.store.list_topics(self.account["id"])["items"][0]["id"], topic["id"])

    def test_a_topic_from_a_breakdown_uses_the_edited_title_and_outline(self):
        """弹窗改过的标题、大纲与内容形式以改过的为准。"""
        record = self.store.create_breakdown(self.account["id"], "task-1", "https://v.douyin.com/x")
        self.store.save_breakdown_analysis(record["id"], ANALYSIS)

        draft = self.store.breakdown_topic_draft(self.store.get_breakdown(record["id"]))
        self.assertEqual(draft["title"], ANALYSIS["topic"])
        self.assertIn("受众：" + ANALYSIS["audience"], draft["outline"])

        with TestClient(app) as client:
            added = client.post(f"/api/breakdowns/{record['id']}/topic", json={
                "title": "改过的选题标题",
                "outline": "改过的一句话大纲",
                "format": "article",
                "category": "series",
                "weekStart": WEEK,
            })

        topic = added.json()["topic"]
        self.assertEqual(added.status_code, 200)
        self.assertEqual(topic["title"], "改过的选题标题")
        self.assertEqual(topic["outline"], "改过的一句话大纲")
        self.assertEqual(topic["format"], "article")
        self.assertEqual(topic["category"], "series")
        self.assertEqual(topic["materials"], "")


class BreakdownWritingSourceTest(unittest.TestCase):
    def test_a_topic_script_can_enter_the_write_stage_through_its_breakdown(self):
        """拆解视频 → 选题 → 脚本后，编写阶段要能真的打开并读到原视频文案。"""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            record = store.create_breakdown(account["id"], "task-1")
            topic = store.create_topic(account["id"], {"title": "来自拆解的选题", "weekStart": WEEK})
            store.link_breakdown_topic(record["id"], topic["id"])
            script = store.create_script_from_topic(topic["id"])["script"]
            task_store = LocalTaskStore(lambda: None)
            task_store.workspace = MagicMock(return_value={"transcript": "拆解出来的原视频文案"})

            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                with TestClient(app) as client:
                    opened = client.patch(f"/api/scripts/{script['id']}/stage", json={"stage": "write"})
                writing_state = client.get(f"/api/scripts/{script['id']}/writing-state")

        self.assertEqual(opened.status_code, 200)
        self.assertEqual(opened.json()["stage"], "write")
        self.assertTrue(writing_state.json()["source"]["ready"], "编写阶段读到的是拆解记录的原视频文案")

    def test_writing_transcript_reads_the_breakdown_of_a_topic_script(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            record = store.create_breakdown(account["id"], "task-1")
            topic = store.create_topic(account["id"], {"title": "来自拆解的选题", "weekStart": WEEK})
            store.link_breakdown_topic(record["id"], topic["id"])
            script = store.create_script_from_topic(topic["id"])["script"]
            task_store = LocalTaskStore(lambda: None)
            task_store.workspace = MagicMock(return_value={"transcript": "拆解出来的原视频文案"})

            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                transcript = main._writing_transcript(script)

        self.assertEqual(transcript, "拆解出来的原视频文案")
        task_store.workspace.assert_called_once_with("task-1")

    def test_writing_transcript_is_empty_without_a_breakdown_or_task(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "普通脚本")
            task_store = LocalTaskStore(lambda: None)

            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                transcript = main._writing_transcript(script)

        self.assertEqual(transcript, "")
