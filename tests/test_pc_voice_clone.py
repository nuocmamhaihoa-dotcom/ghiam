"""Chỉ số tái tạo giọng nhân viên từ báo cáo và file âm."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from control_plane.pc_audio_metrics import decode_pcm, hnr_db, voice_timbre_metrics
from control_plane.pc_voice_clone import clone_profile


def _tone_wav(path: Path) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=180:duration=4",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(path),
        ],
        check=True,
        capture_output=True,
    )


class VoiceCloneTests(unittest.TestCase):
    def test_timbre_metrics_on_voiced_tone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "tone.wav"
            _tone_wav(wav)
            samples = decode_pcm(wav)
            self.assertGreater(hnr_db(samples), 0)
            metrics = voice_timbre_metrics(samples, [(0.2, 3.5)])
            self.assertGreater(metrics["pitchRangeHz"], 0)
            self.assertIn("formantF1Hz", metrics)
            self.assertIn("usableBandwidthHz", metrics)

    def test_clone_profile_marks_short_agent_audio(self) -> None:
        report = {
            "audio": {"snrDb": 14, "clippingRatio": 0, "jitter": 0.01},
            "clips": [{"duration": 1.2, "quality": 70, "text": "Dạ em chào anh", "rms": 0.08}],
            "turns": [
                {"role": "agent", "text": "Dạ em chào anh, giá này đã gồm giao hàng.", "start": 0.2, "end": 1.4},
                {"role": "customer", "text": "Được", "start": 1.8, "end": 2.2},
            ],
            "hasTranscript": True,
            "diarization": {"overlapSec": 0},
        }
        profile = clone_profile(report)
        self.assertEqual(profile["tier"], "chua_du")
        self.assertFalse(profile["ready"])
        self.assertIn("chưa đủ 3 giây giọng nhân viên sạch", profile["blockers"])

    def test_clone_profile_ready_when_clean_agent_speech_is_long_enough(self) -> None:
        report = {
            "audio": {"snrDb": 16, "clippingRatio": 0, "jitter": 0.01},
            "clips": [
                {"duration": 4.0, "quality": 80, "text": "Dạ giá trên đơn là chín mươi nghìn.", "rms": 0.09},
                {"duration": 3.5, "quality": 78, "text": "Anh chị nhận hàng vào chiều mai được không ạ?", "rms": 0.08},
            ],
            "turns": [
                {"role": "agent", "text": "Dạ giá trên đơn là chín mươi nghìn.", "start": 0.2, "end": 4.2},
                {"role": "customer", "text": "Được em", "start": 4.8, "end": 5.4},
                {"role": "agent", "text": "Anh chị nhận hàng vào chiều mai được không ạ?", "start": 5.8, "end": 9.3},
            ],
            "hasTranscript": True,
            "diarization": {"overlapSec": 0.2},
        }
        profile = clone_profile(report)
        self.assertGreaterEqual(profile["cleanAgentSec"], 3)
        self.assertGreaterEqual(profile["toneKinds"], 4)
        self.assertTrue(profile["ready"])
        self.assertEqual(profile["tier"], "instant")


if __name__ == "__main__":
    unittest.main()
