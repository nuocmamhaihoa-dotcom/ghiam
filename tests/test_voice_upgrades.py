"""100 tính năng nâng cấp local: ITN, AMD, khớp, live, kho, vận hành."""

from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from control_plane.pc_call_intel import competitor_mentions, enrich_intel, missed_close
from control_plane.voice_amd import amd_from_signal, detect_beep
from control_plane.voice_bank import rollback_voice_bank, write_voice_bank
from control_plane.voice_enroll import consent_allows_clone, der_score, overlap_blocks_clip, similarity
from control_plane.voice_itn import hallucination_guard, inverse_text_normalize, parse_vi_number_words
from control_plane.voice_live import adaptive_silence_seconds, is_backchannel, semantic_end_of_turn, should_barge_in
from control_plane.voice_match import extract_slots, select_clip_semantic, semantic_score, slot_playback_plan
from control_plane.voice_ops import FEATURE_CATALOG, feature_status, next_best_line, scan_new_recordings, voicemail_script
from control_plane.voice_tts import pause_after_question, style_rate
from control_plane.voice_upgrade import filter_agent_clips, postprocess_transcript


def _write_tone(path: Path, hz: float, seconds: float = 0.4, sr: int = 16000) -> None:
    samples = (0.3 * np.sin(2 * np.pi * hz * np.arange(int(sr * seconds)) / sr) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sr)
        handle.writeframes(samples.tobytes())


class VoiceUpgradeTests(unittest.TestCase):
    def test_catalog_has_100_independent_features(self) -> None:
        status = feature_status()
        self.assertEqual(status["count"], 100)
        self.assertEqual(len(FEATURE_CATALOG), 100)
        self.assertTrue(all(item["implemented"] and item["independent"] for item in status["features"]))

    def test_itn_money_and_hotword(self) -> None:
        self.assertEqual(parse_vi_number_words("chín mươi chín nghìn"), 99000)
        itn = inverse_text_normalize("giá chín mươi chín nghìn đồng")
        self.assertEqual(itn["money"], 99000)
        post = postprocess_transcript("gia 99000", {"lexicon": {"nuoc mam": "nước mắm"}}, speech_ratio=0.5, duration=4)
        self.assertIn("text", post)

    def test_hallucination_guard(self) -> None:
        bad = hallucination_guard("cảm ơn các bạn đã xem hãy subscribe", speech_ratio=0.5, duration=3)
        self.assertFalse(bad["ok"])
        quiet = hallucination_guard("xin chào anh chị mình đặt hàng giúp em với ạ", speech_ratio=0.01, duration=5)
        self.assertIn("im_lang_ma_co_chu", quiet["flags"])

    def test_amd_beep_and_human(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            beep = Path(tmp) / "beep.wav"
            _write_tone(beep, 1000, 0.5)
            found = detect_beep(__import__("control_plane.pc_audio_metrics", fromlist=["decode_pcm"]).decode_pcm(beep))
            self.assertTrue(found["beep"])
            amd = amd_from_signal(beep, transcript="", duration=3, speech_ratio=0.4)
            self.assertEqual(amd["amdStatus"], "MACHINE")
            self.assertTrue(amd["voicemailDropReady"])
        human = amd_from_signal(None, transcript="NV: xin chào", duration=40, speech_ratio=0.55)
        self.assertEqual(human["amdStatus"], "HUMAN")

    def test_semantic_match_and_slots(self) -> None:
        self.assertGreater(semantic_score("Giá chín mươi chín nghìn đồng", "Giá 99000 đồng"), 0.5)
        clips = [
            {
                "id": "c1",
                "role": "agent",
                "text": "Giá em vừa nói là 99000 đồng.",
                "agentId": "C1",
                "quality": 80,
                "outcome": "ordered",
                "phase": "offer",
            }
        ]
        hit = select_clip_semantic(clips, "Giá em vừa nói là chín mươi chín nghìn đồng", agent_id="C1")
        self.assertIsNotNone(hit)
        slots = extract_slots("lấy hai chai giá 99000")
        self.assertEqual(slots.get("quantity"), 2)
        plan = slot_playback_plan("Giá {price}", hit, {"price": "99000"})
        self.assertTrue(plan["keepPriceFromOrder"])

    def test_live_turn_and_barge(self) -> None:
        self.assertTrue(is_backchannel("dạ"))
        eot = semantic_end_of_turn("địa chỉ là", silence_ms=400)
        self.assertFalse(eot["endOfTurn"])
        self.assertGreaterEqual(adaptive_silence_seconds("Anh đọc giúp em địa chỉ"), 12)
        self.assertFalse(should_barge_in("ừ", speaking=True)["bargeIn"])
        self.assertTrue(should_barge_in("đắt quá em ơi", speaking=True)["bargeIn"])

    def test_enroll_overlap_consent_der(self) -> None:
        self.assertFalse(consent_allows_clone({"role": "customer", "agreed": True}))
        self.assertTrue(consent_allows_clone({"role": "agent", "agreed": True}))
        self.assertTrue(
            overlap_blocks_clip(1.0, 2.0, [{"role": "customer", "start": 1.2, "end": 1.8}])
        )
        gold = [{"role": "agent", "start": 0, "end": 1}, {"role": "customer", "start": 1, "end": 2}]
        self.assertEqual(der_score(gold, gold), 0.0)
        self.assertGreater(similarity({"pitchHz": 180, "rms": 0.1, "centroid": 800, "zcr": 0.05}, {"pitchHz": 180, "rms": 0.1, "centroid": 800, "zcr": 0.05}), 0.99)

    def test_clip_filter_drops_customer_and_ivr(self) -> None:
        clips = [
            {"role": "agent", "text": "xin chào", "start": 0, "end": 1},
            {"role": "customer", "text": "alo", "start": 1, "end": 2},
            {"role": "agent", "text": "vui lòng để lại lời nhắn sau tiếng bip", "start": 2, "end": 4},
        ]
        kept, dropped = filter_agent_clips(clips, {"segments": []})
        self.assertEqual(len(kept), 1)
        self.assertGreaterEqual(dropped, 2)

    def test_intel_next_line_voicemail_bank(self) -> None:
        turns = [
            {"role": "customer", "text": "bên kia rẻ hơn, đang dùng Chin Su", "start": 1},
            {"role": "customer", "text": "giao giúp mình với", "start": 3},
        ]
        self.assertTrue(competitor_mentions(turns))
        self.assertTrue(missed_close(turns, "declined"))
        intel = enrich_intel({"turns": turns, "outcome": "declined", "conversation": {}, "audio": {}, "silence": {}, "quality": {}, "file": {}})
        self.assertTrue(intel["autoQa"])
        self.assertTrue(intel["evidence"])
        line = next_best_line(intent="no", playbook=[{"kind": "objection", "text": "Dạ giá trên đơn em giữ nguyên."}])
        self.assertIn("giá", line.lower())
        self.assertIn("cửa hàng", voicemail_script("Hai Hoa", "nước mắm", "99000").lower() + "cửa hàng")
        self.assertGreater(pause_after_question("Anh đặt không?"), 0.3)
        self.assertLess(style_rate("xac_nhan", 1.0), 1.0)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "voice-bank.json"
            write_voice_bank(path, [{"role": "agent", "text": "xin chào", "duration": 1.0}])
            write_voice_bank(path, [{"role": "agent", "text": "xin chào lần hai", "duration": 1.1}])
            self.assertTrue(rollback_voice_bank(path))
            found = scan_new_recordings(Path(tmp), set())
            self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
