"""Phân tích sâu ghi âm trên PC và lưu kho giọng."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from control_plane.pc_voice_lab import (
    analyze_one,
    conversation_metrics,
    decode_pcm,
    estimate_pitch_hz,
    load_config,
    pcm_metrics,
    probe_pc,
    run_lab,
    silence_metrics,
)

VTT = """WEBVTT

00:00:00.200 --> 00:00:01.400
NV: Dạ em gọi từ Hai Hoa về nước mắm.

00:00:01.800 --> 00:00:02.600
Khách: Đắt quá.

00:00:03.000 --> 00:00:04.200
NV: Giá em vừa nói là giá trên đơn. Anh chị vẫn muốn đặt không ạ?
"""


def _tone_wav(path: Path) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=180:duration=1.2",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono:d=0.4",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:duration=0.8",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono:d=0.4",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=200:duration=1.2",
            "-filter_complex",
            "[0][1][2][3][4]concat=n=5:v=0:a=1",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=20,
    )


class PcVoiceLabTests(unittest.TestCase):
    def test_probe_pc_has_cpu_and_ffmpeg(self) -> None:
        pc = probe_pc()
        self.assertGreaterEqual(pc["cpuCount"], 1)
        self.assertTrue(pc["ffmpeg"])
        self.assertGreaterEqual(pc["workers"], 1)

    def test_load_config_creates_from_example(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pc-call-lab.json"
            cfg = load_config(path)
            self.assertTrue(path.is_file())
            self.assertEqual(cfg["purpose"], "close_order")
            self.assertIn("minClipSnrDb", cfg)

    def test_analyze_one_extracts_metrics_and_agent_clips(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "cuoc-goi.wav"
            voice = Path(tmp) / "voice"
            voice.mkdir()
            _tone_wav(wav)
            report = analyze_one(
                wav,
                recording_id="rec-pc",
                transcript=VTT,
                outcome="interested",
                voice_dir=voice,
                cfg={"minClipSnrDb": 0, "minClipSec": 0.3, "maxClipSec": 12},
            )
            self.assertGreater(report["file"]["durationSec"], 3)
            self.assertIn("snrDb", report["audio"])
            self.assertIn("speechRatio", report["silence"])
            self.assertGreaterEqual(report["conversation"]["agentTurns"], 2)
            self.assertTrue(report["aligned"])
            self.assertTrue(report["clips"])
            self.assertTrue(all(clip["role"] == "agent" for clip in report["clips"]))
            self.assertTrue(any(item["kind"] == "objection" for item in report["lessons"]))
            self.assertFalse(report["discountLeak"])
            samples = decode_pcm(wav)
            self.assertGreater(samples.size, 1000)
            self.assertGreater(pcm_metrics(samples)["rms"], 0)
            pitch = estimate_pitch_hz(samples)
            self.assertGreater(pitch, 70)
            self.assertIn("spectralCentroidHz", report["audio"])
            self.assertIn("stereo", report)
            self.assertGreaterEqual(report["intel"]["score"], 40)

    def test_run_lab_writes_library_for_later_calls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            incoming = Path(tmp) / "in"
            output = Path(tmp) / "out"
            incoming.mkdir()
            wav = incoming / "ity-1.wav"
            _tone_wav(wav)
            old = wav.stat().st_mtime - 5
            os.utime(wav, (old, old))
            (incoming / "ity-1.vtt").write_text(VTT, encoding="utf-8")
            (incoming / "ity-1.json").write_text(
                json.dumps({"phone": "0901234567", "outcome": "interested"}),
                encoding="utf-8",
            )
            summary = run_lab(
                {"workers": 1, "minClipSnrDb": 0, "minClipSec": 0.3, "purpose": "close_order"},
                recordings_dir=incoming,
                output_dir=output,
            )
            self.assertEqual(summary["recordings"], 1)
            self.assertGreaterEqual(summary["clipsKept"], 1)
            self.assertGreater(summary["medianPitchHz"], 70)
            self.assertTrue((output / "calls.db").is_file())
            self.assertTrue((output / "voice-index.json").is_file())
            self.assertTrue((output / "lessons-index.json").is_file())
            self.assertTrue((output / "summary.json").is_file())
            self.assertTrue((output / "bao-cao.html").is_file())
            index = json.loads((output / "voice-index.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual(index["clipCount"], 1)
            report = json.loads(next((output / "reports").glob("*.json")).read_text(encoding="utf-8"))
            self.assertIn("intel", report)
            self.assertIn("objectionTopics", report["intel"])
            self.assertIn("gia", report["intel"]["objectionTopics"])
            self.assertGreater(report["clips"][0].get("snrDb") or 0, 0)
            again = run_lab(
                {"workers": 1, "minClipSnrDb": 0, "purpose": "close_order"},
                recordings_dir=incoming,
                output_dir=output,
            )
            self.assertEqual(again["newRecordings"], 0)
            self.assertEqual(again["recordings"], 1)
            self.assertEqual(again["skipped"], 1)

    def test_conversation_and_silence_helpers(self) -> None:
        turns = [
            {"role": "agent", "text": "Anh chị đặt không ạ?", "start": 0.2, "end": 1.4},
            {"role": "customer", "text": "Đắt quá", "start": 1.8, "end": 2.6},
        ]
        convo = conversation_metrics(turns)
        self.assertEqual(convo["questionCountAgent"], 1)
        self.assertGreater(convo["waitAfterQuestionSec"], 0)
        silence = silence_metrics(Path("missing.wav"), 4.0, [(0.2, 1.4), (1.8, 2.6)])
        self.assertGreater(silence["leadingSilenceSec"], 0)
        self.assertGreater(silence["speechRatio"], 0)


if __name__ == "__main__":
    unittest.main()
