"""Cầu nối Zoiper: liên kết gọi và sự kiện cuộc gọi."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="fb-zoiper-")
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
from control_plane.call_store import init_db as init_call_db  # noqa: E402
from control_plane.call_store import save_desk_settings  # noqa: E402
from control_plane.settings import settings  # noqa: E402
from control_plane.zoiper import build_dial_uris, dial_number  # noqa: E402
from control_plane import db  # noqa: E402


def tearDownModule() -> None:
    shutil.rmtree(_TMP, ignore_errors=True)


class ZoiperTests(unittest.TestCase):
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
        save_desk_settings(settings.call_db_path, {"hourStart": 0, "hourEnd": 24, "dialScheme": "zoiper"})
        self._client_cm = TestClient(app)
        self.client = self._client_cm.__enter__()
        self.headers = {"Authorization": "Bearer test-token"}

    def tearDown(self) -> None:
        self._client_cm.__exit__(None, None, None)

    def test_dial_uri_and_prefix(self) -> None:
        self.assertEqual(dial_number("0912345678"), "0912345678")
        self.assertEqual(dial_number("0912345678", "+84"), "+84912345678")
        built = build_dial_uris("0912345678", scheme="zoiper")
        self.assertEqual(built["primary"], "zoiper:0912345678")
        sip = build_dial_uris("0912345678", scheme="sip", sip_domain="sip.example.vn")
        self.assertEqual(sip["primary"], "sip:0912345678@sip.example.vn")

    def test_dial_endpoint_and_event(self) -> None:
        self.client.put("/v1/calls/shop", headers=self.headers, json={"name": "Hai Hoa", "address": ""})
        imported = self.client.post(
            "/v1/desk/import",
            headers=self.headers,
            json={"text": "0912345678\tAn\tMam\t85000\n"},
        )
        self.assertEqual(imported.status_code, 200)
        leads = self.client.get("/v1/desk/leads", headers=self.headers)
        cid = leads.json()["items"][0]["id"]
        dial = self.client.get(f"/v1/desk/zoiper/dial/{cid}", headers=self.headers)
        self.assertEqual(dial.status_code, 200)
        self.assertEqual(dial.json()["primary"], "zoiper:0912345678")
        denied = self.client.get("/v1/desk/zoiper/event?phone=0912345678&state=busy")
        self.assertEqual(denied.status_code, 401)
        event = self.client.get(
            "/v1/desk/zoiper/event?phone=0912345678&state=busy&direction=outgoing&token=test-token"
        )
        self.assertEqual(event.status_code, 200)
        self.assertEqual(event.json()["lead"]["status"], "busy")
        page = self.client.get("/")
        self.assertIn("Gọi Zoiper", page.text)
        self.assertIn("startCallBtn", page.text)
        self.assertIn("Cài đặt chế độ gọi", page.text)
        self.assertIn("AI gọi điện", page.text)

    def test_zoiper_events_since_id(self) -> None:
        self.client.post(
            "/v1/desk/import",
            headers=self.headers,
            json={"text": "0911111111\tA\tSP\t1\n"},
        )
        self.client.get(
            "/v1/desk/zoiper/event?phone=0911111111&state=missed&token=test-token"
        )
        stream = self.client.get(
            "/v1/desk/zoiper/events?phone=0911111111&since_id=0",
            headers=self.headers,
        )
        self.assertEqual(stream.status_code, 200)
        items = stream.json()["items"]
        self.assertGreaterEqual(len(items), 1)
        self.assertEqual(items[0]["state"], "missed")
        empty = self.client.get(
            "/v1/desk/zoiper/events?phone=0911111111&since_id=" + str(items[-1]["id"]),
            headers=self.headers,
        )
        self.assertEqual(empty.json()["count"], 0)

    def test_declined_outcome(self) -> None:
        imported = self.client.post(
            "/v1/desk/import",
            headers=self.headers,
            json={"text": "0922222222\tB\tSP\t2\n"},
        )
        cid = self.client.get("/v1/desk/leads", headers=self.headers).json()["items"][0]["id"]
        event = self.client.post(
            f"/v1/desk/leads/{cid}/event",
            headers=self.headers,
            json={"event": "declined"},
        )
        self.assertEqual(event.status_code, 200)
        self.assertEqual(event.json()["status"], "declined")

    def test_campaign_start_imports_and_sets_mode(self) -> None:
        started = self.client.post(
            "/v1/desk/campaign/start",
            headers=self.headers,
            json={
                "text": "0933333333\tChi\tMam\t90000\n",
                "callMode": "ai_voice",
            },
        )
        self.assertEqual(started.status_code, 200, started.text)
        body = started.json()
        self.assertEqual(body["callMode"], "ai_voice")
        self.assertEqual(body["lead"]["phone"], "0933333333")
        self.assertEqual(body["dial"]["primary"], "zoiper:0933333333")
        self.assertTrue(body["shop"]["name"])
        settings_row = self.client.get("/v1/desk/settings", headers=self.headers)
        self.assertEqual(settings_row.json()["callMode"], "ai_voice")
        self.assertIn("silenceSeconds", settings_row.json())

    def test_campaign_start_ai_text_skips_dial(self) -> None:
        self.client.post(
            "/v1/desk/import",
            headers=self.headers,
            json={"text": "0944444444\tDung\tMam\t70000\n"},
        )
        started = self.client.post(
            "/v1/desk/campaign/start",
            headers=self.headers,
            json={"callMode": "ai_text"},
        )
        self.assertEqual(started.status_code, 200, started.text)
        self.assertIsNone(started.json()["dial"])
        self.assertEqual(started.json()["callMode"], "ai_text")

    def test_hangup_without_answer_is_no_answer(self) -> None:
        self.client.post(
            "/v1/desk/import",
            headers=self.headers,
            json={"text": "0955555555\tEm\tMam\t60000\n"},
        )
        cid = self.client.get("/v1/desk/leads", headers=self.headers).json()["items"][0]["id"]
        self.client.post(
            "/v1/calls/sessions",
            headers=self.headers,
            json={"customerId": cid, "purpose": "close_order"},
        )
        event = self.client.get(
            "/v1/desk/zoiper/event?phone=0955555555&state=hangup&token=test-token"
        )
        self.assertEqual(event.status_code, 200)
        self.assertEqual(event.json()["lead"]["status"], "no_answer")


if __name__ == "__main__":
    unittest.main()
