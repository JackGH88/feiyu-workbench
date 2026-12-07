import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


class SafariMediaCompatibilityTest(unittest.TestCase):
    def test_preview_poster_prefers_a_saved_source_cover_inside_the_task_directory(self):
        from app.media_compat import preview_poster_status

        with TemporaryDirectory() as temp_dir:
            task_directory = Path(temp_dir)
            source = task_directory / "video.mp4"
            cover = task_directory / "video.cover.jpg"
            source.write_bytes(b"source-video")
            cover.write_bytes(b"source-cover")
            (task_directory / "video.json").write_text(
                json.dumps({"cover_file": str(cover)}), encoding="utf-8"
            )

            result = preview_poster_status(source)

        self.assertEqual(result.status, "ready")
        self.assertEqual(result.poster_path, cover.resolve())

    def test_preview_poster_extracts_and_reuses_a_first_frame_when_source_cover_is_missing(self):
        from app.media_compat import ensure_preview_poster, preview_poster_status

        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "video.mp4"
            source.write_bytes(b"source-video")

            def extract(command, **_kwargs):
                Path(command[-1]).write_bytes(b"first-frame")
                return subprocess.CompletedProcess(command, 0)

            with patch("app.media_compat.subprocess.run", side_effect=extract) as run:
                result = ensure_preview_poster(source)

            self.assertEqual(result.status, "ready")
            self.assertEqual(result.poster_path, source.with_name("video.poster.jpg"))
            self.assertEqual(result.poster_path.read_bytes(), b"first-frame")
            self.assertEqual(preview_poster_status(source).poster_path, result.poster_path)
            self.assertTrue(run.call_args.args[0][0].endswith("ffmpeg"))
            self.assertIn("-frames:v", run.call_args.args[0])

    def test_safari_safe_streams_do_not_need_a_compatibility_copy(self):
        from app.media_compat import is_safari_compatible

        self.assertTrue(
            is_safari_compatible(
                {
                    "streams": [
                        {"codec_type": "video", "codec_name": "h264", "profile": "High", "level": 42, "pix_fmt": "yuv420p"},
                        {"codec_type": "audio", "codec_name": "aac", "profile": "LC"},
                    ]
                }
            )
        )

    def test_high_level_h264_or_he_aac_requires_a_compatibility_copy(self):
        from app.media_compat import is_safari_compatible

        self.assertFalse(
            is_safari_compatible(
                {
                    "streams": [
                        {"codec_type": "video", "codec_name": "h264", "profile": "High", "level": 50, "pix_fmt": "yuv420p"},
                        {"codec_type": "audio", "codec_name": "aac", "profile": "HE-AACv2"},
                    ]
                }
            )
        )

    def test_risky_video_creates_a_faststart_safari_copy_without_replacing_source(self):
        from app.media_compat import ensure_safari_compatible, safari_compatibility_status

        probe = {
            "streams": [
                {"codec_type": "video", "codec_name": "h264", "profile": "High", "level": 50, "pix_fmt": "yuv420p"},
                {"codec_type": "audio", "codec_name": "aac", "profile": "HE-AACv2"},
            ]
        }
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "video.mp4"
            source.write_bytes(b"source-video")

            def encode(command, **_kwargs):
                Path(command[-1]).write_bytes(b"safari-video")
                return subprocess.CompletedProcess(command, 0)

            with patch("app.media_compat.probe_media", return_value=probe), patch(
                "app.media_compat.subprocess.run", side_effect=encode
            ) as run:
                result = ensure_safari_compatible(source)

            self.assertEqual(result.status, "ready")
            self.assertEqual(result.playback_path, source.with_name("video.safari.mp4"))
            self.assertEqual(result.playback_path.read_bytes(), b"safari-video")
            self.assertEqual(source.read_bytes(), b"source-video")
            self.assertEqual(safari_compatibility_status(source).status, "ready")
            self.assertEqual(safari_compatibility_status(source).playback_path, result.playback_path)
            command = run.call_args.args[0]
            self.assertIn("libx264", command)
            self.assertIn("aac", command)
            self.assertIn("+faststart", command)

    def test_existing_safari_copy_is_reused_without_running_ffmpeg_again(self):
        from app.media_compat import ensure_safari_compatible

        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "video.mp4"
            output = Path(temp_dir) / "video.safari.mp4"
            source.write_bytes(b"source-video")
            output.write_bytes(b"safari-video")

            with patch("app.media_compat.probe_media") as probe, patch("app.media_compat.subprocess.run") as run:
                result = ensure_safari_compatible(source)

            self.assertEqual(result.status, "ready")
            self.assertEqual(result.playback_path, output)
            probe.assert_not_called()
            run.assert_not_called()
