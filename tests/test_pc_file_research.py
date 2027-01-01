"""Nghiên cứu từng file và tái tạo câu từ clip nhân viên."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from control_plane.pc_file_research import recreate_from_recordings, research_payload


class FileResearchTests(unittest.TestCase):
    def test_research_payload_returns_call_and_voice_details(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            (output / "reports").mkdir()
            report = {
                "file": {"originalName": "cuoc-1.wav", "durationSec": 12, "sampleRate": 16000, "channels": 1},
                "audio": {"snrDb": 14.2, "pitchHz": 180, "jitter": 0.01, "shimmer": 0.02},
                "silence": {"speechRatio": 0.6, "silenceRatio": 0.4, "longestSilenceSec": 1.2},
                "conversation": {"agentTurns": 2, "customerTurns": 1, "talkRatioAgent": 0.55, "talkRatioCustomer": 0.45},
                "quality": {"score": 80, "notes": []},
                "intel": {"score": 72, "sentiment": "than_thien", "amdLabel": "conversation", "objectionTopics": ["gia"], "buyingSignals": ["dat"], "unansweredQuestions": 0},
                "status": "ready",
                "outcome": "ordered",
                "hasTranscript": True,
                "aligned": True,
                "transcript": "NV: Dạ em chào anh.\nKhách: Đặt giúp em.",
                "turns": [{"role": "agent", "text": "Dạ em chào anh.", "start": 0.2, "end": 1.4}],
                "lessons": [{"kind": "opening", "agentText": "Dạ em chào anh.", "customerText": ""}],
                "clips": [{"role": "agent", "text": "Dạ em chào anh.", "storedName": "clip-a.wav", "duration": 1.2, "quality": 80}],
                "voiceProfile": {"clipCount": 1, "rejectedClips": 0, "medianPitchHz": 180},
                "voiceClone": {"score": 70, "tier": "instant", "ready": True, "blockers": [], "hnrDb": 12},
                "diarization": {"engine": "stereo", "overlapSec": 0, "bargeInCount": 0},
            }
            stale = dict(report)
            stale["hasTranscript"] = False
            stale["turns"] = []
            stale["transcript"] = ""
            (output / "reports" / "a-old.json").write_text(json.dumps(stale), encoding="utf-8")
            (output / "reports" / "r1.json").write_text(json.dumps(report), encoding="utf-8")
            payload = research_payload(output, "cuoc-1.wav")
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["intel"]["score"], 72)
            self.assertEqual(payload["turns"][0]["role"], "agent")
            self.assertEqual(payload["clips"][0]["audioUrl"], "/v1/pc/voice/clips/clip-a.wav")
            self.assertIn("Đặt giúp em", payload["transcript"])

    def test_recreate_rejects_empty_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = recreate_from_recordings(Path(tmp), "  ")
            self.assertFalse(result["ok"])
            self.assertIn("Nhập câu", result["reason"])


if __name__ == "__main__":
    unittest.main()
