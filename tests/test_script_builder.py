"""Kịch bản bảng: tách ghi âm, CRUD, mở đầu cuộc gọi."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from control_plane.call_close import start_session

SHOP = {"name": "Hai Hoa", "address": "12 Nguyễn Trãi, Quận 1"}
CLOSE_CUSTOMER = {
    "id": "khach-close",
    "name": "Lan",
    "phone": "0901234567",
    "address": "45 Lê Lợi",
    "orderContent": "Nước mắm 500ml",
    "codAmount": "99000",
}
from control_plane.call_store import (
    create_script,
    get_active_script,
    init_db,
    list_script_rows,
    replace_script_rows,
    set_active_script,
)
from control_plane.script_builder import MARKET_SCRIPT_TEMPLATES, render_script_line, rows_from_transcript


SAMPLE_TRANSCRIPT = """NV: Dạ em gọi từ cửa hàng về nước mắm giá 120 nghìn.
Khách: Ừ em nói đi.
NV: Anh chị muốn đặt hàng không ạ?
Khách: Đắt quá."""


class ScriptBuilderTests(unittest.TestCase):
    def test_rows_from_transcript_splits_roles(self) -> None:
        rows = rows_from_transcript(SAMPLE_TRANSCRIPT, source="test")
        self.assertGreaterEqual(len(rows), 2)
        self.assertTrue(any("nước mắm" in (r.get("agentText") or "") for r in rows))
        self.assertTrue(
            any(
                any("Đắt quá" in reply for reply in (r.get("customerReplies") or []))
                for r in rows
            )
        )

    def test_render_placeholders(self) -> None:
        line = render_script_line(
            "Em gọi {shop} về {product}, giá {price}, {name}.",
            shop="Hải Hòa",
            customer={"name": "Lan", "orderContent": "NM 500ml", "codAmount": "99000"},
        )
        self.assertIn("Hải Hòa", line)
        self.assertIn("NM 500ml", line)
        self.assertIn("99000", line)
        self.assertIn("Lan", line)

    def test_active_script_opening_overrides_start(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "calls.sqlite3"
            init_db(db)
            tpl = MARKET_SCRIPT_TEMPLATES[0]
            created = create_script(db, name=tpl["name"], source=tpl["source"], rows=tpl["rows"])
            set_active_script(db, created["id"])
            active = get_active_script(db)
            self.assertIsNotNone(active)
            rows = list_script_rows(db, created["id"])
            state, opening = start_session(
                shop=SHOP,
                customer=CLOSE_CUSTOMER,
                purpose="close_order",
                script_rows=rows,
            )
            self.assertIn("Hai Hoa", opening)
            self.assertEqual(state["step"], "close_identity")

    def test_market_templates_non_empty(self) -> None:
        self.assertGreaterEqual(len(MARKET_SCRIPT_TEMPLATES), 1)
        for tpl in MARKET_SCRIPT_TEMPLATES:
            self.assertTrue(tpl.get("rows"))


class ScriptStoreTests(unittest.TestCase):
    def test_replace_rows_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "calls.sqlite3"
            script = create_script(db, name="Test", rows=[])
            replace_script_rows(
                db,
                script["id"],
                [
                    {
                        "phase": "opening",
                        "stepKey": "a1",
                        "agentText": "Xin chào",
                        "customerReplies": ["ừ"],
                    }
                ],
            )
            rows = list_script_rows(db, script["id"])
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["agentText"], "Xin chào")
            self.assertEqual(rows[0]["customerReplies"], ["ừ"])


if __name__ == "__main__":
    unittest.main()