"""Xác nhận đơn bằng hội thoại chữ, cổng gọi, và kho ghi âm."""

from __future__ import annotations

import io
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="fb-goi-")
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
from control_plane.call_close import (  # noqa: E402
    check_call_allowed,
    classify_reply,
    objection_candidates,
    reply,
    start_session,
)
from control_plane.call_store import init_db as init_call_db  # noqa: E402
from control_plane.call_store import save_desk_settings  # noqa: E402
from control_plane.settings import settings  # noqa: E402

SAIGON = timezone(timedelta(hours=7))
SHOP = {"name": "Hai Hoa", "address": "12 Nguyễn Trãi, Quận 1"}
CUSTOMER = {
    "id": "khach-1",
    "name": "Lan",
    "phone": "0901234567",
    "address": "45 Lê Lợi",
    "adminAddress": "Phường Bến Nghé, Quận 1",
    "orderContent": "2 chai nước mắm",
    "codAmount": "180000",
}


def tearDownModule() -> None:
    shutil.rmtree(_TMP, ignore_errors=True)


CLOSE_CUSTOMER = {
    "id": "khach-close",
    "name": "Minh",
    "phone": "0911222333",
    "orderContent": "Nuoc mam 500ml",
    "codAmount": "85.000",
}


class DialogueTests(unittest.TestCase):
    def test_confirm_order_after_customer_agrees(self) -> None:
        state, opening = start_session(shop=SHOP, customer=CUSTOMER, purpose="confirm_order")
        self.assertIn("Hai Hoa", opening)
        self.assertIn("không giới thiệu thêm sản phẩm", opening)
        state, readback = reply(state, "đúng rồi")
        self.assertIn("2 chai nước mắm", readback)
        self.assertIn("180000", readback)
        self.assertIn("45 Lê Lợi", readback)
        state, closing = reply(state, "đúng, giao đi")
        self.assertEqual(state["outcome"], "confirmed")
        self.assertIn("xác nhận", closing)

    def test_wrong_order_goes_to_person(self) -> None:
        state, _opening = start_session(shop=SHOP, customer=CUSTOMER, purpose="confirm_order")
        state, _readback = reply(state, "đúng")
        state, ask = reply(state, "sai địa chỉ")
        self.assertIn("hủy đơn", ask)
        state, closing = reply(state, "nhờ sửa giúp")
        self.assertEqual(state["outcome"], "handoff")
        self.assertIn("không tự sửa đơn", closing)

    def test_stop_request(self) -> None:
        state, _opening = start_session(shop=SHOP, customer=CUSTOMER, purpose="confirm_order")
        state, closing = reply(state, "đừng gọi nữa")
        self.assertEqual(state["outcome"], "stopped")
        self.assertIn("không gọi lại", closing)

    def test_close_order_interested(self) -> None:
        state, opening = start_session(shop=SHOP, customer=CLOSE_CUSTOMER, purpose="close_order")
        self.assertIn("Minh", opening)
        state, offer = reply(state, "đúng ạ")
        self.assertIn("Nuoc mam", offer)
        state, closing = reply(state, "được, đặt cho em")
        self.assertEqual(state["outcome"], "interested")
        self.assertIn("chốt đơn", closing)

    def test_missing_cod_does_not_confirm(self) -> None:
        customer = dict(CUSTOMER)
        customer["codAmount"] = ""
        state, opening = start_session(shop=SHOP, customer=customer, purpose="confirm_order")
        self.assertEqual(state["outcome"], "handoff")
        self.assertIn("tiền thu hộ", opening)

    def test_classify_short_answers(self) -> None:
        self.assertEqual(classify_reply("ok"), "yes")
        self.assertEqual(classify_reply("không lấy"), "cancel")
        self.assertEqual(classify_reply("gọi lại chiều"), "callback")

    def test_objection_lines_hide_phone(self) -> None:
        transcript = "NV: đơn này đúng không\nKhách: đắt quá, gọi lại số 0901234567"
        found = objection_candidates(transcript)
        self.assertEqual(len(found), 1)
        self.assertIn("đắt quá", found[0])
        self.assertNotIn("0901234567", found[0])


class GateTests(unittest.TestCase):
    def test_confirm_allowed_in_evening(self) -> None:
        evening = datetime(2026, 12, 21, 20, 0, tzinfo=SAIGON)
        reason = check_call_allowed(
            purpose="confirm_order",
            phone="0901234567",
            now=evening,
            on_dnc=False,
            has_sales_consent=False,
            sales_calls_last_day=0,
        )
        self.assertEqual(reason, "")

    def test_sales_needs_consent_and_daytime(self) -> None:
        morning = datetime(2026, 12, 21, 9, 0, tzinfo=SAIGON)
        evening = datetime(2026, 12, 21, 20, 0, tzinfo=SAIGON)
        blocked = check_call_allowed(
            purpose="sales",
            phone="0901234567",
            now=morning,
            on_dnc=False,
            has_sales_consent=False,
            sales_calls_last_day=0,
        )
        self.assertIn("đồng ý", blocked)
        night = check_call_allowed(
            purpose="sales",
            phone="0901234567",
            now=evening,
            on_dnc=False,
            has_sales_consent=True,
            sales_calls_last_day=0,
        )
        self.assertIn("08:00", night)
        again = check_call_allowed(
            purpose="sales",
            phone="0901234567",
            now=morning,
            on_dnc=False,
            has_sales_consent=True,
            sales_calls_last_day=1,
        )
        self.assertIn("24 giờ", again)

    def test_dnc_blocks_confirm(self) -> None:
        reason = check_call_allowed(
            purpose="confirm_order",
            phone="0901234567",
            now=datetime(2026, 12, 21, 10, 0, tzinfo=SAIGON),
            on_dnc=True,
            has_sales_consent=False,
            sales_calls_last_day=0,
        )
        self.assertIn("không gọi", reason)


class CallApiTests(unittest.TestCase):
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
        save_desk_settings(settings.call_db_path, {"hourStart": 0, "hourEnd": 24})
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "khach-1",
                    "name": "Lan",
                    "phone": "0901234567",
                    "address": "45 Lê Lợi",
                    "adminAddress": "Phường Bến Nghé, Quận 1",
                    "orderContent": "2 chai nước mắm",
                    "codAmount": "180000",
                    "facebookUid": "",
                    "tiktokId": "",
                    "createdAt": "2026-12-21T00:00:00+00:00",
                    "updatedAt": "2026-12-21T00:00:00+00:00",
                }
            ],
            [],
        )
        self._client_cm = TestClient(app)
        self.client = self._client_cm.__enter__()
        self.headers = {"Authorization": "Bearer test-token"}

    def tearDown(self) -> None:
        self._client_cm.__exit__(None, None, None)

    def test_page_and_confirm_flow(self) -> None:
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Bàn gọi chốt đơn", page.text)
        denied = self.client.get("/v1/calls/queue")
        self.assertEqual(denied.status_code, 401)
        shop = self.client.put(
            "/v1/calls/shop",
            headers=self.headers,
            json={"name": "Hai Hoa", "address": "12 Nguyễn Trãi, Quận 1"},
        )
        self.assertEqual(shop.status_code, 200)
        queue = self.client.get("/v1/calls/queue", headers=self.headers)
        self.assertEqual(queue.status_code, 200)
        self.assertEqual(queue.json()["count"], 1)
        started = self.client.post(
            "/v1/calls/sessions",
            headers=self.headers,
            json={"customerId": "khach-1", "purpose": "confirm_order"},
        )
        self.assertEqual(started.status_code, 200)
        session_id = started.json()["id"]
        first = self.client.post(
            f"/v1/calls/sessions/{session_id}/reply",
            headers=self.headers,
            json={"text": "đúng rồi"},
        )
        self.assertEqual(first.status_code, 200)
        second = self.client.post(
            f"/v1/calls/sessions/{session_id}/reply",
            headers=self.headers,
            json={"text": "đúng rồi"},
        )
        self.assertEqual(second.json()["outcome"], "confirmed")
        queue_after = self.client.get("/v1/calls/queue", headers=self.headers)
        self.assertEqual(queue_after.json()["count"], 0)

    def test_sales_call_blocked_without_consent(self) -> None:
        self.client.put(
            "/v1/calls/shop",
            headers=self.headers,
            json={"name": "Hai Hoa", "address": "12 Nguyễn Trãi, Quận 1"},
        )
        response = self.client.post(
            "/v1/calls/sessions",
            headers=self.headers,
            json={"customerId": "khach-1", "purpose": "sales"},
        )
        self.assertEqual(response.status_code, 409)
        self.assertIn("đồng ý", response.json()["detail"])

    def test_transcript_upload_builds_playbook(self) -> None:
        payload = "NV: mình xác nhận đơn\nKhách: để tôi suy nghĩ, đừng gọi số 0912345678\n".encode("utf-8")
        response = self.client.post(
            "/v1/calls/recordings",
            headers=self.headers,
            files={"file": ("cuoc-goi.txt", io.BytesIO(payload), "text/plain")},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["hasTranscript"])
        playbook = self.client.get("/v1/calls/playbook", headers=self.headers)
        self.assertGreaterEqual(playbook.json()["count"], 1)
        self.assertNotIn("0912345678", playbook.json()["items"][0]["text"])

    def test_stop_adds_phone_to_dnc(self) -> None:
        self.client.put(
            "/v1/calls/shop",
            headers=self.headers,
            json={"name": "Hai Hoa", "address": "12 Nguyễn Trãi"},
        )
        started = self.client.post(
            "/v1/calls/sessions",
            headers=self.headers,
            json={"customerId": "khach-1", "purpose": "confirm_order"},
        )
        session_id = started.json()["id"]
        stopped = self.client.post(
            f"/v1/calls/sessions/{session_id}/reply",
            headers=self.headers,
            json={"text": "đừng gọi nữa"},
        )
        self.assertEqual(stopped.json()["outcome"], "stopped")
        dnc = self.client.get("/v1/calls/dnc", headers=self.headers)
        self.assertEqual(dnc.json()["items"][0]["phone"], "0901234567")
        queue = self.client.get("/v1/calls/queue", headers=self.headers)
        self.assertEqual(queue.json()["count"], 0)

    def test_desk_import_and_close_session(self) -> None:
        self.client.put(
            "/v1/calls/shop",
            headers=self.headers,
            json={"name": "Hai Hoa", "address": ""},
        )
        imported = self.client.post(
            "/v1/desk/import",
            headers=self.headers,
            json={"text": "0999888777\tBa\tMam tom\t120000\n"},
        )
        self.assertEqual(imported.status_code, 200)
        self.assertEqual(imported.json()["parsed"], 1)
        leads = self.client.get("/v1/desk/leads", headers=self.headers)
        self.assertGreaterEqual(leads.json()["count"], 1)
        match = next((item for item in leads.json()["items"] if item["phone"] == "0999888777"), None)
        self.assertIsNotNone(match)
        assert match is not None
        started = self.client.post(
            "/v1/calls/sessions",
            headers=self.headers,
            json={"customerId": match["id"], "purpose": "close_order"},
        )
        self.assertEqual(started.status_code, 200)
        self.assertIn("Hai Hoa", started.json()["turns"][0]["text"])
