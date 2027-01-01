"""Chuẩn hóa tiếng Việt, khớp giọng, tách vai, TTS/STT fallback."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from control_plane.call_learn import match_voice_clip
from control_plane.vi_normalize import normalize_for_match, normalize_for_speech, read_number_vi, wer
from control_plane.voice_bank import agent_id_from_meta, select_clip
from control_plane.voice_diarize import diarize_file
from control_plane.voice_stt import stt_available
from control_plane.voice_tts import synthesize, tts_available


class VoiceStackTests(unittest.TestCase):
    def test_read_money_and_match_norm(self) -> None:
        self.assertEqual(read_number_vi(99000), "chín mươi chín nghìn")
        spoken = normalize_for_speech("Giá 99000 đồng")
        self.assertIn("chín mươi chín nghìn", spoken)
        self.assertIn("đồng", spoken)
        self.assertIn("quan mot", normalize_for_match("Q.1"))

    def test_wer_zero_on_same_text(self) -> None:
        self.assertEqual(wer("Giá trên đơn", "Giá trên đơn"), 0.0)
        self.assertGreater(wer("Giá trên đơn", "xin chào"), 0.3)

    def test_select_clip_near_match_and_agent(self) -> None:
        clips = [
            {"id": "a1", "role": "agent", "text": "Giá em vừa nói là 99000 đồng.", "agentId": "C1", "quality": 80},
            {"id": "a2", "role": "agent", "text": "Giá em vừa nói là 99000 đồng.", "agentId": "C2", "quality": 90},
        ]
        matched = select_clip(clips, "Giá em vừa nói là chín mươi chín nghìn đồng", agent_id="C1")
        self.assertIsNotNone(matched)
        self.assertEqual(matched["id"], "a1")
        self.assertIsNone(match_voice_clip(clips, "Đắt quá"))

    def test_agent_id_from_ity_name(self) -> None:
        self.assertEqual(agent_id_from_meta({"account": "C89394"}), "C89394")
        self.assertEqual(agent_id_from_meta({}, "C89394-PHUONG.wav"), "C89394")

    def test_diarize_stereo_assigns_two_channels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "stereo.wav"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=180:duration=0.8",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=16000:cl=mono:d=0.3",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=240:duration=0.8",
                    "-filter_complex",
                    "[0][1]concat=n=2:v=0:a=1[l];[1][2]concat=n=2:v=0:a=1[r];[l][r]join=inputs=2:channel_layout=stereo",
                    str(wav),
                ],
                check=True,
                capture_output=True,
                timeout=20,
            )
            result = diarize_file(wav, prefer_pyannote=False)
            self.assertEqual(result["engine"], "stereo")
            roles = {item["role"] for item in result["segments"]}
            self.assertTrue(roles <= {"agent", "customer"})
            self.assertTrue(result["segments"])

    def test_tts_and_stt_status_without_models(self) -> None:
        tts = tts_available()
        stt = stt_available()
        self.assertIn("available", tts)
        self.assertIn("available", stt)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "out.wav"
            built = synthesize("Giá 99000 đồng", dest)
            if not tts["available"]:
                self.assertFalse(built["ok"])
                self.assertEqual(built["engine"], "browser")
                self.assertIn("chín mươi chín nghìn", built["text"])


if __name__ == "__main__":
    unittest.main()
