"""上游失败信息脱敏：页面和浏览器接口都不能出现供应商品牌、域名或原始返回内容。"""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.media_download import DownloadError
from app.main import app
from app.monitor import MonitorStore
from app.radar import RadarStore
from app.settings import AppSettings
from app.subscription import SubscriptionStore
from app.social_links import DataServiceError
from app.upstream_errors import public_code, public_error, sanitize_message
from app.workspace import WorkspaceStore


SEC_UID = "MS4wLjABAAAAaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
BRAND_ERROR = "UnknownVendor 请求失败（HTTP 400）。"
BRAND_URL = "https://supplier.example/request"


def _profile():
    return {
        "secUserId": SEC_UID,
        "uniqueId": "67790100407",
        "nickname": "一页枝鸥",
        "followerCount": 5704,
        "awemeCount": 19,
    }


def _mutate_json(path: Path, mutate) -> None:
    """直接改盘上的数据文件，模拟升级前已经写入的旧记录。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    mutate(data)
    Path(path).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


class UpstreamErrorTextTest(unittest.TestCase):
    def test_brand_message_becomes_generic_failure(self):
        self.assertEqual(sanitize_message("UnknownVendor 请求失败（HTTP 400）。"), "请求失败 HTTP 400")

    def test_brand_message_without_status_becomes_plain_failure(self):
        self.assertEqual(sanitize_message("UnknownVendor 服务暂时无法连接。"), "请求失败")

    def test_status_argument_wins_over_message_text(self):
        self.assertEqual(sanitize_message("UnknownVendor 鉴权失败（HTTP 401）。", status=403), "请求失败 HTTP 403")

    def test_neutral_message_is_kept(self):
        self.assertEqual(sanitize_message("没有识别到有效的视频分享链接。"), "没有识别到有效的视频分享链接。")
        self.assertEqual(sanitize_message(""), "")

    def test_bare_url_is_redacted(self):
        self.assertEqual(sanitize_message(f"详情见 {BRAND_URL}"), "请求失败")

    def test_neutral_service_codes_are_preserved(self):
        for code in ("data_auth_failed", "model_unavailable", "image_generation_failed"):
            self.assertEqual(public_code(code), code)

    def test_unknown_codes_use_generic_fallback(self):
        self.assertEqual(public_code("unknown_vendor_failure"), "upstream_error")
        self.assertEqual(public_code("UnknownVendor HTTP 400"), "upstream_error")

    def test_neutral_codes_and_empty_codes_pass_through(self):
        self.assertEqual(public_code("monitor_blogger_not_found"), "monitor_blogger_not_found")
        self.assertEqual(public_code("radar_keyword_not_found"), "radar_keyword_not_found")
        self.assertEqual(public_code(""), "")

    def test_public_error_returns_safe_pair(self):
        code, message = public_error("data_auth_failed", BRAND_ERROR, status=400)
        self.assertEqual(code, "data_auth_failed")
        self.assertEqual(message, "请求失败 HTTP 400")


class MonitorRedactionTest(unittest.TestCase):
    def setUp(self):
        self._temp = TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.store = MonitorStore(self.root / "workspace")
        self.blogger = self.store.upsert_blogger(_profile())
        self.store.follow("acc-1", self.blogger["id"])

    def tearDown(self):
        self._temp.cleanup()

    def _last_error(self):
        return self.store.list_follows("acc-1", keyword="", only_priority=False, page=1, page_size=10)["items"][0]["lastError"]

    def test_recorded_error_is_redacted(self):
        self.store.record_collection(self.blogger["id"], status="failed", error=BRAND_ERROR)
        self.assertEqual(self._last_error(), "请求失败 HTTP 400")

    def test_legacy_error_on_disk_is_redacted_on_read(self):
        _mutate_json(
            self.store._path,
            lambda data: data["bloggers"][self.blogger["id"]]["collection"].update(lastError=BRAND_ERROR),
        )
        self.assertEqual(self._last_error(), "请求失败 HTTP 400")

    def test_health_label_does_not_name_the_provider(self):
        self.store.record_collection(self.blogger["id"], status="auth_required", error=BRAND_ERROR)
        health = self.store.overview("acc-1")["health"]
        self.assertEqual(health["label"], "需要检查数据接口配置")


class RadarRedactionTest(unittest.TestCase):
    def setUp(self):
        self._temp = TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.store = RadarStore(self.root / "workspace")
        self.keyword = self.store.add_keyword("acc-1", "自动剪辑")

    def tearDown(self):
        self._temp.cleanup()

    def _keyword(self):
        return self.store.overview("acc-1")["keywords"][0]

    def test_recorded_error_is_redacted(self):
        self.store.record_collection(self.keyword["id"], status="failed", error=BRAND_ERROR)
        self.assertEqual(self._keyword()["collection"]["lastError"], "请求失败 HTTP 400")

    def test_legacy_error_on_disk_is_redacted_on_read(self):
        _mutate_json(
            self.store._path,
            lambda data: data["keywords"][self.keyword["id"]]["collection"].update(lastError=BRAND_ERROR),
        )
        self.assertEqual(self._keyword()["collection"]["lastError"], "请求失败 HTTP 400")

    def test_trend_error_is_redacted(self):
        self.store.save_shared_trend("自动剪辑", [], error=BRAND_ERROR)
        self.assertEqual(self._keyword()["trend"]["error"], "请求失败 HTTP 400")

    def test_recommendation_job_error_is_redacted(self):
        self.store.set_recommendation_job("acc-1", "failed", error=BRAND_ERROR)
        self.assertEqual(self.store.get_recommendation("acc-1")["job"]["error"], "请求失败 HTTP 400")

    def test_health_label_does_not_name_the_provider(self):
        self.store.record_collection(self.keyword["id"], status="auth_required", error=BRAND_ERROR)
        self.assertEqual(self.store.overview("acc-1")["health"]["label"], "需要检查数据接口配置")


class WorkspaceRedactionTest(unittest.TestCase):
    def setUp(self):
        self._temp = TemporaryDirectory()
        self.root = Path(self._temp.name)
        downloads = self.root / "downloads"
        downloads.mkdir()
        self.store = WorkspaceStore(self.root / "workspace", downloads)
        self.account = self.store.create_account("账号", "both")
        self.script = self.store.create_blank_script(self.account["id"], "封面")

    def tearDown(self):
        self._temp.cleanup()

    def test_cover_failure_is_redacted(self):
        self.store.start_cover_generation(self.script["id"], "job-1", ["3:4"])
        self.store.fail_cover_aspect(
            self.script["id"], "job-1", "3:4", code="image_generation_failed", message=BRAND_ERROR,
        )
        error = self.store.get_cover_generation(self.script["id"], "job-1")["error"]
        self.assertEqual(error, {"code": "image_generation_failed", "message": "请求失败 HTTP 400"})

    def test_legacy_cover_error_on_disk_is_redacted_on_read(self):
        self.store.start_cover_generation(self.script["id"], "job-1", ["3:4"])
        self.store.fail_cover_aspect(
            self.script["id"], "job-1", "3:4", code="image_generation_failed", message="封面失败。",
        )

        def mutate(data):
            for aspect in data["coverGeneration"]["aspects"]:
                aspect["error"] = {"code": "image_generation_failed", "message": BRAND_ERROR}

        _mutate_json(self.store._script_path(self.script["id"]), mutate)
        error = self.store.get_cover_generation(self.script["id"], "job-1")["error"]
        self.assertEqual(error, {"code": "image_generation_failed", "message": "请求失败 HTTP 400"})


class ApiRedactionTest(unittest.TestCase):
    """接口响应：缺配置和上游失败都只给中性文案。"""

    def setUp(self):
        self._temp = TemporaryDirectory()
        self.root = Path(self._temp.name)
        downloads = self.root / "downloads"
        downloads.mkdir()
        self.workspace = WorkspaceStore(self.root / "workspace", downloads)
        self.account = self.workspace.create_account("账号", "both")
        self.radar_store = RadarStore(self.root / "workspace")
        self.keyword = self.radar_store.add_keyword(self.account["id"], "自动剪辑")
        self.monitor_store = MonitorStore(self.root / "workspace")
        self.subscriptions = SubscriptionStore(self.root / "workspace")
        for target, value in (
            ("app.main.subscription_store", self.subscriptions),
            ("app.main.monitor_store", self.monitor_store),
            ("app.main.radar_store", self.radar_store),
            ("app.main.load_settings", lambda: AppSettings(workbench_platform_mode="live")),
            ("app.main._check_review_schedule", AsyncMock()),
            ("app.main._check_radar_schedule", AsyncMock()),
            ("app.main._check_monitor_ai_schedule", AsyncMock()),
            ("app.main._check_monitor_schedule", AsyncMock()),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        self._temp.cleanup()

    def test_missing_platform_session_reports_neutral_message_and_code(self):
        """付费能力不再接受本地 Key：未登录时提示登录，模拟通路时提示切换真实平台。"""
        with patch("app.main.workspace_store", self.workspace), patch("app.main.load_settings") as settings:
            settings.return_value = AppSettings(workbench_platform_mode="mock")
            with TestClient(app) as client:
                response = client.post("/api/radar/keywords", json={"accountId": self.account["id"], "text": "自动剪辑"})
                self.assertEqual(response.status_code, 401)
                detail = response.json()["detail"]
                self.assertEqual(detail, {"code": "unauthorized", "message": "请先登录后再使用付费能力。"})
                self.assertEqual(sanitize_message(detail["message"]), detail["message"])

                self.subscriptions.save({"session": {"accessToken": "test-redaction-session"}})
                response = client.post("/api/radar/keywords", json={"accountId": self.account["id"], "text": "自动剪辑"})

        self.assertEqual(response.status_code, 409)
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "platform_mode_required")
        self.assertEqual(detail["message"], "当前为模拟通路，付费能力需要切换到真实创作服务平台后使用。")
        self.assertEqual(sanitize_message(detail["message"]), detail["message"])

    def test_monitor_upstream_failure_returns_neutral_message(self):
        from app.creation_data import PlatformDataError

        class FailingClient:
            request_count = 0

            async def query(self, capability, params=None, cursor=None):
                raise PlatformDataError("upstream_unavailable", "数据服务暂时不可用，请稍后重试。")

        self.subscriptions.save({"session": {"accessToken": "test-redaction-session"}})
        with patch("app.main.workspace_store", self.workspace), patch("app.main._data_client", return_value=FailingClient()) as data_client:
            with TestClient(app) as client:
                response = client.post(
                    f"/api/monitor/bloggers?accountId={self.account['id']}",
                    json={"shareText": f"https://www.douyin.com/user/{SEC_UID}"},
                )

        # 采集走创作服务后，供应商错误码与原文根本不会到工作台。
        data_client.assert_called_once()
        self.assertEqual(response.status_code, 502)
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "upstream_unavailable")
        self.assertEqual(detail["message"], "数据服务暂时不可用，请稍后重试。")
        self.assertNotIn("data_service", json.dumps(detail, ensure_ascii=False).lower())
        self.assertNotIn(BRAND_URL, json.dumps(detail, ensure_ascii=False))

    def test_radar_suggest_failure_returns_neutral_message(self):
        from app.creation_data import PlatformDataError

        class FailingClient:
            async def query(self, capability, params=None, cursor=None):
                raise PlatformDataError("upstream_unavailable", "数据服务暂时不可用，请稍后重试。")

        with patch("app.main.workspace_store", self.workspace), patch("app.main.radar_store", self.radar_store), patch(
            "app.main._data_client", return_value=FailingClient()
        ):
            with TestClient(app) as client:
                response = client.post(f"/api/radar/keywords/{self.keyword['id']}/suggest")

        self.assertEqual(response.status_code, 502)
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "upstream_unavailable")
        self.assertEqual(detail["message"], "数据服务暂时不可用，请稍后重试。")
        self.assertNotIn(BRAND_URL, json.dumps(detail, ensure_ascii=False))

    def test_retired_download_endpoint_returns_no_provider_details(self):
        with TestClient(app) as client:
            response = client.post("/api/downloads", json={"shareText": "https://v.douyin.com/abc/"})
        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.json()["detail"]["code"], "legacy_download_retired")
        self.assertNotIn("media_service", response.text.lower())
        self.assertNotIn("API Key", response.text)
