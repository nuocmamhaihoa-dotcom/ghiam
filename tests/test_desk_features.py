"""Chiến dịch bàn gọi: gọi lại, hộp thư, mô phỏng, đơn nháp, báo cáo."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="fb-desk-")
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
from control_plane.call_close import classify_reply, detect_line_event, reply, start_session  # noqa: E402
from control_plane.call_store import init_db as init_call_db  # noqa: E402
from control_plane.call_store import save_desk_settings  # noqa: E402
from control_plane.desk_engine import simulate_script  # noqa: E402
from control_plane.settings import settings  # noqa: E402

SHOP = {"name": "Hai Hoa", "address": ""}
CUSTOMER = {
    "id": "khach-close",
    "name": "Minh",
    "phone": "0911222333",
    "orderContent": "Nuoc mam 500ml",
    "codAmount": "85.000",
}


def tearDownModule() -> None:
    shutil.rmtree(_TMP, ignore_errors=True)


class DeskFeatureTests(unittest.TestCase):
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
            {"hourStart": 0, "hourEnd": 24, "maxAttempts": 2, "retryMinutes": 30, "autoEnroll": True},
        )
        self._client_cm = TestClient(app)
        self.client = self._client_cm.__enter__()
        self.headers = {"Authorization": "Bearer test-token"}
        self.client.put("/v1/calls/shop", headers=self.headers, json={"name": "Hai Hoa", "address": ""})

    def tearDown(self) -> None:
        self._client_cm.__exit__(None, None, None)

    def _import_one(self) -> str:
        imported = self.client.post(
            "/v1/desk/import",
            headers=self.headers,
            json={"text": "0911222333\tMinh\tNuoc mam 500ml\t85000\n"},
        )
        self.assertEqual(imported.status_code, 200)
        self.assertGreaterEqual(imported.json()["enrolled"], 1)
        leads = self.client.get("/v1/desk/leads", headers=self.headers)
        match = next(item for item in leads.json()["items"] if item["phone"] == "0911222333")
        return match["id"]

    def test_detect_voicemail_and_no_answer(self) -> None:
        self.assertEqual(detect_line_event("hộp thư thoại, hãy để lại lời nhắn"), "voicemail")
        self.assertEqual(classify_reply("không nghe máy"), "no_answer")
        state, _opening = start_session(shop=SHOP, customer=CUSTOMER, purpose="close_order")
        state, line = reply(state, "máy bận")
        self.assertEqual(state["outcome"], "busy")
        self.assertIn("Máy bận", line)

    def test_price_objection_does_not_change_price(self) -> None:
        state, _opening = start_session(shop=SHOP, customer=CUSTOMER, purpose="close_order")
        state, _offer = reply(state, "đúng")
        state, hold = reply(state, "đắt quá")
        self.assertEqual(state["step"], "close_offer")
        self.assertIn("85.000", hold)
        self.assertIn("không tự giảm giá", hold)

    def test_retry_limit_and_report(self) -> None:
        cid = self._import_one()
        first = self.client.post(
            f"/v1/desk/leads/{cid}/event",
            headers=self.headers,
            json={"event": "no_answer"},
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["status"], "no_answer")
        blocked = self.client.post(
            "/v1/calls/sessions",
            headers=self.headers,
            json={"customerId": cid, "purpose": "close_order"},
        )
        self.assertEqual(blocked.status_code, 409)
        self.assertIn("gọi lại", blocked.json()["detail"])
        second = self.client.post(
            f"/v1/desk/leads/{cid}/event",
            headers=self.headers,
            json={"event": "voicemail"},
        )
        self.assertEqual(second.json()["status"], "exhausted")
        report = self.client.get("/v1/desk/report", headers=self.headers)
        self.assertGreaterEqual(report.json()["report"]["called"], 1)

    def test_interested_creates_draft_order_and_followup(self) -> None:
        cid = self._import_one()
        started = self.client.post(
            "/v1/calls/sessions",
            headers=self.headers,
            json={"customerId": cid, "purpose": "close_order"},
        )
        self.assertEqual(started.status_code, 200)
        session_id = started.json()["id"]
        self.client.post(
            f"/v1/calls/sessions/{session_id}/reply",
            headers=self.headers,
            json={"text": "đúng"},
        )
        done = self.client.post(
            f"/v1/calls/sessions/{session_id}/reply",
            headers=self.headers,
            json={"text": "được, đặt giúp em"},
        )
        self.assertEqual(done.json()["outcome"], "interested")
        orders = self.client.get("/v1/desk/orders", headers=self.headers)
        self.assertGreaterEqual(orders.json()["count"], 1)
        self.assertEqual(orders.json()["items"][0]["status"], "draft")
        self.assertIn(orders.json()["items"][0]["price"], {"85000", "85.000"})
        followups = self.client.get("/v1/desk/followups", headers=self.headers)
        self.assertGreaterEqual(followups.json()["count"], 1)
        handoffs = self.client.get("/v1/desk/handoffs", headers=self.headers)
        self.assertGreaterEqual(handoffs.json()["count"], 1)
        confirmed = self.client.post(
            f"/v1/desk/orders/{orders.json()['items'][0]['id']}/confirm",
            headers=self.headers,
        )
        self.assertEqual(confirmed.json()["status"], "confirmed")

    def test_simulate_and_dnc(self) -> None:
        self._import_one()
        simulated = self.client.post("/v1/desk/simulate", headers=self.headers, json={})
        self.assertEqual(simulated.status_code, 200)
        self.assertEqual(simulated.json()["total"], 7)
        self.assertGreaterEqual(simulated.json()["passed"], 6)
        added = self.client.post(
            "/v1/desk/dnc",
            headers=self.headers,
            json={"phone": "0911222333", "reason": "Khách yêu cầu"},
        )
        self.assertEqual(added.status_code, 200)
        leads = self.client.get("/v1/desk/leads", headers=self.headers)
        phones = [item["phone"] for item in leads.json()["items"]]
        self.assertNotIn("0911222333", phones)

    def test_simulate_engine_direct(self) -> None:
        result = simulate_script(shop=SHOP, customer=CUSTOMER)
        self.assertEqual(result["total"], 7)
        outcomes = {row["id"]: row["outcome"] for row in result["items"]}
        self.assertEqual(outcomes["agree"], "interested")
        self.assertEqual(outcomes["stop"], "stopped")
        self.assertEqual(outcomes["voicemail"], "voicemail")


if __name__ == "__main__":
    unittest.main()
