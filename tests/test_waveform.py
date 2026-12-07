import struct
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.waveform import DEFAULT_BUCKET_COUNT, audio_waveform_peaks


class AudioWaveformPeaksTest(unittest.TestCase):
    def test_uses_dense_peak_buckets_for_narrow_timeline_bars(self):
        self.assertEqual(DEFAULT_BUCKET_COUNT, 240)

    def test_extracts_normalized_peaks_from_local_audio_and_caches_them(self):
        """The split timeline must follow the downloaded audio instead of demo amplitudes."""
        pcm = struct.pack("<8f", 0.0, 0.2, -0.5, 0.1, 0.8, -0.4, 0.25, -1.0)
        with TemporaryDirectory() as temp_dir:
            audio_path = Path(temp_dir) / "audio.mp3"
            audio_path.write_bytes(b"audio")
            with patch("app.waveform.subprocess.run") as run:
                run.return_value = subprocess.CompletedProcess([], 0, stdout=pcm, stderr=b"")
                first = audio_waveform_peaks(audio_path, bucket_count=4)
                second = audio_waveform_peaks(audio_path, bucket_count=4)

            self.assertEqual(first, [0.2, 0.5, 0.8, 1.0])
            self.assertEqual(second, first)
            self.assertEqual(run.call_count, 1)

    def test_returns_no_peaks_when_audio_cannot_be_decoded(self):
        with TemporaryDirectory() as temp_dir:
            audio_path = Path(temp_dir) / "audio.mp3"
            audio_path.write_bytes(b"audio")
            with patch("app.waveform.subprocess.run", side_effect=FileNotFoundError):
                self.assertEqual(audio_waveform_peaks(audio_path), [])
