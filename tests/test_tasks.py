import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.text_service import TextServiceError
from app.settings import AppSettings
from app.subscription import SubscriptionError
from app.tasks import _PipelineStop, LocalTaskStore, TaskRecord, format_generated_rewrite, format_rewrite_source
from app import workbench


PARSE_RESULT = {
    "taskId": "P-1",
    "status": "succeeded",
    "chargedPoints": "0.020",
    "result": {
        "mediaUrl": "https://cdn.example.com/clip.mp4",
        "mimeType": "video/mp4",
        "mediaType": "video",
        "title": "参考视频",
        "coverUrl": "https://cdn.example.com/cover.jpg",
    },
}

TRANSCRIPTION_RESULT = {
    "taskId": "T-1",
    "status": "succeeded",
    "chargedPoints": "0.180",
    "result": {
        "text": "已保存的原口播稿",
        "segments": [{"start": 0.2, "end": 5.52, "text": "已保存的原口播稿"}],
        "durationSeconds": 351.24,
        "sizeBytes": 2401024,
        "mediaSource": "local",
        "audioUploadId": "UP-1",
        "expiresAt": "2026-10-01T15:27:03+08:00",
    },
}


class FakePlatformClient:
    async def download_asset(self, url, target, **kwargs):
        return _fake_download(url, target, **kwargs)

    """平台替身：回放拆分后的解析 / 直传 / 转写接口，并记录每次付费调用。"""

    quotes: list = []
    parse_submits: list = []
    transcribe_submits: list = []
    upload_creates: list = []
    puts: list = []
    completes: list = []
    polls: list = []
    parse_view: dict = {}
    transcription_view: dict = {}
    parse_result: dict = {}
    transcription_result: dict = {}
    upload_duration: float = 351.24
    put_status_sequence: list = []

    async def quote(self, *, service_id="", quantity="1", max_charge_points=None, budget_id=None):
        type(self).quotes.append({"service_id": service_id, "quantity": quantity})
        amount = "0.020" if service_id == workbench.SPEC_VIDEO_PARSE else "0.180"
        return {"quoteId": "Q-" + str(service_id), "pointsAmount": amount}

    async def video_parse(self, **kwargs):
        type(self).parse_submits.append(kwargs)
        return {"id": "P-1", "status": "queued", "frozenPoints": "0.020"}

    async def audio_upload_create(self, *, filename=None):
        type(self).upload_creates.append(filename)
        index = len(type(self).upload_creates)
        return {
            "upload": {"id": "UP-%d" % index, "status": "pending"},
            "uploadUrl": "https://tos.example/put/%d" % index,
            "method": "PUT",
            "headers": {"Content-Type": "audio/mpeg"},
            "expiresAt": "2026-10-12T12:15:00+08:00",
        }

    async def put_audio(self, url, *, data, headers):
        status = type(self).put_status_sequence.pop(0) if type(self).put_status_sequence else 200
        type(self).puts.append({"url": url, "headers": dict(headers), "size": len(data)})
        return status

    async def audio_upload_complete(self, upload_id):
        type(self).completes.append(upload_id)
        return {"upload": {"id": upload_id, "status": "ready",
                           "durationSeconds": type(self).upload_duration, "size": 2401024}}

    async def audio_transcription(self, **kwargs):
        type(self).transcribe_submits.append(kwargs)
        return {"id": "T-1", "status": "queued", "frozenPoints": "0.180"}

    async def task(self, task_id):
        type(self).polls.append(str(task_id))
        if str(task_id).startswith("P-"):
            return dict(type(self).parse_view)
        return dict(type(self).transcription_view)

    async def task_result(self, task_id):
        if str(task_id).startswith("P-"):
            return dict(type(self).parse_result)
        return dict(type(self).transcription_result)


class FakeWorkbenchService:
    """最小会话门面：只暴露管道需要的 business_client()。"""

    def __init__(self, client):
        self._client = client

    def business_client(self):
        return self._client


def _service(client=None):
    return FakeWorkbenchService(client or FakePlatformClient())


def _reset_fakes():
    FakePlatformClient.quotes = []
    FakePlatformClient.parse_submits = []
    FakePlatformClient.transcribe_submits = []
    FakePlatformClient.upload_creates = []
    FakePlatformClient.puts = []
    FakePlatformClient.completes = []
    FakePlatformClient.polls = []
    FakePlatformClient.put_status_sequence = []
    FakePlatformClient.upload_duration = 351.24
    FakePlatformClient.parse_view = {"id": "P-1", "status": "succeeded", "chargedPoints": "0.020"}
    FakePlatformClient.transcription_view = {"id": "T-1", "status": "succeeded", "chargedPoints": "0.180",
                                             "quantity": "5.866666666666666", "unit": "minute"}
    FakePlatformClient.parse_result = dict(PARSE_RESULT)
    FakePlatformClient.transcription_result = dict(TRANSCRIPTION_RESULT)


def _fake_download(url, target, **_kwargs):
    Path(target).write_bytes(b"video")
    return Path(target)


def _fake_extract(_source, output):
    Path(output).write_bytes(b"mp3")
    return Path(output)


class SplitPipelineTest(unittest.TestCase):
    def setUp(self):
        _reset_fakes()

    def test_link_task_parses_downloads_uploads_then_transcribes(self):
        async def run(temp_dir: Path):
            store = LocalTaskStore(AppSettings, workbench_service=_service)
            task = store.create("文案 https://v.douyin.com/abc/ 复制此链接", source="link")
            with patch("app.tasks.DOWNLOAD_DIR", temp_dir), patch.object(
                FakePlatformClient, "download_asset", side_effect=_fake_download,
            ) as downloads, patch("app.tasks.extract_mp3", side_effect=_fake_extract), patch(
                "app.tasks.PLATFORM_POLL_INTERVAL_SECONDS", 0
            ):
                await store.run(task.task_id, auto_rewrite=False)
                downloads.assert_any_await(PARSE_RESULT["result"]["mediaUrl"], task.directory / "video.mp4", timeout=180.0)
                downloads.assert_any_await(PARSE_RESULT["result"]["coverUrl"], task.directory / "cover.jpg")
                self.assertTrue((task.directory / "cover.jpg").is_file())
                workspace = store.workspace(task.task_id)
                video_exists = (task.directory / "video.mp4").is_file()
                audio_exists = (task.directory / "audio.mp3").is_file()
            return task, workspace, video_exists, audio_exists

        with TemporaryDirectory() as temp_dir:
            task, workspace, video_exists, audio_exists = asyncio.run(run(Path(temp_dir)))

        self.assertEqual(task.phase, "complete")
        # 链接来源：先解析拿直链（只发 URL，不带本地路径），再本地下载与上传。
        self.assertEqual(len(FakePlatformClient.parse_submits), 1)
        self.assertEqual(FakePlatformClient.parse_submits[0]["url"], "https://v.douyin.com/abc/")
        self.assertEqual(FakePlatformClient.parse_submits[0]["local_task_id"], task.task_id)
        self.assertIn("复制此链接", task.share_text)
        # 下载由平台客户端处理认证，并保存到本地。
        self.assertTrue(video_exists)
        self.assertEqual(task.platform["mediaCoverUrl"], f"/api/files/{task.task_id}/cover.jpg")
        # 音频直传：create → PUT（带平台返回 headers）→ complete，然后才提交转写。
        self.assertEqual(len(FakePlatformClient.upload_creates), 1)
        self.assertEqual(FakePlatformClient.puts[0]["headers"], {"Content-Type": "audio/mpeg"})
        self.assertEqual(FakePlatformClient.completes, ["UP-1"])
        self.assertEqual(len(FakePlatformClient.transcribe_submits), 1)
        submit = FakePlatformClient.transcribe_submits[0]
        self.assertEqual(submit["upload_id"], "UP-1")
        self.assertNotIn("url", submit)
        self.assertEqual(submit["local_task_id"], task.task_id)
        # 两笔独立报价：解析按次、转写按平台核验分钟。
        services = [entry["service_id"] for entry in FakePlatformClient.quotes]
        self.assertEqual(services, [workbench.SPEC_VIDEO_PARSE, workbench.SPEC_AUDIO_TRANSCRIPTION])
        self.assertEqual(FakePlatformClient.quotes[1]["quantity"], workbench.transcription_quantity(351.24))
        # 结果落盘：文案与本地音频都在任务目录，媒体来源标记为 local。
        self.assertEqual(workspace["transcript"], "已保存的原口播稿")
        self.assertEqual(workspace["transcriptSegments"], [{"start": 0.2, "end": 5.52, "text": "已保存的原口播稿"}])
        self.assertTrue(audio_exists)
        self.assertEqual(task.platform["mediaSource"], "local")
        service = workspace["creationService"]
        self.assertEqual(service["parse"]["chargedPoints"], "0.020")
        self.assertEqual(service["transcription"]["chargedPoints"], "0.180")
        self.assertEqual(service["transcription"]["quantity"], workbench.transcription_quantity(351.24))

    def test_parse_metadata_survives_save_and_reload(self):
        async def run(directory):
            store = LocalTaskStore(AppSettings, workbench_service=_service)
            task = store.create("https://v.douyin.com/example/", source="link")
            with patch("app.tasks.DOWNLOAD_DIR", directory), patch.object(FakePlatformClient, "download_asset", side_effect=_fake_download), patch("app.tasks.extract_mp3", side_effect=_fake_extract), patch("app.tasks.PLATFORM_POLL_INTERVAL_SECONDS", 0), patch.dict(PARSE_RESULT["result"], {"metrics": {"likes": 0, "comments": 503, "shares": 46}, "author": "作者示例", "authorIdentity": {"platform": "douyin", "uid": "123", "uniqueId": "abc"}}):
                await store.run(task.task_id, auto_rewrite=False)
                reloaded = LocalTaskStore(AppSettings, workbench_service=_service)
                view = reloaded.workspace(task.task_id)
                self.assertEqual(view["metrics"], {"likes": 0, "comments": 503, "shares": 46})
                self.assertEqual(view["author"], "作者示例")
                self.assertEqual(view["authorIdentity"], {"platform": "douyin", "uid": "123", "uniqueId": "abc"})
                self.assertEqual(reloaded.get(task.task_id).platform["metrics"], view["metrics"])
                self.assertEqual(len(FakePlatformClient.parse_submits), 1)
        with TemporaryDirectory() as directory:
            asyncio.run(run(Path(directory)))

    def test_local_upload_source_skips_paid_parse(self):
        async def run(temp_dir: Path):
            media = temp_dir / "local.mp4"
            media.write_bytes(b"local-media")
            store = LocalTaskStore(AppSettings, workbench_service=_service)
            task = store.create("local.mp4", source="upload", media_path=str(media), media_name="local.mp4")
            with patch("app.tasks.DOWNLOAD_DIR", temp_dir), patch(
                "app.tasks.extract_mp3", side_effect=_fake_extract,
            ), patch("app.tasks.PLATFORM_POLL_INTERVAL_SECONDS", 0):
                await store.run(task.task_id, auto_rewrite=False)
            return task

        with TemporaryDirectory() as temp_dir:
            task = asyncio.run(run(Path(temp_dir)))

        self.assertEqual(task.phase, "complete")
        self.assertEqual(FakePlatformClient.parse_submits, [], "本地素材不产生解析费")
        services = [entry["service_id"] for entry in FakePlatformClient.quotes]
        self.assertEqual(services, [workbench.SPEC_AUDIO_TRANSCRIPTION])
        self.assertEqual(len(FakePlatformClient.transcribe_submits), 1)

    def test_transcription_quote_matches_platform_verified_duration(self):
        FakePlatformClient.upload_duration = 351.24
        async def run(temp_dir: Path):
            media = temp_dir / "local.mp4"
            media.write_bytes(b"local-media")
            store = LocalTaskStore(AppSettings, workbench_service=_service)
            task = store.create("local.mp4", source="upload", media_path=str(media), media_name="local.mp4")
            with patch("app.tasks.DOWNLOAD_DIR", temp_dir), patch(
                "app.tasks.extract_mp3", side_effect=_fake_extract,
            ), patch("app.tasks.PLATFORM_POLL_INTERVAL_SECONDS", 0):
                await store.run(task.task_id, auto_rewrite=False)
            return task

        with TemporaryDirectory() as temp_dir:
            task = asyncio.run(run(Path(temp_dir)))

        # 报价分钟必须与平台 usage_quantity(ceil(351.24)) 完全一致，否则会被判报价不符。
        expected = str(352 / 60.0)
        self.assertEqual(FakePlatformClient.quotes[0]["quantity"], expected)
        self.assertEqual(task.platform["audioDurationSeconds"], 351.24)

    def test_reconciling_state_keeps_polling_same_transcription_task(self):
        async def run(temp_dir: Path):
            media = temp_dir / "local.mp4"
            media.write_bytes(b"local-media")
            views = [
                {"id": "T-1", "status": "running"},
                {"id": "T-1", "status": "reconciling"},
                {"id": "T-1", "status": "succeeded", "chargedPoints": "0.180"},
            ]
            calls = {"n": 0}

            class Reconciling(FakePlatformClient):
                async def task(self, task_id):
                    type(self).polls.append(str(task_id))
                    index = min(calls["n"], len(views) - 1)
                    calls["n"] += 1
                    return dict(views[index])

            store = LocalTaskStore(AppSettings, workbench_service=lambda: _service(Reconciling()))
            task = store.create("local.mp4", source="upload", media_path=str(media), media_name="local.mp4")
            with patch("app.tasks.DOWNLOAD_DIR", temp_dir), patch(
                "app.tasks.extract_mp3", side_effect=_fake_extract,
            ), patch("app.tasks.PLATFORM_POLL_INTERVAL_SECONDS", 0):
                await store.run(task.task_id, auto_rewrite=False)
            return task

        with TemporaryDirectory() as temp_dir:
            task = asyncio.run(run(Path(temp_dir)))

        self.assertEqual(task.phase, "complete")
        self.assertEqual(len(FakePlatformClient.transcribe_submits), 1, "待确认期间不得重新提交")
        self.assertTrue(all(poll == "T-1" for poll in FakePlatformClient.polls), "始终轮询同一任务")

    def test_restart_reuses_saved_tasks_without_resubmitting(self):
        async def run(temp_dir: Path):
            media = temp_dir / "local.mp4"
            media.write_bytes(b"local-media")
            store = LocalTaskStore(AppSettings, workbench_service=_service)
            task = store.create("https://v.douyin.com/example/", source="link")
            with patch("app.tasks.DOWNLOAD_DIR", temp_dir), patch.object(
                FakePlatformClient, "download_asset", side_effect=_fake_download,
            ), patch("app.tasks.extract_mp3", side_effect=_fake_extract), patch(
                "app.tasks.PLATFORM_POLL_INTERVAL_SECONDS", 0
            ):
                # 第一次：解析成功但转写还在 running，模拟工作台被关掉。
                FakePlatformClient.upload_duration = 20.0
                FakePlatformClient.transcription_view = {"id": "T-1", "status": "running"}
                with patch("app.tasks.PLATFORM_POLL_BUDGET_SECONDS", 0):
                    await store.run(task.task_id, auto_rewrite=False)
                first_parse_submits = len(FakePlatformClient.parse_submits)
                first_transcribe_submits = len(FakePlatformClient.transcribe_submits)
                first_uploads = len(FakePlatformClient.upload_creates)
                # 第二次：重启后继续查询同一个转写任务。
                FakePlatformClient.transcription_view = {"id": "T-1", "status": "succeeded", "chargedPoints": "0.180"}
                reloaded_store = LocalTaskStore(AppSettings, workbench_service=_service)
                await reloaded_store.run(task.task_id, auto_rewrite=False)
                final_phase = reloaded_store.get(task.task_id).phase
            return final_phase

        with TemporaryDirectory() as temp_dir:
            final_phase = asyncio.run(run(Path(temp_dir)))

        self.assertEqual(final_phase, "complete")
        self.assertEqual(len(FakePlatformClient.parse_submits), 1, "重启不得重新解析")
        self.assertEqual(len(FakePlatformClient.transcribe_submits), 1, "重启不得重新提交转写")
        self.assertEqual(len(FakePlatformClient.upload_creates), 1, "重启不得重新上传音频")

    def test_transient_download_failure_retries_without_reparsing(self):
        attempts = {"n": 0}

        def flaky(url, target, **_kwargs):
            if str(target).endswith("cover.jpg"):
                return _fake_download(url, target)
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise SubscriptionError("upstream_unavailable", status_code=502)
            return _fake_download(url, target)

        async def run(temp_dir: Path):
            store = LocalTaskStore(AppSettings, workbench_service=_service)
            task = store.create("https://v.douyin.com/example/", source="link")
            with patch("app.tasks.DOWNLOAD_DIR", temp_dir), patch.object(
                FakePlatformClient, "download_asset", side_effect=flaky,
            ), patch("app.tasks.extract_mp3", side_effect=_fake_extract), patch(
                "app.tasks.PLATFORM_POLL_INTERVAL_SECONDS", 0
            ):
                await store.run(task.task_id, auto_rewrite=False)
                first_phase = task.phase
                await store.run(task.task_id, auto_rewrite=False)
                second_phase = task.phase
            return task, first_phase, second_phase

        with TemporaryDirectory() as temp_dir:
            task, first_phase, second_phase = asyncio.run(run(Path(temp_dir)))

        self.assertEqual(first_phase, "failed")
        self.assertEqual(task.error_code, "media_download_failed")
        self.assertEqual(second_phase, "complete")
        self.assertEqual(len(FakePlatformClient.parse_submits), 1, "下载失败只重试下载，不重新解析")
        self.assertEqual(task.platform["mediaUrl"], "https://cdn.example.com/clip.mp4")

    def test_expired_link_triggers_reparse_on_retry(self):
        def expired(url, target, **_kwargs):
            raise SubscriptionError("result_expired", status_code=410)

        async def run(temp_dir: Path):
            store = LocalTaskStore(AppSettings, workbench_service=_service)
            task = store.create("https://v.douyin.com/example/", source="link")
            with patch("app.tasks.DOWNLOAD_DIR", temp_dir), patch.object(
                FakePlatformClient, "download_asset", side_effect=expired,
            ), patch("app.tasks.PLATFORM_POLL_INTERVAL_SECONDS", 0):
                await store.run(task.task_id, auto_rewrite=False)
            return task

        with TemporaryDirectory() as temp_dir:
            task = asyncio.run(run(Path(temp_dir)))

        self.assertEqual(task.phase, "failed")
        self.assertEqual(task.error_code, "media_link_expired")
        self.assertIn("重新解析", task.message)
        self.assertTrue(task.platform.get("mediaUrlExpired"))
        self.assertNotIn("mediaUrl", task.platform, "过期直链要清掉，重试时才重新解析")
        self.assertNotIn("parseIdempotencyKey", task.platform)

    def test_upload_signature_expiry_recreates_upload_record(self):
        FakePlatformClient.put_status_sequence = [403, 200]
        async def run(temp_dir: Path):
            media = temp_dir / "local.mp4"
            media.write_bytes(b"local-media")
            store = LocalTaskStore(AppSettings, workbench_service=_service)
            task = store.create("local.mp4", source="upload", media_path=str(media), media_name="local.mp4")
            with patch("app.tasks.DOWNLOAD_DIR", temp_dir), patch(
                "app.tasks.extract_mp3", side_effect=_fake_extract,
            ), patch("app.tasks.PLATFORM_POLL_INTERVAL_SECONDS", 0):
                await store.run(task.task_id, auto_rewrite=False)
            return task

        with TemporaryDirectory() as temp_dir:
            task = asyncio.run(run(Path(temp_dir)))

        self.assertEqual(task.phase, "complete")
        self.assertEqual(len(FakePlatformClient.upload_creates), 2, "签名过期要重建上传记录")
        self.assertEqual(len(FakePlatformClient.completes), 1, "只有成功的直传才核验")
        self.assertEqual(len(FakePlatformClient.transcribe_submits), 1)

    def test_parse_failure_surfaces_stage_and_message(self):
        FakePlatformClient.parse_view = {"id": "P-1", "status": "failed", "errorCode": "content_unavailable"}
        async def run(temp_dir: Path):
            store = LocalTaskStore(AppSettings, workbench_service=_service)
            task = store.create("https://v.douyin.com/example/", source="link")
            with patch("app.tasks.DOWNLOAD_DIR", temp_dir), patch(
                "app.tasks.PLATFORM_POLL_INTERVAL_SECONDS", 0
            ):
                await store.run(task.task_id, auto_rewrite=False)
            return task

        with TemporaryDirectory() as temp_dir:
            task = asyncio.run(run(Path(temp_dir)))

        self.assertEqual(task.phase, "failed")
        self.assertEqual(task.error_code, "content_unavailable")
        self.assertIn("无法获取", task.message)
        self.assertEqual(FakePlatformClient.upload_creates, [], "解析失败不进入上传")
        # 解析失败重试是新的一次按次计费：清掉旧任务号与幂等标识。
        self.assertNotIn("parseTaskId", task.platform)
        self.assertNotIn("parseIdempotencyKey", task.platform)

    def test_charge_limit_exceeded_reports_readable_message(self):
        FakePlatformClient.transcription_view = {"id": "T-1", "status": "failed", "errorCode": "charge_limit_exceeded"}
        async def run(temp_dir: Path):
            media = temp_dir / "local.mp4"
            media.write_bytes(b"local-media")
            store = LocalTaskStore(AppSettings, workbench_service=_service)
            task = store.create("local.mp4", source="upload", media_path=str(media), media_name="local.mp4")
            with patch("app.tasks.DOWNLOAD_DIR", temp_dir), patch(
                "app.tasks.extract_mp3", side_effect=_fake_extract,
            ), patch("app.tasks.PLATFORM_POLL_INTERVAL_SECONDS", 0):
                await store.run(task.task_id, auto_rewrite=False)
            return task

        with TemporaryDirectory() as temp_dir:
            task = asyncio.run(run(Path(temp_dir)))

        self.assertEqual(task.phase, "failed")
        self.assertEqual(task.error_code, "charge_limit_exceeded")
        self.assertIn("上限", task.message)

    def test_transcription_failure_requires_fresh_upload_on_retry(self):
        async def run(temp_dir: Path):
            media = temp_dir / "local.mp4"
            media.write_bytes(b"local-media")
            store = LocalTaskStore(AppSettings, workbench_service=_service)
            task = store.create("local.mp4", source="upload", media_path=str(media), media_name="local.mp4")
            with patch("app.tasks.DOWNLOAD_DIR", temp_dir), patch(
                "app.tasks.extract_mp3", side_effect=_fake_extract,
            ), patch("app.tasks.PLATFORM_POLL_INTERVAL_SECONDS", 0):
                await store.run(task.task_id, auto_rewrite=False)
                self.assertNotIn("audioUploadId", task.platform, "失败后清掉旧音频，重跑必须重新上传")
                FakePlatformClient.transcription_view = {"id": "T-2", "status": "succeeded", "chargedPoints": "0.180"}
                await store.run(task.task_id, auto_rewrite=False)
            return task

        with TemporaryDirectory() as temp_dir:
            tasks = None
            FakePlatformClient.transcription_view = {"id": "T-1", "status": "failed", "errorCode": "upstream_error"}
            task = asyncio.run(run(Path(temp_dir)))

        self.assertEqual(task.phase, "complete")
        self.assertEqual(len(FakePlatformClient.upload_creates), 2, "重跑要重新上传音频")
        self.assertEqual(len(FakePlatformClient.transcribe_submits), 2)

    def test_poll_timeout_keeps_task_for_resume(self):
        FakePlatformClient.parse_view = {"id": "P-1", "status": "running"}
        async def run(temp_dir: Path):
            store = LocalTaskStore(AppSettings, workbench_service=_service)
            task = store.create("https://v.douyin.com/example/", source="link")
            with patch("app.tasks.DOWNLOAD_DIR", temp_dir), patch(
                "app.tasks.PLATFORM_POLL_INTERVAL_SECONDS", 0,
            ), patch("app.tasks.PLATFORM_POLL_BUDGET_SECONDS", 0):
                await store.run(task.task_id, auto_rewrite=False)
            return task

        with TemporaryDirectory() as temp_dir:
            task = asyncio.run(run(Path(temp_dir)))

        self.assertEqual(task.phase, "parsing")
        self.assertEqual(len(FakePlatformClient.parse_submits), 1, "超时不重发解析")
        self.assertEqual(task.platform["parseTaskId"], "P-1")

    def test_mock_mode_surfaces_a_readable_platform_message(self):
        async def run(temp_dir: Path):
            from app.subscription import SubscriptionError

            class MockService(FakeWorkbenchService):
                def business_client(self):
                    raise SubscriptionError("platform_mode_required")

            store = LocalTaskStore(AppSettings, workbench_service=lambda: MockService(None))
            task = store.create("https://v.douyin.com/example/")
            with patch("app.tasks.DOWNLOAD_DIR", temp_dir):
                await store.run(task.task_id, auto_rewrite=False)
            return task

        with TemporaryDirectory() as temp_dir:
            task = asyncio.run(run(Path(temp_dir)))

        self.assertEqual(task.phase, "failed")
        self.assertEqual(task.error_code, "platform_mode_required")
        self.assertIn("真实创作服务平台", task.message)


class BreakdownAttributionPersistenceTest(unittest.TestCase):
    def setUp(self):
        _reset_fakes()

    def test_parse_and_transcription_reuse_saved_state_without_resubmitting(self):
        async def run(root):
            client = FakePlatformClient()
            service = FakeWorkbenchService(client)
            store = LocalTaskStore(AppSettings, workbench_service=lambda: service)
            media = root / "source.mp4"
            media.write_bytes(b"fixture")
            context = {"source": "breakdown", "action": "transcribe_video", "accountId": "A", "accountName": "原账号"}
            task = store.create("https://v.douyin.com/example/", source="link", business_context=context)
            context["accountId"] = "B"
            recovered = LocalTaskStore(AppSettings, workbench_service=lambda: service).get(task.task_id)
            self.assertEqual(recovered.platform["businessContext"]["accountId"], "A")
            first = await store._submit_video_parse(client, recovered)
            reloaded = LocalTaskStore(AppSettings, workbench_service=lambda: service).get(task.task_id)
            self.assertEqual(await store._submit_video_parse(client, reloaded), first)
            self.assertEqual(len(FakePlatformClient.parse_submits), 1)
            self.assertEqual(FakePlatformClient.parse_submits[0]["account_label"], "原账号")
            self.assertEqual(reloaded.platform["parseIdempotencyKey"], recovered.platform["parseIdempotencyKey"])
            self.assertEqual(recovered.platform["localTaskId"], task.task_id)

        with TemporaryDirectory() as folder, patch("app.tasks.DOWNLOAD_DIR", Path(folder)):
            asyncio.run(run(Path(folder)))

    def test_link_transcription_duration_limit_before_paid_submission(self):
        async def run():
            client = FakePlatformClient()
            store = LocalTaskStore(AppSettings, workbench_service=lambda: FakeWorkbenchService(client))
            for duration in (599.99, 600.0, 600.01, 900.0):
                task = store.create("https://v.douyin.com/example/", source="link")
                task.platform["audioUploadId"] = "UP-1"
                task.platform["audioDurationSeconds"] = duration
                before = len(FakePlatformClient.transcribe_submits)
                if duration <= 600:
                    await store._submit_transcription(client, task)
                    self.assertEqual(len(FakePlatformClient.transcribe_submits), before + 1)
                else:
                    with self.assertRaises(_PipelineStop):
                        await store._submit_transcription(client, task)
                    self.assertEqual(len(FakePlatformClient.transcribe_submits), before)
                    self.assertEqual(task.phase, "failed")
                    self.assertIn("10 分钟", task.message)
        with TemporaryDirectory() as folder, patch("app.tasks.DOWNLOAD_DIR", Path(folder)):
            asyncio.run(run())

    def test_parse_and_transcription_submit_distinct_ledger_actions(self):
        """解析与转写是两笔独立结算，提交时要带各自的操作备注，明细才能分开。"""

        async def run(root):
            client = FakePlatformClient()
            service = FakeWorkbenchService(client)
            store = LocalTaskStore(AppSettings, workbench_service=lambda: service)
            context = {"source": "breakdown", "action": "transcribe_video", "accountId": "A", "accountName": "原账号"}
            task = store.create("https://v.douyin.com/example/", source="link", business_context=context)
            task.platform["audioUploadId"] = "UP-1"
            task.platform["audioDurationSeconds"] = 180.0
            await store._submit_video_parse(client, task)
            await store._submit_transcription(client, task)
            return task

        with TemporaryDirectory() as folder, patch("app.tasks.DOWNLOAD_DIR", Path(folder)):
            task = asyncio.run(run(Path(folder)))

        parse_context = FakePlatformClient.parse_submits[0]["business_context"]
        transcribe_context = FakePlatformClient.transcribe_submits[0]["business_context"]
        self.assertEqual(parse_context["action"], "parse_video")
        self.assertEqual(transcribe_context["action"], "transcribe_audio")
        for stage_context in (parse_context, transcribe_context):
            self.assertEqual(stage_context["source"], "breakdown")
            self.assertEqual(stage_context["accountId"], "A")
            self.assertEqual(stage_context["accountName"], "原账号")
        # 本地任务保存的快照保持原值，恢复与重试沿用同一次任务号和幂等键。
        self.assertEqual(task.platform["businessContext"]["action"], "transcribe_video")


class RewriteAndWorkspaceTest(unittest.TestCase):
    def test_format_generated_rewrite_breaks_a_single_paragraph_into_short_spoken_blocks(self):
        formatted = format_generated_rewrite(
            "先别急着划走。这个方法能帮你省时间。第一步先整理素材。第二步让工具自动处理。最后记得收藏备用。"
        )

        self.assertEqual(
            formatted,
            "先别急着划走。这个方法能帮你省时间。\n\n"
            "第一步先整理素材。第二步让工具自动处理。\n\n"
            "最后记得收藏备用。",
        )

    def test_format_generated_rewrite_preserves_existing_paragraph_boundaries(self):
        formatted = format_generated_rewrite("\r\n第一段保留。\r\n\r\n\r\n第二段也保留。\r\n")
        self.assertEqual(formatted, "第一段保留。\n\n第二段也保留。")

    def test_task_persists_its_rewrite_prompt_snapshot_without_exposing_it_publicly(self):
        with TemporaryDirectory() as temp_dir:
            task_dir = Path(temp_dir) / "task-prompt"
            task_dir.mkdir()
            task = TaskRecord(
                task_id="task-prompt",
                share_text="https://example.test/video",
                directory=task_dir,
                rewrite_system_prompt="账号专属提示词\n第二行",
            )
            store = LocalTaskStore(lambda: AppSettings())
            store._write_task(task)
            saved = json.loads((task_dir / "task.json").read_text(encoding="utf-8"))

        self.assertEqual(saved["rewriteSystemPrompt"], "账号专属提示词\n第二行")
        self.assertNotIn("rewriteSystemPrompt", task.public_view())

    def test_format_rewrite_source_preserves_asr_timing_and_labels_the_source_script(self):
        source = format_rewrite_source(
            "第一句。第二句。",
            [
                {"start": 0.0, "end": 5.0, "text": "第一句。"},
                {"start": 5.1, "end": 9.4, "text": "第二句。"},
            ],
        )

        self.assertEqual(
            source,
            "以下是用户提供的原始口播稿：\n\n"
            "00:00 — 00:05\n第一句。\n\n"
            "00:05 — 00:09\n第二句。",
        )

    def test_workspace_prefers_saved_asr_utterance_timestamps(self):
        with TemporaryDirectory() as temp_dir:
            task_dir = Path(temp_dir) / "task-timed"
            task_dir.mkdir()
            (task_dir / "task.json").write_text(
                json.dumps({"taskId": "task-timed", "phase": "complete"}), encoding="utf-8"
            )
            (task_dir / "transcript.txt").write_text("第一段真实口播。第二段真实口播。", encoding="utf-8")
            (task_dir / "transcript.json").write_text(
                json.dumps(
                    {"result": {"text": "第一段真实口播。第二段真实口播。", "utterances": [
                        {"start_time": 1240, "end_time": 4780, "text": "第一段真实口播。"},
                        {"start_time": 5310, "end_time": 9140, "text": "第二段真实口播。"},
                    ]}},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            store = LocalTaskStore(lambda: None)
            with patch("app.tasks.DOWNLOAD_DIR", Path(temp_dir)):
                workspace = store.workspace("task-timed")

        self.assertEqual(
            workspace["transcriptSegments"],
            [
                {"start": 1.24, "end": 4.78, "text": "第一段真实口播。"},
                {"start": 5.31, "end": 9.14, "text": "第二段真实口播。"},
            ],
        )

    def test_workspace_exposes_video_file_and_ordered_transcript_segments(self):
        with TemporaryDirectory() as temp_dir:
            task_dir = Path(temp_dir) / "task-a"
            task_dir.mkdir()
            (task_dir / "task.json").write_text(
                json.dumps({"taskId": "task-a", "phase": "complete"}), encoding="utf-8"
            )
            (task_dir / "source.mp4").write_bytes(b"video")
            (task_dir / "transcript.txt").write_text("第一句。第二句。\n\n第三句。", encoding="utf-8")
            (task_dir / "video.json").write_text(json.dumps({"duration_seconds": 37.5}), encoding="utf-8")
            store = LocalTaskStore(lambda: None)
            with patch("app.tasks.DOWNLOAD_DIR", Path(temp_dir)):
                workspace = store.workspace("task-a")

        self.assertEqual(workspace["videoFile"], "task-a/source.mp4")
        self.assertEqual(workspace["duration"], 37.5)
        self.assertTrue([segment["text"] for segment in workspace["transcriptSegments"]])
        self.assertEqual(workspace["transcriptSegments"][0]["start"], 0.0)

    def test_workspace_exposes_audio_derived_waveform_peaks(self):
        with TemporaryDirectory() as temp_dir:
            task_dir = Path(temp_dir) / "task-waveform"
            task_dir.mkdir()
            (task_dir / "task.json").write_text(
                json.dumps({"taskId": "task-waveform", "phase": "complete"}), encoding="utf-8"
            )
            (task_dir / "audio.mp3").write_bytes(b"audio")
            store = LocalTaskStore(lambda: None)
            with patch("app.tasks.DOWNLOAD_DIR", Path(temp_dir)), patch(
                "app.tasks.audio_waveform_peaks", return_value=[0.1, 0.8, 0.3]
            ) as peaks:
                workspace = store.workspace("task-waveform")

        self.assertEqual(workspace["waveformPeaks"], [0.1, 0.8, 0.3])
        peaks.assert_called_once_with(task_dir / "audio.mp3")

    def test_workspace_rehydrates_a_completed_task_from_its_saved_directory(self):
        with TemporaryDirectory() as temp_dir:
            task_dir = Path(temp_dir) / "视频标题_123"
            task_dir.mkdir()
            (task_dir / "task.json").write_text(
                json.dumps({"taskId": "saved-task", "phase": "complete", "message": "处理完成"}, ensure_ascii=False),
                encoding="utf-8",
            )
            (task_dir / "transcript.txt").write_text("保存的原稿", encoding="utf-8")
            (task_dir / "rewrite.json").write_text(json.dumps({"content": "保存的仿写稿"}, ensure_ascii=False), encoding="utf-8")
            store = LocalTaskStore(lambda: None)
            with patch("app.tasks.DOWNLOAD_DIR", Path(temp_dir)):
                workspace = store.workspace("saved-task")

        self.assertEqual(workspace["phase"], "complete")
        self.assertEqual(workspace["transcript"], "保存的原稿")
        self.assertEqual(workspace["rewrite"], "保存的仿写稿")
        self.assertTrue(workspace["rewriteAvailable"])

    def test_legacy_saved_phase_is_normalized_on_reload(self):
        with TemporaryDirectory() as temp_dir:
            task_dir = Path(temp_dir) / "task-legacy"
            task_dir.mkdir()
            (task_dir / "task.json").write_text(
                json.dumps({"taskId": "task-legacy", "phase": "uploading_audio"}), encoding="utf-8"
            )
            store = LocalTaskStore(lambda: AppSettings())
            with patch("app.tasks.DOWNLOAD_DIR", Path(temp_dir)):
                task = store.get("task-legacy")

        self.assertEqual(task.phase, "uploading")


if __name__ == "__main__":
    unittest.main()


class media_serviceHistoricalMetadataTest(unittest.TestCase):
    def read_metadata(self, data):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "video.json"
            original = json.dumps(data)
            path.write_text(original)
            result = LocalTaskStore._workspace_video_metadata(Path(directory))
            self.assertEqual(path.read_text(), original)
            return result

    def test_saved_mediaMetadata(self):
        result = self.read_metadata({"mediaMetadata": {"stats": {"like_count": 20037, "comment_count": 503, "share_count": 46}, "author": {"display_name": " 作者 "}}})
        self.assertEqual(result["metrics"], {"likes": 20037, "comments": 503, "shares": 46})
        self.assertEqual(result["author"], "作者")

    def test_precedence_zero_and_collect_preserved(self):
        result = self.read_metadata({"metrics": {"likes": 0}, "author": "新作者", "statistics": {"digg_count": 99, "comment_count": 2, "collect_count": 8}, "mediaMetadata": {"stats": {"like_count": 40, "comment_count": 5, "share_count": 6}, "author": {"name": "旧作者"}}})
        self.assertEqual(result["metrics"], {"likes": 0, "comments": 2, "collects": 8, "shares": 6})
        self.assertEqual(result["author"], "新作者")

    def test_invalid_and_missing_are_not_zero(self):
        for value in (None, "", "bad", True, -1, float("nan"), float("inf")):
            result = self.read_metadata({"metrics": {"likes": value}, "mediaMetadata": {"stats": {"comment_count": value}, "author": {"nickname": None}}})
            self.assertEqual(result["metrics"], {})
            self.assertEqual(result["author"], "—")

    def test_empty_nickname_falls_back_without_nested_author(self):
        result = self.read_metadata({"author": {"nickname": " "}, "mediaMetadata": {"author": {"name": "作者"}, "comments": [{"author": {"name": "评论者"}}]}})
        self.assertEqual(result["author"], "作者")
        self.assertEqual(self.read_metadata({})["author"], "—")
