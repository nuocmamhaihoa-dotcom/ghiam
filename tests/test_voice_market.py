"""20 tính năng học từ phần mềm tái tạo giọng + pack chốt đơn mới."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="fb-market-")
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

from control_plane import db  # noqa: E402
from control_plane.app import app  # noqa: E402
from control_plane.call_store import init_db as init_call_db  # noqa: E402
from control_plane.call_store import save_desk_settings  # noqa: E402
from control_plane.settings import settings  # noqa: E402
from control_plane.voice_enroll import clone_agent_voice, consent_allows_clone  # noqa: E402
from control_plane.voice_market import (  # noqa: E402
    CONSENT_CHALLENGE,
    MARKET_FEATURES,
    allow_cloud_upload,
    apply_watermark,
    barge_in_cancels,
    build_close_order_pack,
    clone_guard,
    clone_tier,
    close_order_script_lines,
    commercial_license_ok,
    consent_allows_heavy_clone,
    denoise_policy,
    detect_watermark,
    gate_reference,
    live_similarity_gate,
    lock_session_agent,
    market_feature_status,
    maybe_rollback_voice_bank,
    mos_should_rollback,
    playback_priority,
    speculative_close_phases,
    step_to_phase,
    verify_consent_challenge,
)


def tearDownModule() -> None:
    shutil.rmtree(_TMP, ignore_errors=True)


class MarketFeatureTests(unittest.TestCase):
    def test_all_twenty_features_are_listed(self) -> None:
        status = market_feature_status()
        self.assertEqual(len(MARKET_FEATURES), 20)
        self.assertEqual(status["count"], 20)
        self.assertEqual(status["implemented"], 20)
        self.assertTrue(all(item["implemented"] for item in status["features"]))
        self.assertEqual(status["consentChallenge"], CONSENT_CHALLENGE)

    def test_sample_gate_instant_and_customer_forbidden(self) -> None:
        ok = gate_reference(duration_sec=8, snr_db=20, speaker_count=1, quality=80)
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["tier"], "instant")
        self.assertTrue(ok["denoiseForCloneOnly"])
        self.assertTrue(ok["keepOriginalInBank"])
        bad = gate_reference(duration_sec=8, snr_db=20, role="customer")
        self.assertFalse(bad["ok"])
        self.assertIn("customer_voice_forbidden", bad["reasons"])
        mid = gate_reference(duration_sec=60, snr_db=20)
        self.assertIn("between_instant_and_studio", mid["reasons"])
        self.assertEqual(clone_tier(400), "studio")
        self.assertEqual(clone_tier(2), "too_short")

    def test_denoise_only_for_clone(self) -> None:
        policy = denoise_policy()
        self.assertTrue(policy["clone"])
        self.assertTrue(policy["bankKeepOriginal"])
        self.assertFalse(policy["denoiseBank"])

    def test_one_agent_lock_and_playback_order(self) -> None:
        locked = lock_session_agent({}, "C1")
        again = lock_session_agent(locked, "C2")
        self.assertEqual(again["agentId"], "C1")
        self.assertTrue(again["voiceLocked"])
        self.assertEqual(playback_priority(True, 0.1, True, True), "clip")
        self.assertEqual(playback_priority(False, 1.0, True, True), "unit-select")
        self.assertEqual(playback_priority(False, 0.4, True, True), "unit-select+tts")
        self.assertEqual(playback_priority(False, 0.0, True, True), "clone")
        self.assertEqual(playback_priority(False, 0.0, False, True), "tts-local")

    def test_barge_in_and_speculative_and_voicemail_phase(self) -> None:
        hit = barge_in_cancels(speaking=True, customer_speech=True)
        self.assertTrue(hit["cancelTts"])
        self.assertTrue(hit["cancelClone"])
        miss = barge_in_cancels(speaking=True, customer_speech=False)
        self.assertFalse(miss["cancelTts"])
        self.assertIn("voicemail", speculative_close_phases())
        self.assertEqual(step_to_phase("close_offer"), "offer")

    def test_consent_challenge_and_no_customer_clone(self) -> None:
        self.assertTrue(verify_consent_challenge(CONSENT_CHALLENGE))
        self.assertFalse(verify_consent_challenge("ok luôn"))
        self.assertTrue(consent_allows_clone({"role": "agent", "agreed": True}))
        self.assertFalse(consent_allows_heavy_clone({"role": "agent", "agreed": True, "challengeOk": False}))
        self.assertTrue(
            consent_allows_heavy_clone({"role": "agent", "agreed": True, "challengeOk": True, "revoked": False})
        )
        self.assertEqual(clone_guard(role="customer")["reason"], "customer_clone_forbidden")
        self.assertEqual(clone_guard(role="agent", source="FakeYou celebrity")["reason"], "community_voice_forbidden")
        self.assertTrue(clone_guard(role="agent", source="clip-bank")["ok"])
        dest = Path(_TMP) / "clone.wav"
        blocked = clone_agent_voice("xin chào", dest, reference=dest, consent={"role": "agent", "agreed": True})
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["reason"], "need_consent_challenge")

    def test_cloud_and_license(self) -> None:
        self.assertFalse(allow_cloud_upload(role="customer"))
        self.assertTrue(allow_cloud_upload(role="agent"))
        self.assertFalse(commercial_license_ok("f5-tts")["ok"])
        self.assertFalse(commercial_license_ok("xtts")["ok"])
        self.assertTrue(commercial_license_ok("vieneu-v3")["ok"])
        self.assertTrue(commercial_license_ok("piper")["ok"])

    def test_watermark_similarity_mos_rollback(self) -> None:
        wav = Path(_TMP) / "render.wav"
        wav.write_bytes(b"RIFF" + b"\x00" * 40)
        mark = apply_watermark(wav, agent_id="C1", engine="clip")
        self.assertTrue(mark["ok"])
        found = detect_watermark(wav)
        self.assertIsNotNone(found)
        self.assertEqual(found["tag"], "GHIAM1")
        skipped = live_similarity_gate(None, {"pitchHz": 1})
        self.assertTrue(skipped["skipped"])
        self.assertTrue(live_similarity_gate({"pitchHz": 1, "rms": 1, "centroid": 1, "zcr": 1}, {"pitchHz": 1, "rms": 1, "centroid": 1, "zcr": 1})["ok"])
        self.assertFalse(mos_should_rollback([5, 4]))
        self.assertTrue(mos_should_rollback([2, 2, 2]))
        bank = Path(_TMP) / "voice-bank.json"
        bank.write_text("{}", encoding="utf-8")
        rolled = maybe_rollback_voice_bank(bank, [2, 2, 2])
        self.assertTrue(rolled["needed"])
        self.assertFalse(rolled["rolled"])

    def test_new_order_pack_fills_this_order_price_and_product(self) -> None:
        customer = {
            "id": "kh-new",
            "name": "Lan",
            "orderContent": "Mắm nhĩ 1L",
            "codAmount": "129000",
        }
        lines = close_order_script_lines(shop={"name": "Hai Hoa"}, customer=customer)
        blob = " ".join(item["text"] for item in lines)
        self.assertIn("Mắm nhĩ 1L", blob)
        self.assertIn("129000", blob)
        self.assertTrue(any(item["phase"] == "voicemail" for item in lines))
        pack = build_close_order_pack(
            shop={"name": "Hai Hoa"},
            customer=customer,
            clips=[
                {
                    "id": "cust",
                    "role": "customer",
                    "text": "alo",
                    "quality": 90,
                    "agentId": "KH",
                }
            ],
            render_now=False,
        )
        self.assertEqual(pack["purpose"], "close_order")
        self.assertGreaterEqual(pack["lineCount"], 4)
        self.assertEqual(pack["agentId"], "nv-chung")
        self.assertEqual(pack["features"], 20)


class MarketHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        settings.data_dir = Path(_TMP)
        settings.db_path = Path(_TMP) / "server.db"
        settings.call_db_path = Path(_TMP) / "calls.db"
        settings.call_audio_dir = Path(_TMP) / "call-audio"
        settings.token = "test-token"
        settings.page_token = "page-token"
        settings.ensure_dirs()
        if settings.db_path.exists():
            settings.db_path.unlink()
        if settings.call_db_path.exists():
            settings.call_db_path.unlink()
        db.init_db(settings.db_path)
        init_call_db(settings.call_db_path)
        save_desk_settings(
            settings.call_db_path,
            {"hourStart": 0, "hourEnd": 24, "maxAttempts": 4, "retryMinutes": 1, "agentId": "C1"},
        )
        self._client_cm = TestClient(app)
        self.client = self._client_cm.__enter__()
        self.headers = {"Authorization": "Bearer test-token"}
        self.client.put("/v1/calls/shop", headers=self.headers, json={"name": "Hai Hoa", "address": ""})

    def tearDown(self) -> None:
        self._client_cm.__exit__(None, None, None)

    def _import(self) -> str:
        imported = self.client.post(
            "/v1/desk/import",
            headers=self.headers,
            json={"text": "0988111222\tLan\tMam nhi 1L\t129000\n"},
        )
        self.assertEqual(imported.status_code, 200)
        leads = self.client.get("/v1/desk/leads", headers=self.headers)
        match = next(item for item in leads.json()["items"] if item["phone"] == "0988111222")
        return match["id"]

    def test_market_gate_consent_and_new_order_voice_pack(self) -> None:
        market = self.client.get("/v1/calls/voice/market", headers=self.headers)
        self.assertEqual(market.status_code, 200)
        self.assertEqual(market.json()["count"], 20)
        gate = self.client.post(
            "/v1/calls/voice/gate",
            headers=self.headers,
            json={"durationSec": 8, "snrDb": 18, "speakerCount": 1, "role": "agent", "quality": 80},
        )
        self.assertTrue(gate.json()["ok"])
        fail = self.client.post(
            "/v1/calls/voice/consent",
            headers=self.headers,
            json={"agentId": "C1", "agreed": True, "challengeSpoken": "ok"},
        )
        self.assertEqual(fail.status_code, 400)
        ok = self.client.post(
            "/v1/calls/voice/consent",
            headers=self.headers,
            json={"agentId": "C1", "agreed": True, "challengeSpoken": CONSENT_CHALLENGE},
        )
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.json()["challengeOk"])
        cid = self._import()
        started = self.client.post(
            "/v1/calls/sessions",
            headers=self.headers,
            json={"customerId": cid, "purpose": "close_order", "agentId": "C1"},
        )
        self.assertEqual(started.status_code, 200, started.text)
        body = started.json()
        self.assertEqual(body["purpose"], "close_order")
        pack = (body.get("voice") or {}).get("pack") or {}
        self.assertEqual(pack.get("purpose"), "close_order")
        self.assertGreaterEqual(pack.get("lineCount") or 0, 1)
        self.assertEqual(body["voice"].get("agentId"), "C1")
        self.assertTrue(body["voice"].get("locked"))
        rebuilt = self.client.post(
            f"/v1/calls/sessions/{body['id']}/voice-pack",
            headers=self.headers,
            json={},
        )
        self.assertEqual(rebuilt.status_code, 200)
        listed = self.client.get("/v1/calls/voice/renders", headers=self.headers)
        self.assertEqual(listed.status_code, 200)
        saved = self.client.put(
            "/v1/desk/settings",
            headers=self.headers,
            json={"agentId": "C1"},
        )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json().get("agentId"), "C1")
        features = self.client.get("/v1/calls/voice/features", headers=self.headers)
        self.assertEqual(features.json()["market"]["count"], 20)


if __name__ == "__main__":
    unittest.main()
