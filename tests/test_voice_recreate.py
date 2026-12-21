"""Tái tạo giọng gần người thật và lưu nghiên cứu PC trên VPS."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import numpy as np

_TMP = tempfile.mkdtemp(prefix="fb-recreate-")
os.environ.setdefault("CONTROL_DATA_DIR", _TMP)
os.environ.setdefault("CONTROL_DB", str(Path(_TMP) / "server.db"))
os.environ.setdefault("CONTROL_CALL_DB", str(Path(_TMP) / "calls.db"))
os.environ.setdefault("CONTROL_CALL_AUDIO_DIR", str(Path(_TMP) / "call-audio"))
os.environ.setdefault("CONTROL_TOKEN", "test-token")
os.environ.setdefault("CONTROL_PROXIES_FILE", str(Path(_TMP) / "proxies.txt"))
os.environ.setdefault("CONTROL_PACKAGES_DIR", str(Path(_TMP) / "packages"))
Path(_TMP, "proxies.txt").write_text("", encoding="utf-8")

from control_plane.call_store import (  # noqa: E402
    add_recording,
    add_voice_clip,
    count_lessons_for_recording,
    get_recording_by_sha,
    init_db,
    list_pc_research,
    list_voice_clips,
)
from control_plane.pc_research import (  # noqa: E402
    apply_pc_report,
    ingest_payload,
    mechanism_catalog,
)
from control_plane.voice_enroll import consent_allows_clone  # noqa: E402
from control_plane.voice_recreate import (  # noqa: E402
    concat_wavs,
    cover_units,
    pitch_factor,
    plan_recreation,
    recreate_line,
)


def _write_tone(path: Path, hz: float, seconds: float = 0.4, sr: int = 16000) -> None:
    import wave

    samples = (0.3 * np.sin(2 * np.pi * hz * np.arange(int(sr * seconds)) / sr) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sr)
        handle.writeframes(samples.tobytes())


class VoiceRecreateTests(unittest.TestCase):
    def test_unit_select_prefers_real_agent_clip(self) -> None:
        clips = [
            {
                "id": "c1",
                "role": "agent",
                "text": "Dạ em gọi từ Hai Hoa về nước mắm.",
                "storedName": "a.wav",
                "quality": 88,
                "agentId": "C1",
                "pitchHz": 165,
            },
            {
                "id": "c2",
                "role": "agent",
                "text": "Giá em vừa nói là giá trên đơn.",
                "storedName": "b.wav",
                "quality": 90,
                "agentId": "C1",
            },
        ]
        units = cover_units("Dạ em gọi từ Hai Hoa về nước mắm.", clips)
        self.assertTrue(units)
        self.assertEqual(units[0]["kind"], "clip")
        self.assertEqual(units[0]["clipId"], "c1")
        plan = plan_recreation("Dạ em gọi từ Hai Hoa về nước mắm.", clips, agent_id="C1")
        self.assertGreaterEqual(plan["coverage"], 0.99)
        self.assertEqual(plan["engineHint"], "clip")
        self.assertEqual(plan["gapCount"], 0)

    def test_gaps_for_unmatched_slots(self) -> None:
        clips = [
            {
                "id": "c1",
                "role": "agent",
                "text": "Dạ em gọi từ Hai Hoa về nước mắm.",
                "quality": 80,
                "agentId": "C1",
            }
        ]
        units = cover_units("Anh chị lấy hai chai giao phường bảy giúp em.", clips)
        self.assertTrue(any(unit["kind"] == "gap" for unit in units))
        plan = plan_recreation("Anh chị lấy hai chai giao phường bảy giúp em.", clips, agent_id="C1")
        self.assertLess(plan["coverage"], 0.5)

    def test_pitch_factor_clamped(self) -> None:
        self.assertEqual(pitch_factor(0, 160), 1.0)
        self.assertGreaterEqual(pitch_factor(185, 120), 0.88)
        self.assertLessEqual(pitch_factor(120, 220), 1.15)

    def test_clone_blocked_without_consent(self) -> None:
        self.assertFalse(consent_allows_clone(None))
        self.assertFalse(consent_allows_clone({"role": "agent", "agreed": False}))
        self.assertFalse(consent_allows_clone({"role": "customer", "agreed": True}))
        self.assertTrue(consent_allows_clone({"role": "agent", "agreed": True, "revoked": False}))

    def test_concat_and_recreate_from_clip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            a = folder / "a.wav"
            b = folder / "b.wav"
            dest = folder / "out.wav"
            _write_tone(a, 180, 0.35)
            _write_tone(b, 190, 0.35)
            self.assertTrue(concat_wavs([a, b], dest, pause_sec=0.05))
            self.assertGreater(dest.stat().st_size, 200)
            clip = {
                "id": "c1",
                "role": "agent",
                "text": "Dạ em gọi từ Hai Hoa về nước mắm.",
                "storedName": "a.wav",
                "quality": 90,
                "agentId": "C1",
                "pitchHz": 180,
            }
            built = recreate_line(
                "Dạ em gọi từ Hai Hoa về nước mắm.",
                [clip],
                folder,
                folder / "line.wav",
                agent_id="C1",
            )
            self.assertTrue(built.get("ok"), built)
            self.assertEqual(built.get("engine"), "clip")

    def test_vps_keeps_pc_research_without_replacing_clips(self) -> None:
        db = Path(_TMP) / "research.db"
        init_db(db)
        recording = add_recording(
            db,
            original_name="cuoc.wav",
            stored_name="cuoc.wav",
            byte_size=1000,
            transcript="NV: xin chào",
            phone="0901234567",
            purpose="close_order",
            sha256="abc123",
        )
        add_voice_clip(
            db,
            {
                "recordingId": recording["id"],
                "text": "Dạ em gọi từ Hai Hoa.",
                "storedName": "nv.wav",
                "quality": 80,
                "agentId": "C1",
            },
        )
        report = {
            "quality": {"score": 77, "notes": ["pc"]},
            "status": "ready",
            "aligned": True,
            "turns": [{"role": "agent", "text": "xin chào"}],
            "lessons": [
                {
                    "kind": "opening",
                    "agentText": "Dạ em gọi từ Hai Hoa.",
                    "status": "ready",
                    "quality": 80,
                }
            ],
            "outcome": "interested",
        }
        saved = ingest_payload(
            db,
            {
                "kind": "report",
                "key": "abc123",
                "recordingId": recording["id"],
                "sha256": "abc123",
                "payload": report,
            },
        )
        self.assertTrue(saved["applied"]["ok"])
        self.assertEqual(count_lessons_for_recording(db, recording["id"]), 1)
        ingest_payload(db, {"kind": "mechanisms", "key": "catalog", "payload": mechanism_catalog()})
        ingest_payload(db, {"kind": "voice-bank", "key": "voice-bank.json", "payload": {"clipCount": 1}})
        kinds = {item["kind"] for item in list_pc_research(db, limit=20)}
        self.assertIn("report", kinds)
        self.assertIn("mechanisms", kinds)
        self.assertIn("voice-bank", kinds)
        self.assertEqual(len(list_voice_clips(db)), 1)
        self.assertEqual(get_recording_by_sha(db, "abc123")["id"], recording["id"])
        again = apply_pc_report(db, recording["id"], report, sha256="abc123")
        self.assertEqual(again["lessonsAdded"], 0)
        catalog = mechanism_catalog()
        self.assertGreaterEqual(catalog["count"], 10)
        self.assertEqual(catalog["pcRole"], "read-and-analyze")
        self.assertEqual(catalog["vpsRole"], "permanent-store")

    def test_hub_accepts_pc_push_without_reanalyze(self) -> None:
        from fastapi.testclient import TestClient

        from control_plane.app import app
        from control_plane.settings import settings

        settings.call_db_path = Path(_TMP) / "hub-calls.db"
        settings.call_audio_dir = Path(_TMP) / "hub-audio"
        settings.ensure_dirs()
        init_db(settings.call_db_path)
        client = TestClient(app)
        headers = {"Authorization": "Bearer test-token"}
        wav = Path(_TMP) / "pc-push.wav"
        _write_tone(wav, 170, 0.5)
        with wav.open("rb") as handle:
            uploaded = client.post(
                "/v1/calls/recordings",
                headers=headers,
                files={"file": ("pc-push.wav", handle, "audio/wav")},
                data={
                    "transcript": "NV: Dạ em gọi từ Hai Hoa về nước mắm.",
                    "purpose": "close_order",
                    "source": "pc",
                    "skipAnalyze": "1",
                    "sha256": "pc-push-sha",
                },
            )
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        recording_id = uploaded.json()["id"]
        lessons = client.get("/v1/calls/lessons", headers=headers)
        self.assertEqual(lessons.status_code, 200)
        self.assertEqual(lessons.json()["voice"]["clipCount"], 0)
        ingested = client.post(
            "/v1/calls/pc-research",
            headers=headers,
            json={
                "kind": "report",
                "key": "pc-push-sha",
                "recordingId": recording_id,
                "sha256": "pc-push-sha",
                "payload": {
                    "quality": {"score": 80, "notes": []},
                    "status": "ready",
                    "aligned": True,
                    "turns": [],
                    "lessons": [{"kind": "opening", "agentText": "Dạ em gọi từ Hai Hoa.", "status": "ready"}],
                },
            },
        )
        self.assertEqual(ingested.status_code, 200, ingested.text)
        listed = client.get("/v1/calls/pc-research", headers=headers)
        self.assertEqual(listed.status_code, 200)
        self.assertGreaterEqual(listed.json()["count"], 1)
        mechanisms = client.get("/v1/calls/voice/mechanisms", headers=headers)
        self.assertEqual(mechanisms.status_code, 200)
        self.assertEqual(mechanisms.json()["pcRole"], "read-and-analyze")


if __name__ == "__main__":
    unittest.main()
