"""Phân tích ghi âm, bài học chốt đơn, và đoạn giọng nhân viên."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="fb-learn-")
os.environ["CONTROL_DATA_DIR"] = _TMP
os.environ["CONTROL_DB"] = str(Path(_TMP) / "server.db")
os.environ["CONTROL_CALL_DB"] = str(Path(_TMP) / "calls.db")
os.environ["CONTROL_CALL_AUDIO_DIR"] = str(Path(_TMP) / "call-audio")
os.environ["CONTROL_TOKEN"] = "test-token"
os.environ["CONTROL_PROXIES_FILE"] = str(Path(_TMP) / "proxies.txt")
os.environ["CONTROL_PACKAGES_DIR"] = str(Path(_TMP) / "packages")
os.environ["CONTROL_PROXY_CHECK_SEC"] = "86400"
Path(_TMP, "proxies.txt").write_text("", encoding="utf-8")

from fastapi.testclient import TestClient  # noqa: E402

from control_plane.app import app  # noqa: E402
from control_plane.call_close import reply, start_session  # noqa: E402
from control_plane.call_learn import (  # noqa: E402
    align_turns,
    extract_lessons,
    match_voice_clip,
    parse_timed_transcript,
    pick_lesson_reply,
)
from control_plane.call_store import init_db as init_call_db  # noqa: E402
from control_plane.call_store import save_desk_settings  # noqa: E402
from control_plane.settings import settings  # noqa: E402

SHOP = {"name": "Hai Hoa", "address": "12 Nguyễn Trãi, Quận 1"}
CUSTOMER = {
    "id": "khach-close",
    "name": "Lan",
    "phone": "0901234567",
    "orderContent": "Nước mắm 500ml",
    "codAmount": "99000",
}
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
            "sine=frequency=440:duration=1.2",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono:d=0.4",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=660:duration=0.8",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono:d=0.4",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=520:duration=1.2",
            "-filter_complex",
            "[0][1][2][3][4]concat=n=5:v=0:a=1",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=20,
    )


class CallLearnUnitTests(unittest.TestCase):
    def test_vtt_keeps_roles_and_times(self) -> None:
        turns = parse_timed_transcript(VTT)
        self.assertEqual(len(turns), 3)
        self.assertEqual(turns[0]["role"], "agent")
        self.assertEqual(turns[1]["role"], "customer")
        self.assertAlmostEqual(turns[0]["start"], 0.2, places=2)
        self.assertIn("Đắt quá", turns[1]["text"])

    def test_lessons_skip_discount_and_keep_objection(self) -> None:
        turns = parse_timed_transcript(VTT)
        lessons = extract_lessons(turns, outcome="interested", recording_id="rec1")
        kinds = {item["kind"] for item in lessons}
        self.assertIn("objection", kinds)
        blocked = extract_lessons(
            [
                {"role": "customer", "text": "giảm giá đi"},
                {"role": "agent", "text": "Em giảm giá cho anh chị."},
            ],
            outcome="interested",
            recording_id="rec2",
        )
        self.assertFalse(any(item.get("agentText") for item in blocked))

    def test_lesson_reply_holds_price(self) -> None:
        state, _opening = start_session(shop=SHOP, customer=CUSTOMER, purpose="close_order")
        state["step"] = "close_offer"
        state["lessons"] = [
            {
                "kind": "objection",
                "status": "ready",
                "quality": 80,
                "outcome": "interested",
                "customerText": "Đắt quá",
                "agentText": "Giá em vừa nói là giá trên đơn. Anh chị vẫn muốn đặt không ạ?",
            }
        ]
        _state, line = reply(state, "đắt quá")
        self.assertIn("giá trên đơn", line)

    def test_discount_lesson_is_not_used(self) -> None:
        line = pick_lesson_reply(
            [
                {
                    "kind": "objection",
                    "status": "approved",
                    "quality": 90,
                    "customerText": "đắt quá",
                    "agentText": "Em giảm giá còn 80 nghìn.",
                }
            ],
            kind="objection",
            customer_text="đắt quá",
            state={"shopName": "Hai Hoa", "draft": CUSTOMER},
        )
        self.assertEqual(line, "")

    def test_voice_clip_matches_agent_line_only(self) -> None:
        clips = [
            {"id": "c1", "role": "customer", "text": "Đắt quá"},
            {"id": "a1", "role": "agent", "text": "Giá em vừa nói là giá trên đơn."},
        ]
        matched = match_voice_clip(clips, "Giá em vừa nói là giá trên đơn.")
        self.assertIsNotNone(matched)
        self.assertEqual(matched["id"], "a1")
        self.assertIsNone(match_voice_clip(clips, "Đắt quá"))

    def test_align_uses_vtt_times(self) -> None:
        turns = parse_timed_transcript(VTT)
        aligned, ok = align_turns(turns, [])
        self.assertTrue(ok)
        self.assertEqual(aligned[2]["role"], "agent")


class CallLearnApiTests(unittest.TestCase):
    def setUp(self) -> None:
        settings.data_dir = Path(_TMP)
        settings.db_path = Path(_TMP) / "server.db"
        settings.call_db_path = Path(_TMP) / "calls.db"
        settings.call_audio_dir = Path(_TMP) / "call-audio"
        settings.token = "test-token"
        settings.page_token = "page-token"
        settings.ensure_dirs()
        if settings.call_db_path.exists():
            settings.call_db_path.unlink()
        init_call_db(settings.call_db_path)
        save_desk_settings(settings.call_db_path, {"hourStart": 0, "hourEnd": 24})
        self.client = TestClient(app)
        self.headers = {"Authorization": "Bearer test-token"}

    def test_analyze_saves_lessons_and_agent_clips(self) -> None:
        wav = Path(_TMP) / "cuoc-goi.wav"
        _tone_wav(wav)
        with wav.open("rb") as handle:
            uploaded = self.client.post(
                "/v1/calls/recordings",
                headers=self.headers,
                files={"file": ("cuoc-goi.wav", handle, "audio/wav")},
                data={"transcript": VTT, "purpose": "close_order"},
            )
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        recording_id = uploaded.json()["id"]
        labeled = self.client.post(
            f"/v1/calls/recordings/{recording_id}/transcript",
            headers=self.headers,
            json={"transcript": VTT, "outcome": "interested"},
        )
        self.assertEqual(labeled.status_code, 200, labeled.text)
        analyzed = self.client.post(
            f"/v1/calls/recordings/{recording_id}/analyze",
            headers=self.headers,
        )
        self.assertEqual(analyzed.status_code, 200, analyzed.text)
        body = analyzed.json()
        self.assertGreaterEqual(body["quality"]["score"], 60)
        self.assertTrue(body["aligned"])
        self.assertTrue(any(item["kind"] == "objection" for item in body["lessons"]))
        self.assertTrue(body["clips"])
        self.assertTrue(all(clip["role"] == "agent" for clip in body["clips"]))
        clip_id = body["clips"][0]["id"]
        audio = self.client.get(f"/v1/calls/voice/clips/{clip_id}/audio", headers=self.headers)
        self.assertEqual(audio.status_code, 200)
        self.assertGreater(len(audio.content), 100)

        approved = self.client.post(
            f"/v1/calls/recordings/{recording_id}/lessons/approve",
            headers=self.headers,
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        lessons = self.client.get("/v1/calls/lessons", headers=self.headers)
        self.assertEqual(lessons.status_code, 200)
        self.assertGreaterEqual(lessons.json()["voice"]["clipCount"], 1)

        reset = self.client.post(
            f"/v1/calls/recordings/{recording_id}/voice-clips/reset",
            headers=self.headers,
        )
        self.assertEqual(reset.status_code, 200, reset.text)
        clip_wav = Path(_TMP) / "clip-nv.wav"
        _tone_wav(clip_wav)
        with clip_wav.open("rb") as handle:
            uploaded_clip = self.client.post(
                f"/v1/calls/recordings/{recording_id}/voice-clips",
                headers=self.headers,
                files={"file": ("clip-nv.wav", handle, "audio/wav")},
                data={
                    "text": "Giá em vừa nói là giá trên đơn.",
                    "start": "3.0",
                    "end": "4.2",
                    "duration": "1.2",
                    "outcome": "interested",
                },
            )
        self.assertEqual(uploaded_clip.status_code, 200, uploaded_clip.text)
        self.assertEqual(uploaded_clip.json()["role"], "agent")
        played = self.client.get(
            f"/v1/calls/voice/clips/{uploaded_clip.json()['id']}/audio",
            headers=self.headers,
        )
        self.assertEqual(played.status_code, 200)
        status = self.client.get("/v1/calls/voice/status", headers=self.headers)
        self.assertEqual(status.status_code, 200, status.text)
        self.assertIn("tts", status.json())
        tts = self.client.post("/v1/calls/tts", headers=self.headers, json={"text": "Giá 99000 đồng"})
        self.assertIn(tts.status_code, {200, 503})


if __name__ == "__main__":
    unittest.main()
