import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


class AudioPreparationTest(unittest.TestCase):
    def test_ffmpeg_path_uses_homebrew_fallback_when_process_path_omits_it(self):
        """A GUI-launched server must still find Homebrew's ffmpeg."""
        from app.ffmpeg import ffmpeg_path

        def find_executable(candidate):
            return candidate if candidate == "/opt/homebrew/bin/ffmpeg" else None

        with patch("app.ffmpeg.shutil.which", side_effect=find_executable):
            self.assertEqual(ffmpeg_path(), "/opt/homebrew/bin/ffmpeg")

    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.task_dir = Path(self.temp_dir.name)
        self.video_path = self.task_dir / "video.mp4"
        self.video_path.write_bytes(b"video")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_prepare_audio_extracts_mp3_only_when_no_independent_track(self):
        from app.audio import prepare_audio

        def write_extracted_audio(command, **_kwargs):
            Path(command[-1]).write_bytes(b"mp3")
            return subprocess.CompletedProcess(command, 0)

        with patch("app.audio.ffmpeg_path", return_value="/opt/homebrew/bin/ffmpeg"), patch(
            "app.audio.subprocess.run", side_effect=write_extracted_audio
        ) as run:
            result = prepare_audio(self.video_path, None)

        self.assertEqual(result, self.task_dir / "audio.mp3")
        self.assertEqual(run.call_args.args[0][0], "/opt/homebrew/bin/ffmpeg")

    def test_prepare_audio_keeps_independent_audio(self):
        from app.audio import prepare_audio

        independent_audio = self.task_dir / "audio.m4a"
        independent_audio.write_bytes(b"audio")

        with patch("app.audio.subprocess.run") as run:
            result = prepare_audio(self.video_path, independent_audio)

        self.assertEqual(result, independent_audio)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
