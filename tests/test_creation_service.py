"""创作服务客户端与本地素材暂存：状态区分、费用上限与素材校验。"""
from __future__ import annotations

import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.creation_media import MediaStagingError, safe_filename, stage_upload
from app.creation_service import (
    DEFAULT_LINK_MAX_SECONDS,
    CreationServiceError,
    charge_ceiling_cny,
    classify_key_status,
    creation_apply_url,
    format_cny,
    normalize_base_url,
    public_error_code,
    transcription_price,
)


class ChargeCeilingTest(unittest.TestCase):
    def test_ceiling_rounds_up_to_whole_minutes_with_headroom(self):
        # 900 秒 = 15 分钟，加 1 分钟余量，单价 0.12 → 1.92
        self.assertEqual(charge_ceiling_cny(0.12, 900), "1.92")
        # 200 秒 = 3.3333 分钟（平台按秒折算分钟），加 1 分钟余量 → 4.3333 × 0.12
        self.assertEqual(charge_ceiling_cny(0.12, 200), "0.52")

    def test_missing_price_yields_no_ceiling_instead_of_a_guess(self):
        self.assertEqual(charge_ceiling_cny(0, 900), "")
        self.assertEqual(charge_ceiling_cny(0.12, 0), "0.12")

    def test_default_link_ceiling_matches_the_documented_window(self):
        self.assertEqual(DEFAULT_LINK_MAX_SECONDS, 600.0)


class ErrorMappingTest(unittest.TestCase):
    def test_each_key_problem_is_reported_separately(self):
        self.assertEqual(classify_key_status(401, "invalid_key", "创作服务 Key 无效。"), "invalid")
        self.assertEqual(classify_key_status(401, "invalid_key", "该 Key 已被撤销，请使用新的 Key。"), "revoked")
        self.assertEqual(classify_key_status(403, "permission_denied", "该 Key 已停用。"), "restricted")
        # 限流是暂时性的连接状态，不是 Key 被停用。
        self.assertEqual(classify_key_status(429, "rate_limited", "请求过于频繁。"), "")

    def test_unknown_platform_codes_collapse_to_a_neutral_code(self):
        self.assertEqual(public_error_code("insufficient_balance"), "insufficient_balance")
        self.assertEqual(public_error_code("some_vendor_error"), "upstream_unavailable")
        self.assertEqual(public_error_code(None), "upstream_unavailable")

    def test_error_messages_never_leak_platform_wording(self):
        error = CreationServiceError("invalid_key", key_status="revoked")
        self.assertEqual(error.code, "invalid_key")
        self.assertIn("撤销", error.message)
        # 平台原文只留在内部字段，对外文案固定是我们自己的中文。
        self.assertEqual(error.platform_code, "invalid_key")


class BaseUrlTest(unittest.TestCase):
    def test_base_url_is_normalized_and_drives_the_entry_points(self):
        self.assertEqual(normalize_base_url("http://127.0.0.1:8010/"), "http://127.0.0.1:8010")
        self.assertEqual(normalize_base_url(""), "http://127.0.0.1:8010")
        self.assertTrue(creation_apply_url("http://127.0.0.1:8010").endswith("/console/keys-create.html"))
        self.assertEqual(format_cny("1.800000"), "1.80")


class TranscriptionPriceTest(unittest.IsolatedAsyncioTestCase):
    async def test_price_is_read_from_the_free_services_endpoint(self):
        class FakeClient:
            async def services(self):
                return {
                    "items": [
                        {"specId": "svc.data.search", "unitPrice": "0.02", "unitPriceText": "0.02", "unitLabel": "次"},
                        {"specId": "svc.transcription", "unitPrice": "0.120000", "unitPriceText": "0.12",
                         "unitLabel": "分钟", "billingRule": "按分钟"},
                    ]
                }

        price = await transcription_price(FakeClient())
        self.assertEqual(price["unitPrice"], 0.12)
        self.assertEqual(price["unitPriceText"], "0.12")
        self.assertEqual(price["unitLabel"], "分钟")

    async def test_missing_spec_returns_zero_instead_of_guessing(self):
        class FakeClient:
            async def services(self):
                return {"items": []}

        price = await transcription_price(FakeClient())
        self.assertEqual(price["unitPrice"], 0.0)


class MediaStagingTest(unittest.TestCase):
    def test_filename_is_reduced_to_a_basename_and_checked(self):
        self.assertEqual(safe_filename("../evil.mp4"), "evil.mp4")
        with self.assertRaises(MediaStagingError):
            safe_filename("notes.txt")

    def test_rejects_an_empty_upload(self):
        with TemporaryDirectory() as temp_dir:
            with patch("app.creation_media.STAGING_DIR", Path(temp_dir)):
                with self.assertRaises(MediaStagingError):
                    stage_upload(io.BytesIO(b""), "empty.mp4")

    def test_staged_upload_reports_size_and_is_findable_by_media_id(self):
        with TemporaryDirectory() as temp_dir:
            staging = Path(temp_dir)
            with patch("app.creation_media.STAGING_DIR", staging), patch(
                "app.creation_media.probe_duration", return_value=12.5
            ):
                staged = stage_upload(io.BytesIO(b"media-bytes"), "clip.mp4")
                from app.creation_media import resolve_staged

                found = resolve_staged(staged["mediaId"])

        self.assertEqual(staged["sizeBytes"], len(b"media-bytes"))
        self.assertEqual(staged["name"], "clip.mp4")
        self.assertIsNotNone(found)
        self.assertEqual(found["durationSeconds"], 12.5)

    def test_unknown_media_id_resolves_to_nothing(self):
        with TemporaryDirectory() as temp_dir:
            with patch("app.creation_media.STAGING_DIR", Path(temp_dir)):
                from app.creation_media import resolve_staged

                self.assertIsNone(resolve_staged("CM-unknown"))
                self.assertIsNone(resolve_staged("../escape"))


if __name__ == "__main__":
    unittest.main()
