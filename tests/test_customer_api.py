"""HTTP API kho khách: hỏi cột rồi nạp Excel."""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="fb-khach-")
os.environ["CONTROL_DATA_DIR"] = _TMP
os.environ["CONTROL_DB"] = str(Path(_TMP) / "server.db")
os.environ["CONTROL_TOKEN"] = "test-token"
os.environ["CONTROL_PROXIES_FILE"] = str(Path(_TMP) / "proxies.txt")
os.environ["CONTROL_PACKAGES_DIR"] = str(Path(_TMP) / "packages")
os.environ["CONTROL_PROXY_CHECK_SEC"] = "86400"
os.environ["KHACH_AUTO_RESUME"] = "0"
os.environ["KHACH_CLEAN_VN_PHONES"] = "0"
os.environ["KHACH_CLEAN_SHORT_ADDRESSES"] = "0"
os.environ["KHACH_REFRESH_PHONE_FILES"] = "0"
os.environ["KHACH_TIKTOK_KEYS"] = "0"
Path(_TMP, "proxies.txt").write_text("", encoding="utf-8")

from fastapi.testclient import TestClient  # noqa: E402

from control_plane import customer_api as api  # noqa: E402
from control_plane import db  # noqa: E402
from control_plane.app import app  # noqa: E402
from control_plane.excel_import import iter_xlsx_rows, write_xlsx  # noqa: E402
from control_plane.settings import settings  # noqa: E402

LONG_HUE = "Số 12 đường Nguyễn Huệ, phường Phú Hội"


def tearDownModule() -> None:
    shutil.rmtree(_TMP, ignore_errors=True)


def khach_upload_exists(upload_id: str) -> bool:
    return (settings.data_dir / "khach-uploads" / upload_id / "data").exists()


class CustomerApiTests(unittest.TestCase):
    def setUp(self) -> None:
        settings.data_dir = Path(_TMP)
        settings.db_path = Path(_TMP) / "server.db"
        settings.token = "test-token"
        settings.page_token = "page-token"
        if settings.db_path.exists():
            settings.db_path.unlink()
        db.init_db(settings.db_path)
        self._client_cm = TestClient(app)
        self.client = self._client_cm.__enter__()
        self.headers = {"Authorization": "Bearer test-token"}

    def tearDown(self) -> None:
        self._client_cm.__exit__(None, None, None)

    def _xlsx(self, name: str, headers: list[str], rows: list[list[str]]) -> tuple[str, io.BytesIO]:
        payload = write_xlsx(headers, rows)
        return name, io.BytesIO(payload)

    def _file(self, name: str, headers: list[str], rows: list[list[str]]) -> tuple[str, tuple[str, bytes, str]]:
        return (
            "files",
            (name, write_xlsx(headers, rows), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        )

    def test_page_is_served(self) -> None:
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("Kho khách Excel", home.text)
        self.assertIn("Đủ SĐT và địa chỉ", home.text)
        self.assertIn("Chọn file Excel", home.text)
        self.assertEqual(home.headers.get("content-language"), "vi")
        self.assertIn('translate="no"', home.text)
        self.assertIn("notranslate", home.text)
        self.assertIn("color-scheme: only light", home.text)
        self.assertIn("word-spacing", home.text)
        self.assertIn(".sp {", home.text)
        self.assertIn("padSpaces", home.text)
        self.assertIn("applyChosenMapping", home.text)
        self.assertIn("Máy chủ sẽ tự lấy cột tên người", home.text)
        self.assertIn("file không lấy được dòng khách", home.text)
        self.assertIn("Mỗi file tự khớp cột", home.text)
        self.assertIn("Các lần nạp", home.text)
        self.assertIn("/v1/customers/sessions", home.text)
        self.assertNotIn("font-weight: 650", home.text)
        self.assertIn("không dùng video", home.text)
        self.assertIn("không giới hạn số file", home.text)
        self.assertIn("dung lượng", home.text)
        self.assertIn("Thêm file", home.text)
        self.assertIn("địa chỉ hành chính", home.text)
        self.assertIn("hàng mua", home.text)
        self.assertIn("giá COD", home.text)
        self.assertIn("giới tính, ngày sinh, link", home.text)
        self.assertIn("3 * 60 * 60 * 1000", home.text)
        self.assertIn("table.sheet", home.text)
        self.assertIn("display: table-cell", home.text)
        self.assertIn("overflow-wrap: anywhere", home.text)
        self.assertIn("parent.closest(\"#people tbody, #lookupPeople tbody, td.addr, .addr\")", home.text)
        self.assertIn("indexOf(\"\\n\")", home.text)
        self.assertIn("data-words", home.text)
        self.assertIn("watchSpaces", home.text)
        self.assertIn("Google Dịch đang bật", home.text)
        self.assertIn("Thời gian", home.text)
        self.assertIn("Tình trạng", home.text)
        self.assertIn("Máy đã tự chọn cột", home.text)
        self.assertIn("Mỗi mục chọn được mọi cột", home.text)
        self.assertIn("Ghép thêm cột thành dòng địa chỉ, từ số nhà đến tỉnh", home.text)
        self.assertIn("rowsFromChoice", home.text)
        self.assertIn("syncAddressExtras", home.text)
        self.assertIn("fileMaps", home.text)
        self.assertIn("Dòng đọc", home.text)
        self.assertIn("Dòng đọc cộng dồn", home.text)
        self.assertIn("Trùng SĐT hoặc nạp lại", home.text)
        self.assertIn("Giữ nguyên", home.text)
        self.assertIn("File còn thiếu", home.text)
        self.assertIn("Số điện thoại khác nhau", home.text)
        self.assertIn("Không có SĐT", home.text)
        self.assertIn("khach-build", home.text)
        self.assertIn("mỗi số điện thoại một hàng", home.text)
        self.assertIn("ô trống được bổ sung", home.text)
        self.assertIn("Không có số điện thoại thì bỏ qua, không lưu", home.text)
        self.assertIn("Số trên dòng là chuẩn lọc trùng", home.text)
        self.assertIn("Mọi dòng có số trong file mới đều được ghi", home.text)
        self.assertIn("Mỗi dòng có số điện thoại là một khách", home.text)
        self.assertIn("Cột SĐT chỉ giữ số bắt đầu bằng 0 hoặc 84", home.text)
        self.assertIn("số Việt Nam thường 10 số", home.text)
        self.assertIn("Số 84", home.text)
        self.assertIn("không lấy UID Facebook", home.text)
        self.assertIn("không bắt buộc chọn file", home.text)
        self.assertIn("Tra theo lô số", home.text)
        self.assertIn("chia mảnh 8 MB", home.text)
        self.assertIn("/v1/customers/uploads", home.text)
        self.assertIn("requestId", home.text)
        self.assertIn("resumeJob", home.text)
        self.assertIn("Tiếp tục", home.text)
        self.assertIn("Tiếp tục gửi", home.text)
        self.assertIn("loadPaused", home.text)
        self.assertIn("/v1/customers/imports/paused", home.text)
        self.assertIn("continueImport", home.text)
        self.assertIn("tự chạy tiếp từ file chưa xong", home.text)
        self.assertIn("resumedBy", home.text)
        self.assertIn("Tải Excel kết quả không phải gửi lại file", home.text)
        self.assertIn("Một ô có hai số", home.text)
        self.assertIn("lookupError", home.text)
        self.assertIn("không cần chọn file", home.text)
        self.assertIn("lookupJsonBody", home.text)
        self.assertIn('id="lookupByPhone"', home.text)
        self.assertIn('id="lookupByUid"', home.text)
        self.assertIn('data-by="facebookUid"', home.text)
        self.assertIn("Dữ liệu tra cứu", home.text)
        self.assertIn("map-card", home.text)
        self.assertNotIn("data-label", home.text)
        self.assertNotIn("#people thead", home.text)
        self.assertNotIn("content: attr(data-label)", home.text)
        self.assertIn("orderContentColumns", home.text)
        self.assertIn("giới tính", home.text)
        alias = self.client.get("/khach")
        self.assertEqual(alias.status_code, 200)
        self.assertIn("Cột nào là dữ liệu nào", alias.text)

    def test_preview_then_import_asks_for_columns(self) -> None:
        name, body = self._xlsx(
            "lan1.xlsx",
            ["Tên khách", "Số điện thoại khách", "Địa chỉ khách"],
            [["Lan", "0901222333", LONG_HUE]],
        )
        preview = self.client.post(
            "/v1/customers/preview",
            headers=self.headers,
            files=[("files", (name, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        data = preview.json()
        self.assertEqual(data["files"][0]["rowCount"], 1)
        self.assertEqual(data["suggested"]["name"], 0)
        self.assertIn("Mỗi file tự khớp", data["applyNote"])
        self.assertIn("Khớp cột", data["detectNote"])
        self.assertEqual(len(data["groups"]), 1)
        self.assertEqual(data["groups"][0]["suggested"]["name"], 0)
        self.assertEqual(data["groups"][0]["mappedSamples"][0]["name"], "Lan")

    def test_preview_mixed_headerless_and_delivery_keeps_two_layouts(self) -> None:
        preview = self.client.post(
            "/v1/customers/preview",
            headers=self.headers,
            files=[
                self._file(
                    "khong-tieu-de.xlsx",
                    ["Nguyễn Lan", "0901222333", "12 Lê Lợi, thành phố Huế, Thừa Thiên Huế"],
                    [],
                ),
                self._file(
                    "delivery_export.xlsx",
                    [
                        "STT",
                        "Mã vận đơn",
                        "Đơn vị vận chuyển",
                        "Tên người nhận",
                        "SĐT người nhận",
                        "Địa chỉ nhận",
                        "Tỉnh/Thành phố nhận",
                        "Phường/Xã nhận",
                        "Tên hàng hóa",
                        "Tiền thu hộ COD",
                    ],
                    [["1", "VD1", "GHN", "Trần Minh", "0901444555", "12 Lê Lợi, phường Bến Nghé, Quận 1", "Hồ Chí Minh", "Quận 1", "Nước mắm", "150000"]],
                ),
            ],
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        data = preview.json()
        self.assertEqual(len(data["groups"]), 2)
        by_name = {}
        for group in data["groups"]:
            for item in group["files"]:
                by_name[item["name"]] = group
        headerless = by_name["khong-tieu-de.xlsx"]
        delivery = by_name["delivery_export.xlsx"]
        self.assertEqual(delivery["headers"][3], "Tên người nhận")
        self.assertEqual(delivery["suggested"]["name"], 3)
        self.assertEqual(delivery["suggested"]["phone"], 4)
        self.assertEqual(delivery["suggested"]["address"], 5)
        self.assertEqual(delivery["mappedSamples"][0]["name"], "Trần Minh")
        self.assertEqual(delivery["mappedSamples"][0]["phone"], "0901444555")
        self.assertIn("Lê Lợi", delivery["mappedSamples"][0]["address"])
        self.assertNotEqual(headerless["suggested"]["name"], delivery["suggested"]["name"])
        merged_headers = [str(col.get("header") or "") for col in data["columns"]]
        self.assertEqual(merged_headers[data["suggested"]["name"]], "Tên người nhận")

    def test_import_wrong_shared_indexes_still_reads_each_file(self) -> None:
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 2, "header": "Cột C"},
                        "phone": {"index": 3, "header": "Cột D"},
                        "address": {"index": 4, "header": "Cột E"},
                    }
                )
            },
            files=[
                self._file(
                    "khong-tieu-de.xlsx",
                    ["ghi chú", "mã", "Nguyễn Lan", "0901222333", "12 Lê Lợi, thành phố Huế, Thừa Thiên Huế"],
                    [],
                ),
                self._file(
                    "delivery_export.xlsx",
                    ["STT", "Mã vận đơn", "Tên người nhận", "SĐT người nhận", "Địa chỉ nhận"],
                    [["1", "VD1", "Trần Minh", "0901444555", "12 Lê Lợi, phường Bến Nghé, Quận 1"]],
                ),
            ],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["emptyFiles"], [])
        self.assertEqual(imported.json()["stats"]["created"], 2)
        items = {item["phone"]: item for item in self.client.get("/v1/customers", headers=self.headers).json()["items"]}
        self.assertEqual(items["0901222333"]["name"], "Nguyễn Lan")
        self.assertEqual(items["0901444555"]["name"], "Trần Minh")
        self.assertIn("Lê Lợi", items["0901444555"]["address"])

    def test_preview_skips_unlabeled_and_gender_columns(self) -> None:
        name, body = self._xlsx(
            "an.xlsx",
            ["A", "B", "C", "D", "E", "Giới tính"],
            [
                ["Nguyễn Lan", "0901222333", "Huế", "1000123456789", "@lan.hue", "female"],
                ["Trần Minh", "84901444555", "Ha Noi", "1000987654321", "@minh.hn", "male"],
            ],
        )
        preview = self.client.post(
            "/v1/customers/preview",
            headers=self.headers,
            files=[("files", (name, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        data = preview.json()
        self.assertEqual(data["suggested"]["name"], 0)
        self.assertEqual(data["suggested"]["phone"], 1)
        self.assertEqual(data["suggested"]["address"], 2)
        self.assertIsNone(data["suggested"]["facebookUid"])
        self.assertIsNone(data["suggested"]["tiktokId"])
        self.assertIn("số điện thoại", data["detectNote"])

    def test_import_repairs_gender_name_and_facebook_dump_address(self) -> None:
        name, body = self._xlsx(
            "dump.xlsx",
            ["Tên khách", "Số điện thoại", "Địa chỉ", "UID Facebook"],
            [
                [
                    "female",
                    "0903449598",
                    "1000183715327222\n84903449598\nNguyễn Ngân\nfemale\nhttps://fb.com/1000183715327222",
                    "1000183715327222",
                ]
            ],
        )
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Tên khách"},
                        "phone": {"index": 1, "header": "Số điện thoại"},
                        "address": {"index": 2, "header": "Địa chỉ"},
                        "facebookUid": {"index": 3, "header": "UID Facebook"},
                    }
                )
            },
            files=[("files", (name, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        item = self.client.get("/v1/customers", headers=self.headers).json()["items"][0]
        self.assertEqual(item["name"], "Nguyễn Ngân")
        self.assertEqual(item["phone"], "0903449598")
        self.assertEqual(item["address"], "")
        self.assertEqual(item["facebookUid"], "1000183715327222")

    def test_preview_keeps_every_address_column(self) -> None:
        name, body = self._xlsx(
            "diachi.xlsx",
            ["Tên khách", "SĐT", "Số nhà", "Phường", "Tỉnh"],
            [["Nguyễn Lan", "0901222333", "12 Lê Lợi, phường Bến Nghé", "Quận 1", "TP.HCM"]],
        )
        preview = self.client.post(
            "/v1/customers/preview",
            headers=self.headers,
            files=[("files", (name, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        data = preview.json()
        self.assertEqual(data["suggested"]["name"], 0)
        self.assertEqual(data["suggested"]["phone"], 1)
        self.assertEqual(data["suggested"]["addressColumns"], [2, 3, 4])
        self.assertEqual(data["suggested"]["adminAddressColumns"], [3, 4])
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Tên khách"},
                        "phone": {"index": 1, "header": "SĐT"},
                        "address": {
                            "columns": [
                                {"index": 2, "header": "Số nhà"},
                                {"index": 3, "header": "Phường"},
                                {"index": 4, "header": "Tỉnh"},
                            ]
                        },
                    }
                )
            },
            files=[("files", (name, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        listed = self.client.get("/v1/customers", headers=self.headers)
        self.assertEqual(listed.json()["items"][0]["address"], "12 Lê Lợi, phường Bến Nghé, Quận 1, TP.HCM")

    def test_preview_preselects_hamlet_and_keeps_street_first(self) -> None:
        name, body = self._xlsx(
            "thon.xlsx",
            ["Tên khách", "SĐT", "Tỉnh", "Huyện", "Xã", "Thôn", "Số nhà"],
            [["Nguyễn Thị Nhàn", "0349757089", "Vĩnh Long", "huyện Long Hồ", "xã An Bình", "thôn Trung", "12 Lê Lợi"]],
        )
        preview = self.client.post(
            "/v1/customers/preview",
            headers=self.headers,
            files=[("files", (name, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        suggested = preview.json()["groups"][0]["suggested"]
        self.assertEqual(suggested["address"], 6)
        self.assertEqual(suggested["addressColumns"], [6, 5, 4, 3, 2])
        picks = preview.json()["groups"][0]["picks"]["address"]["suggested"]
        self.assertEqual(picks[0], 6)
        self.assertIn(5, picks)

    def test_import_admin_address_order_and_cod(self) -> None:
        name, body = self._xlsx(
            "don.xlsx",
            ["Tên khách", "SĐT", "Địa chỉ hành chính", "Nội dung hàng mua", "Giá tiền COD"],
            [["Lan", "0901222333", "Phường Phú Hội, Huế", "Giày nam size 41", "230k"]],
        )
        preview = self.client.post(
            "/v1/customers/preview",
            headers=self.headers,
            files=[("files", (name, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        suggested = preview.json()["suggested"]
        self.assertEqual(suggested["name"], 0)
        self.assertEqual(suggested["phone"], 1)
        self.assertEqual(suggested["adminAddress"], 2)
        self.assertEqual(suggested["orderContent"], 3)
        self.assertEqual(suggested["orderContentColumns"], [3])
        self.assertEqual(suggested["codAmount"], 4)
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Tên khách"},
                        "phone": {"index": 1, "header": "SĐT"},
                        "adminAddress": {"index": 2, "header": "Địa chỉ hành chính"},
                        "orderContent": {
                            "index": 3,
                            "header": "Nội dung hàng mua",
                            "columns": [{"index": 3, "header": "Nội dung hàng mua"}],
                        },
                        "codAmount": {"index": 4, "header": "Giá tiền COD"},
                    }
                )
            },
            files=[("files", (name, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        item = self.client.get("/v1/customers", headers=self.headers).json()["items"][0]
        self.assertEqual(item["adminAddress"], "Phường Phú Hội, Huế")
        self.assertEqual(item["orderContent"], "Giày nam size 41")
        self.assertEqual(item["codAmount"], "230000")

    def test_preview_keeps_every_order_content_column(self) -> None:
        name, body = self._xlsx(
            "hang.xlsx",
            ["Tên khách", "SĐT", "Hàng mua", "Sản phẩm"],
            [["Nguyễn Lan", "0901222333", "Nước mắm", "chai 500ml"]],
        )
        preview = self.client.post(
            "/v1/customers/preview",
            headers=self.headers,
            files=[("files", (name, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        data = preview.json()
        self.assertEqual(data["suggested"]["orderContentColumns"], [2, 3])
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Tên khách"},
                        "phone": {"index": 1, "header": "SĐT"},
                        "orderContent": {
                            "columns": [
                                {"index": 2, "header": "Hàng mua"},
                                {"index": 3, "header": "Sản phẩm"},
                            ]
                        },
                    }
                )
            },
            files=[("files", (name, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        item = self.client.get("/v1/customers", headers=self.headers).json()["items"][0]
        self.assertEqual(item["orderContent"], "Nước mắm\nchai 500ml")

    def test_import_fills_missing_fields_on_later_file(self) -> None:
        name, body = self._xlsx(
            "lan1.xlsx",
            ["Tên khách", "Số điện thoại khách", "Địa chỉ khách"],
            [["Lan", "0901222333", LONG_HUE]],
        )
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Tên khách"},
                        "phone": {"index": 1, "header": "Số điện thoại khách"},
                        "address": {"index": 2, "header": "Địa chỉ khách"},
                    }
                )
            },
            files=[("files", (name, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["stats"]["created"], 1)

        name, body = self._xlsx(
            "lan2.xlsx",
            ["Tên khách", "Số điện thoại khách", "UID Facebook", "ID TikTok"],
            [["Lan", "0901222333", "10001", "lan.hue"]],
        )
        filled = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Tên khách"},
                        "phone": {"index": 1, "header": "Số điện thoại khách"},
                        "facebookUid": {"index": 2, "header": "UID Facebook"},
                        "tiktokId": {"index": 3, "header": "ID TikTok"},
                    }
                )
            },
            files=[("files", (name, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(filled.status_code, 200, filled.text)
        self.assertEqual(filled.json()["stats"]["updated"], 1)
        listed = self.client.get("/v1/customers", headers=self.headers)
        self.assertEqual(listed.status_code, 200)
        items = listed.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["name"], "Lan")
        self.assertEqual(items[0]["address"], LONG_HUE)
        self.assertEqual(items[0]["facebookUid"], "10001")
        self.assertEqual(items[0]["tiktokId"], "lan.hue")

    def test_bulk_phone_lookup_and_export(self) -> None:
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "c1",
                    "name": "Lan",
                    "phone": "0901222333",
                    "address": "Huế",
                    "adminAddress": "Thừa Thiên Huế",
                    "facebookUid": "10001",
                    "tiktokId": "lan.hue",
                    "createdAt": "2026-01-01T00:00:00+00:00",
                    "updatedAt": "2026-01-01T00:00:00+00:00",
                }
            ],
            [],
        )
        looked = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            data={"text": "0901222333\n0901999888\nkhông phải số"},
        )
        self.assertEqual(looked.status_code, 200, looked.text)
        body = looked.json()
        self.assertEqual(body["stats"]["found"], 1)
        self.assertEqual(body["stats"]["missing"], 1)
        self.assertEqual(body["stats"]["invalid"], 1)
        self.assertEqual(len(body["items"]), 3)
        self.assertEqual(body["items"][0]["customer"]["name"], "Lan")
        self.assertEqual(body["items"][1]["query"], "0901999888")
        self.assertEqual(body["items"][1]["customer"]["address"], ".")
        self.assertFalse(body["items"][1]["found"])
        self.assertEqual(body["items"][2]["query"], "không phải số")
        self.assertEqual(body["items"][2]["customer"]["address"], ".")
        by_country = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            data={"text": "84901222333"},
        )
        self.assertEqual(by_country.status_code, 200, by_country.text)
        self.assertEqual(by_country.json()["stats"]["found"], 1)
        self.assertEqual(by_country.json()["items"][0]["customer"]["name"], "Lan")

        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "c1",
                    "name": "Lan",
                    "phone": "0901222333",
                    "address": "Huế",
                    "adminAddress": "Thừa Thiên Huế",
                    "facebookUid": "10001",
                    "tiktokId": "lan.hue",
                    "createdAt": "2026-01-01T00:00:00+00:00",
                    "updatedAt": "2026-01-01T00:00:00+00:00",
                },
                {
                    "id": "c2",
                    "name": "Minh",
                    "phone": "0375866792",
                    "address": "Đà Nẵng",
                    "adminAddress": "Đà Nẵng",
                    "facebookUid": "",
                    "tiktokId": "",
                    "createdAt": "2026-01-01T00:00:00+00:00",
                    "updatedAt": "2026-01-01T00:00:00+00:00",
                },
            ],
            [],
        )
        by_json = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            json={"text": "0375866792\n0901222333\n0985098234"},
        )
        self.assertEqual(by_json.status_code, 200, by_json.text)
        json_body = by_json.json()
        self.assertEqual(json_body["stats"]["found"], 2)
        self.assertEqual(json_body["stats"]["missing"], 1)
        self.assertNotIn("total", json_body["stats"])
        self.assertEqual(json_body["items"][0]["customer"]["name"], "Minh")
        broken = self.client.post(
            "/v1/customers/lookup",
            headers={**self.headers, "Content-Type": "application/json"},
            content=b"{not-json",
        )
        self.assertEqual(broken.status_code, 400, broken.text)
        self.assertIn("không đọc được", broken.json()["detail"])

        exported_json = self.client.post(
            "/v1/customers/lookup/export",
            headers=self.headers,
            json={"text": "0375866792"},
        )
        self.assertEqual(exported_json.status_code, 200)
        self.assertIn("spreadsheetml", exported_json.headers["content-type"])

        name, file_body = self._xlsx("so.xlsx", ["SĐT"], [["0901222333"], ["0901777666"]])
        from_file = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            data={"text": ""},
            files=[("files", (name, file_body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(from_file.status_code, 200, from_file.text)
        self.assertEqual(from_file.json()["stats"]["found"], 1)
        self.assertEqual(from_file.json()["stats"]["missing"], 1)

        exported = self.client.post(
            "/v1/customers/lookup/export",
            headers=self.headers,
            data={"text": "0901222333\n0901999888"},
        )
        self.assertEqual(exported.status_code, 200)
        self.assertIn("spreadsheetml", exported.headers["content-type"])

        previous_limit = api.LOOKUP_RETURN_LIMIT
        api.LOOKUP_RETURN_LIMIT = 1
        try:
            capped = self.client.post(
                "/v1/customers/lookup",
                headers=self.headers,
                json={"text": "0375866792\n0901222333\n0985098234"},
            )
        finally:
            api.LOOKUP_RETURN_LIMIT = previous_limit
        self.assertEqual(capped.status_code, 200, capped.text)
        capped_body = capped.json()
        self.assertEqual(capped_body["stats"]["queried"], 3)
        self.assertEqual(capped_body["stats"]["found"], 2)
        self.assertEqual(len(capped_body["items"]), 1)
        self.assertEqual(capped_body["stats"]["shown"], 1)
        self.assertEqual(capped_body["stats"]["hidden"], 2)

    def test_bulk_facebook_uid_lookup_and_export(self) -> None:
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "c1",
                    "name": "Lan",
                    "phone": "0901222333",
                    "address": "Huế",
                    "adminAddress": "Thừa Thiên Huế",
                    "facebookUid": "1000123456789",
                    "tiktokId": "lan.hue",
                    "createdAt": "2026-01-01T00:00:00+00:00",
                    "updatedAt": "2026-01-01T00:00:00+00:00",
                },
                {
                    "id": "c2",
                    "name": "Minh",
                    "phone": "0375866792",
                    "address": "Đà Nẵng",
                    "adminAddress": "Đà Nẵng",
                    "facebookUid": "10001999888777",
                    "tiktokId": "",
                    "createdAt": "2026-01-01T00:00:00+00:00",
                    "updatedAt": "2026-01-01T00:00:00+00:00",
                },
                {
                    "id": "c3",
                    "name": "Hoa",
                    "phone": "0901888999",
                    "address": "",
                    "adminAddress": "",
                    "facebookUid": "1000555666777",
                    "createdAt": "2026-01-01T00:00:00+00:00",
                    "updatedAt": "2026-01-01T00:00:00+00:00",
                },
                {
                    "id": "c4",
                    "name": "An",
                    "phone": "1000666777888",
                    "address": "Đà Nẵng",
                    "adminAddress": "",
                    "facebookUid": "1000666777888",
                    "createdAt": "2026-01-01T00:00:00+00:00",
                    "updatedAt": "2026-01-01T00:00:00+00:00",
                },
            ],
            [],
        )
        looked = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            data={"text": "1000123456789\n0901222333\n1000777666555", "by": "facebookUid"},
        )
        self.assertEqual(looked.status_code, 200, looked.text)
        body = looked.json()
        self.assertEqual(body["stats"]["by"], "facebookUid")
        self.assertEqual(body["stats"]["found"], 1)
        self.assertEqual(body["items"][0]["customer"]["name"], "Lan")
        self.assertEqual(body["items"][1]["query"], "0901222333")
        self.assertFalse(body["items"][1]["found"])
        self.assertEqual(body["items"][2]["query"], "1000777666555")
        self.assertFalse(body["items"][2]["found"])
        by_url = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            json={"text": "https://www.facebook.com/profile.php?id=10001999888777", "by": "facebookUid"},
        )
        self.assertEqual(by_url.status_code, 200, by_url.text)
        self.assertEqual(by_url.json()["stats"]["found"], 1)
        self.assertEqual(by_url.json()["items"][0]["customer"]["name"], "Minh")
        default_phone = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            json={"text": "0901222333"},
        )
        self.assertEqual(default_phone.status_code, 200, default_phone.text)
        self.assertEqual(default_phone.json()["stats"]["by"], "phone")
        self.assertEqual(default_phone.json()["items"][0]["customer"]["name"], "Lan")
        name, file_body = self._xlsx(
            "uid.xlsx",
            ["SĐT", "UID Facebook"],
            [["0901222333", "1000123456789"], ["0375866792", "1000777666555"]],
        )
        from_file = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            data={"text": "", "by": "facebookUid"},
            files=[("files", (name, file_body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(from_file.status_code, 200, from_file.text)
        file_json = from_file.json()
        self.assertEqual(file_json["stats"]["found"], 1)
        self.assertEqual(file_json["items"][0]["customer"]["name"], "Lan")
        exported = self.client.post(
            "/v1/customers/lookup/export",
            headers=self.headers,
            json={"text": "1000123456789\n1000777666555", "by": "facebookUid"},
        )
        self.assertEqual(exported.status_code, 200)
        rows = list(iter_xlsx_rows(exported.content))
        self.assertEqual(rows[0][0], "UID tra cứu")
        self.assertEqual(rows[1][:2], ["1000123456789", "Có"])
        self.assertEqual(rows[2][:2], ["1000777666555", "Không"])
        copied = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            json={
                "text": "1000123456789\n10001999888777\n1000555666777\n1000666777888\n1000777666555\n",
                "by": "facebookUid",
                "requestId": "req-uid-copy-0001",
            },
        )
        self.assertEqual(copied.status_code, 200, copied.text)
        copy_job = self._wait_job(copied.json()["job"])
        self.assertEqual(copy_job["status"], "done", copy_job)
        table = self.client.get(f"/v1/customers/lookup/jobs/{copy_job['id']}/copy", headers=self.headers)
        self.assertEqual(table.status_code, 200, table.text)
        lines = [line for line in table.text.splitlines() if line]
        self.assertEqual(lines[0], "Số điện thoại\tUID Facebook\tĐịa chỉ")
        self.assertEqual(
            lines[1:],
            [
                "0901222333\t1000123456789\tHuế | Thừa Thiên Huế",
                "0375866792\t10001999888777\tĐà Nẵng",
                "0901888999\t1000555666777\t.",
                ".\t1000666777888\tĐà Nẵng",
                ".\t1000777666555\t.",
            ],
        )
        self.assertEqual(len(lines) - 1, 5)

    def test_tiktok_lookup_returns_phone_and_address_from_the_warehouse(self) -> None:
        now = "2026-01-01T00:00:00+00:00"
        address = "12 Lê Lợi, phường Phú Hội, thành phố Huế"
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "hoa",
                    "name": "Hoa",
                    "phone": "0901222333",
                    "address": address,
                    "adminAddress": "Thừa Thiên Huế",
                    "tiktokId": "hoa.le",
                    "createdAt": now,
                    "updatedAt": now,
                },
                {
                    "id": "minh",
                    "name": "Minh",
                    "phone": "0901555666",
                    "address": "",
                    "adminAddress": "",
                    "tiktokId": "minh_99",
                    "createdAt": now,
                    "updatedAt": now,
                },
                {
                    "id": "an",
                    "name": "An",
                    "phone": "",
                    "address": "45 Trần Phú, quận Hải Châu, thành phố Đà Nẵng",
                    "tiktokId": "an.tran",
                    "createdAt": now,
                    "updatedAt": now,
                },
            ],
            [],
        )
        text = "@Hoa.Le\nhttps://www.tiktok.com/@minh_99/video/123\nan.tran\nkhong.co\n\n"
        looked = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            json={"text": text, "by": "tiktokId"},
        )
        self.assertEqual(looked.status_code, 200, looked.text)
        items = looked.json()["items"]
        self.assertEqual(len(items), 5)
        self.assertEqual(items[0]["customer"]["phone"], "0901222333")
        self.assertIn("Lê Lợi", items[0]["resultAddress"])
        self.assertEqual(items[1]["customer"]["phone"], "0901555666")
        self.assertEqual(items[1]["resultAddress"], ".")
        self.assertEqual(items[2]["query"], "an.tran")
        self.assertEqual(items[2]["customer"]["phone"], ".")
        self.assertIn("Trần Phú", items[2]["resultAddress"])
        self.assertEqual(items[3]["query"], "khong.co")
        self.assertEqual(items[3]["customer"]["phone"], ".")
        self.assertEqual(items[3]["resultAddress"], ".")
        self.assertEqual(items[4]["customer"]["phone"], ".")
        self.assertEqual(items[4]["resultAddress"], ".")
        copied = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            json={"text": text, "by": "tiktokId", "requestId": "req-tiktok-copy"},
        )
        self.assertEqual(copied.status_code, 200, copied.text)
        job = self._wait_job(copied.json()["job"])
        self.assertEqual(job["status"], "done", job)
        table = self.client.get(f"/v1/customers/lookup/jobs/{job['id']}/copy", headers=self.headers)
        self.assertEqual(table.status_code, 200, table.text)
        lines = [line for line in table.text.splitlines() if line]
        self.assertEqual(lines[0], "Số điện thoại\tID TikTok\tĐịa chỉ")
        self.assertEqual(len(lines) - 1, 5)
        self.assertTrue(lines[1].startswith("0901222333\tHoa.Le\t"))
        self.assertEqual(lines[2], "0901555666\tminh_99\t.")
        self.assertTrue(lines[3].startswith(".\tan.tran\t"))
        self.assertEqual(lines[4], ".\tkhong.co\t.")
        self.assertEqual(lines[5], ".\t.\t.")
        phone = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            json={"text": "0901222333"},
        )
        self.assertEqual(phone.status_code, 200, phone.text)
        self.assertEqual(phone.json()["stats"]["by"], "phone")
        self.assertEqual(phone.json()["items"][0]["customer"]["name"], "Hoa")

    def test_tiktok_short_links_numbers_and_lines_match(self) -> None:
        from control_plane.customers import extract_tiktok_id

        self.assertEqual(extract_tiktok_id("https://www.tiktok.com/t/ZAbc12/"), "ZAbc12")
        self.assertEqual(extract_tiktok_id("https://vm.tiktok.com/ZAbc12/"), "ZAbc12")
        self.assertEqual(extract_tiktok_id("https://vt.tiktok.com/ZAbc12/"), "ZAbc12")
        self.assertEqual(extract_tiktok_id("7123456789012345678"), "7123456789012345678")
        self.assertEqual(extract_tiktok_id("0901222333"), "")
        now = "2026-01-01T00:00:00+00:00"
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "gop",
                    "name": "Gộp",
                    "phone": "0901333444",
                    "address": "12 Lê Lợi, phường Phú Hội, thành phố Huế",
                    "tiktokId": "Hoa.Le\nMinh_99",
                    "createdAt": now,
                    "updatedAt": now,
                }
            ],
            [],
        )
        looked = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            json={"text": "https://www.tiktok.com/t/Minh_99/\n7123456789012345678", "by": "tiktokId"},
        )
        self.assertEqual(looked.status_code, 200, looked.text)
        items = looked.json()["items"]
        self.assertEqual(items[0]["customer"]["name"], "Gộp")
        self.assertEqual(items[0]["customer"]["phone"], "0901333444")
        self.assertEqual(items[1]["customer"]["phone"], ".")
        page = self.client.get("/khach")
        self.assertIn("Không có địa chỉ", page.text)
        self.assertIn("Xem tiếp kết quả", page.text)
        self.assertIn("Tên khách", page.text)

    def test_lookup_items_page_does_not_charge_again(self) -> None:
        now = "2026-01-01T00:00:00+00:00"
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "a",
                    "name": "An",
                    "phone": "0901000001",
                    "address": "12 Lê Lợi, phường Phú Hội, thành phố Huế",
                    "createdAt": now,
                    "updatedAt": now,
                },
                {
                    "id": "b",
                    "name": "Bình",
                    "phone": "0901000002",
                    "address": "45 Trần Phú, quận Hải Châu, thành phố Đà Nẵng",
                    "createdAt": now,
                    "updatedAt": now,
                },
            ],
            [],
        )
        previous = api.LOOKUP_RETURN_LIMIT
        api.LOOKUP_RETURN_LIMIT = 1
        try:
            started = self.client.post(
                "/v1/customers/lookup",
                headers=self.headers,
                json={"text": "0901000001\n0901000002", "requestId": "req-page-0001"},
            )
            self.assertEqual(started.status_code, 200, started.text)
            job = self._wait_job(started.json()["job"])
        finally:
            api.LOOKUP_RETURN_LIMIT = previous
        self.assertEqual(job["status"], "done", job)
        self.assertEqual(len(job["result"]["items"]), 1)
        page = self.client.get(
            f"/v1/customers/lookup/jobs/{job['id']}/items",
            headers=self.headers,
            params={"offset": 1, "limit": 1},
        )
        self.assertEqual(page.status_code, 200, page.text)
        self.assertEqual(page.json()["items"][0]["customer"]["name"], "Bình")
        self.assertEqual(page.json()["rows"], 2)

    def test_full_export_refuses_a_warehouse_over_the_guard(self) -> None:
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "c1",
                    "name": "Hoa",
                    "phone": "0901888777",
                    "address": "",
                    "createdAt": "2026-01-01T00:00:00+00:00",
                    "updatedAt": "2026-01-01T00:00:00+00:00",
                }
            ],
            [],
        )
        previous = api.MAX_FULL_EXPORT_ROWS
        api.MAX_FULL_EXPORT_ROWS = 0
        try:
            blocked = self.client.get("/v1/customers/export", headers=self.headers)
        finally:
            api.MAX_FULL_EXPORT_ROWS = previous
        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertIn("Tải Excel số điện thoại", blocked.text)

    def test_one_thousand_uid_lines_keep_a_row_and_dot_empty_cells(self) -> None:
        now = "2026-01-01T00:00:00+00:00"
        full = "100000000000000"
        phone_only = "100000000000001"
        uid_as_phone = "100000000000002"
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "full",
                    "name": "Lan",
                    "phone": "0901222333",
                    "address": "12 Lê Lợi, phường Phú Hội, thành phố Huế",
                    "adminAddress": "Thừa Thiên Huế",
                    "facebookUid": full,
                    "createdAt": now,
                    "updatedAt": now,
                },
                {
                    "id": "phone",
                    "name": "Minh",
                    "phone": "0901555666",
                    "address": "",
                    "adminAddress": "",
                    "facebookUid": phone_only,
                    "createdAt": now,
                    "updatedAt": now,
                },
                {
                    "id": "same",
                    "name": "Hoa",
                    "phone": uid_as_phone,
                    "address": "45 Trần Phú, quận Hải Châu, thành phố Đà Nẵng",
                    "facebookUid": uid_as_phone,
                    "createdAt": now,
                    "updatedAt": now,
                },
            ],
            [],
        )
        uids = [f"1000000000{index:05d}" for index in range(1000)]
        self.assertEqual(uids[0], full)
        self.assertEqual(len(uids[0]), 15)
        looked = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            json={"text": "\n".join(uids), "by": "facebookUid"},
        )
        self.assertEqual(looked.status_code, 200, looked.text)
        items = looked.json()["items"]
        self.assertEqual(len(items), 1000)
        self.assertEqual(items[0]["customer"]["phone"], "0901222333")
        self.assertIn("Lê Lợi", items[0]["resultAddress"])
        self.assertEqual(items[1]["customer"]["phone"], "0901555666")
        self.assertEqual(items[1]["resultAddress"], ".")
        self.assertFalse(items[1]["found"])
        self.assertEqual(items[2]["customer"]["phone"], ".")
        self.assertIn("Trần Phú", items[2]["resultAddress"])
        self.assertEqual(items[3]["query"], uids[3])
        self.assertEqual(items[3]["customer"]["phone"], ".")
        self.assertEqual(items[3]["resultAddress"], ".")
        self.assertEqual(items[-1]["query"], uids[-1])
        self.assertEqual(items[-1]["resultAddress"], ".")
        copied = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            json={"text": "\n".join(uids), "by": "facebookUid", "requestId": "req-uid-1000"},
        )
        self.assertEqual(copied.status_code, 200, copied.text)
        job = self._wait_job(copied.json()["job"])
        self.assertEqual(job["status"], "done", job)
        table = self.client.get(f"/v1/customers/lookup/jobs/{job['id']}/copy", headers=self.headers)
        self.assertEqual(table.status_code, 200, table.text)
        lines = [line for line in table.text.splitlines() if line]
        self.assertEqual(lines[0], "Số điện thoại\tUID Facebook\tĐịa chỉ")
        self.assertEqual(len(lines) - 1, 1000)
        self.assertTrue(lines[1].startswith("0901222333\t100000000000000\t"))
        self.assertEqual(lines[2], "0901555666\t100000000000001\t.")
        self.assertTrue(lines[3].startswith(".\t100000000000002\t"))
        self.assertEqual(lines[4], f".\t{uids[3]}\t.")
        self.assertEqual(lines[-1], f".\t{uids[-1]}\t.")

    def test_preview_and_import_many_files(self) -> None:
        files = [
            self._file(f"f{index}.xlsx", ["Tên khách", "SĐT"], [[f"K{index}", f"0901000{index:03d}"]])
            for index in range(12)
        ]
        preview = self.client.post("/v1/customers/preview", headers=self.headers, files=files)
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertEqual(len(body["files"]), 12)
        self.assertIn("Không giới hạn số file và dung lượng", body["applyNote"])
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Tên khách"},
                        "phone": {"index": 1, "header": "SĐT"},
                    }
                )
            },
            files=[
                self._file(f"f{index}.xlsx", ["Tên khách", "SĐT"], [[f"K{index}", f"0901000{index:03d}"]])
                for index in range(12)
            ],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["stats"]["created"], 12)
        listed = self.client.get("/v1/customers", headers=self.headers)
        self.assertEqual(listed.json()["total"], 12)

    def test_upload_size_is_unlimited(self) -> None:
        from control_plane.settings import settings as live

        self.assertEqual(live.max_upload_mb, 0)
        self.assertIsNone(live.upload_limit_bytes())
        rows = [[f"K{index}", f"0901{index:06d}", f"Địa chỉ {index}"] for index in range(250)]
        name, body = self._xlsx("lon.xlsx", ["Tên khách", "SĐT", "Địa chỉ"], rows)
        preview = self.client.post(
            "/v1/customers/preview",
            headers=self.headers,
            files=[("files", (name, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        data = preview.json()
        self.assertEqual(data["files"][0]["rowCount"], 250)
        self.assertTrue(data["files"][0]["truncated"])
        self.assertIn("dung lượng", data["applyNote"])

    def test_bad_file_does_not_block_import(self) -> None:
        files = [
            self._file("ok1.xlsx", ["Tên khách", "SĐT"], [["Lan", "0901222333"]]),
            ("files", ("hong.xlsx", b"not-excel", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
            self._file("ok2.xlsx", ["Tên khách", "SĐT"], [["Hoa", "0901999888"]]),
        ]
        preview = self.client.post("/v1/customers/preview", headers=self.headers, files=files)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(len(preview.json()["files"]), 2)
        self.assertTrue(preview.json()["fileErrors"])
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Tên khách"},
                        "phone": {"index": 1, "header": "SĐT"},
                    }
                )
            },
            files=[
                self._file("ok1.xlsx", ["Tên khách", "SĐT"], [["Lan", "0901222333"]]),
                ("files", ("hong.xlsx", b"not-excel", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
                self._file("ok2.xlsx", ["Tên khách", "SĐT"], [["Hoa", "0901999888"]]),
            ],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["stats"]["created"], 2)
        self.assertTrue(imported.json()["fileErrors"])
        listed = self.client.get("/v1/customers", headers=self.headers)
        self.assertEqual(listed.json()["total"], 2)

    def test_reimport_same_rows_keeps_warehouse(self) -> None:
        mapping = json.dumps(
            {
                "name": {"index": 0, "header": "Tên khách"},
                "phone": {"index": 1, "header": "SĐT"},
                "address": {"index": 2, "header": "Địa chỉ"},
            }
        )
        first = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={"mapping": mapping},
            files=[self._file("lan.xlsx", ["Tên khách", "SĐT", "Địa chỉ"], [["Lan", "0901222333", LONG_HUE]])],
        )
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["stats"]["created"], 1)
        again = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={"mapping": mapping},
            files=[self._file("lan.xlsx", ["Tên khách", "SĐT", "Địa chỉ"], [["Lan", "0901222333", LONG_HUE]])],
        )
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["stats"]["unchanged"], 1)
        self.assertEqual(again.json()["stats"]["created"], 0)
        listed = self.client.get("/v1/customers", headers=self.headers)
        self.assertEqual(listed.json()["total"], 1)
        self.assertEqual(listed.json()["items"][0]["address"], LONG_HUE)
        history = self.client.get("/v1/customers/sessions", headers=self.headers)
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json()["total"], 1)
        self.assertEqual(history.json()["uniquePhones"], 1)
        self.assertEqual(history.json()["completeContacts"], 1)
        self.assertTrue(history.json()["statsReady"])
        self.assertEqual(history.json()["rowSum"], 2)
        self.assertEqual(history.json()["repeatRows"], 1)

    def test_sessions_count_complete_contacts_once_per_phone(self) -> None:
        mapping = json.dumps(
            {
                "name": {"index": 0, "header": "Tên khách"},
                "phone": {"index": 1, "header": "SĐT"},
                "address": {"index": 2, "header": "Địa chỉ"},
            }
        )
        long_addr = "12 Nguyễn Huệ, Quận 1, Thành phố Hồ Chí Minh"
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={"mapping": mapping},
            files=[
                self._file(
                    "du.xlsx",
                    ["Tên khách", "SĐT", "Địa chỉ"],
                    [
                        ["Lan", "0901222333", long_addr],
                        ["Lan 2", "84901222333", long_addr],
                        ["Minh", "0901444555", "Huế"],
                    ],
                )
            ],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["stats"]["created"], 2)
        history = self.client.get("/v1/customers/sessions", headers=self.headers)
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json()["completeContacts"], 1)
        self.assertEqual(history.json()["uniquePhones"], 2)
        self.assertTrue(history.json()["statsReady"])
        listed = self.client.get("/v1/customers", headers=self.headers)
        self.assertEqual(listed.json()["completeContacts"], 1)
        self.assertEqual(listed.json()["uniquePhones"], 2)

    def test_lookup_skips_bad_file_and_uses_text(self) -> None:
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "c1",
                    "name": "Lan",
                    "phone": "0901222333",
                    "address": "Huế",
                    "adminAddress": "Thừa Thiên Huế",
                    "facebookUid": "",
                    "tiktokId": "",
                    "createdAt": "2026-01-01T00:00:00+00:00",
                    "updatedAt": "2026-01-01T00:00:00+00:00",
                }
            ],
            [],
        )
        looked = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            data={"text": "0901222333"},
            files=[
                ("files", ("hong.xlsx", b"not-excel", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))
            ],
        )
        self.assertEqual(looked.status_code, 200, looked.text)
        self.assertEqual(looked.json()["stats"]["found"], 1)
        self.assertTrue(looked.json()["fileErrors"])

    def _upload(self, name: str, payload: bytes, chunk: int = 4000, modified: int = 123) -> str:
        created = self.client.post(
            "/v1/customers/uploads",
            headers=self.headers,
            json={"name": name, "size": len(payload), "lastModified": modified},
        )
        self.assertEqual(created.status_code, 200, created.text)
        upload_id = created.json()["uploadId"]
        offset = created.json()["received"]
        while offset < len(payload):
            sent = self.client.put(
                f"/v1/customers/uploads/{upload_id}?offset={offset}",
                headers={**self.headers, "Content-Type": "application/octet-stream"},
                content=payload[offset : offset + chunk],
            )
            self.assertEqual(sent.status_code, 200, sent.text)
            offset = sent.json()["received"]
        return upload_id

    def _wait_job(self, job: dict) -> dict:
        for _ in range(600):
            if job["status"] in ("done", "error", "interrupted"):
                return job
            time.sleep(0.05)
            polled = self.client.get(f"/v1/customers/jobs/{job['id']}", headers=self.headers)
            self.assertEqual(polled.status_code, 200, polled.text)
            job = polled.json()["job"]
        self.fail(f"việc chưa xong: {job}")

    def test_chunked_upload_resumes_and_is_reused(self) -> None:
        payload = write_xlsx(["Tên khách", "SĐT"], [[f"K{index}", f"0907{index:06d}"] for index in range(400)])
        created = self.client.post(
            "/v1/customers/uploads",
            headers=self.headers,
            json={"name": "lon.xlsx", "size": len(payload), "lastModified": 99},
        )
        upload_id = created.json()["uploadId"]
        self.assertEqual(created.json()["received"], 0)
        first = self.client.put(
            f"/v1/customers/uploads/{upload_id}?offset=0",
            headers={**self.headers, "Content-Type": "application/octet-stream"},
            content=payload[:1000],
        )
        self.assertEqual(first.json()["received"], 1000)
        wrong = self.client.put(
            f"/v1/customers/uploads/{upload_id}?offset=0",
            headers={**self.headers, "Content-Type": "application/octet-stream"},
            content=payload[:1000],
        )
        self.assertEqual(wrong.status_code, 409, wrong.text)
        self.assertEqual(wrong.json()["received"], 1000)
        resumed = self.client.post(
            "/v1/customers/uploads",
            headers=self.headers,
            json={"name": "lon.xlsx", "size": len(payload), "lastModified": 99},
        )
        self.assertEqual(resumed.json()["uploadId"], upload_id)
        self.assertEqual(resumed.json()["received"], 1000)
        self.assertEqual(self._upload("lon.xlsx", payload, modified=99), upload_id)
        again = self.client.post(
            "/v1/customers/uploads",
            headers=self.headers,
            json={"name": "lon.xlsx", "size": len(payload), "lastModified": 99},
        )
        self.assertTrue(again.json()["complete"])
        other = self.client.post(
            "/v1/customers/uploads",
            headers=self.headers,
            json={"name": "lon.xlsx", "size": len(payload), "lastModified": 100},
        )
        self.assertNotEqual(other.json()["uploadId"], upload_id)
        too_long = self.client.put(
            f"/v1/customers/uploads/{upload_id}?offset={len(payload)}",
            headers={**self.headers, "Content-Type": "application/octet-stream"},
            content=b"xx",
        )
        self.assertEqual(too_long.status_code, 400, too_long.text)
        missing = self.client.get("/v1/customers/uploads/../../etc", headers=self.headers)
        self.assertIn(missing.status_code, (404, 405))
        self.assertEqual(self.client.get("/v1/customers/uploads/" + "0" * 32, headers=self.headers).status_code, 404)

    def test_import_job_from_uploaded_file_runs_once(self) -> None:
        rows = [[f"Khách {index}", f"0908{index:06d}", f"Huế {index}"] for index in range(1500)]
        rows += [["Khách 1", "0908000001", "Huế 1"]]
        payload = write_xlsx(["Tên khách", "SĐT", "Địa chỉ"], rows)
        upload_id = self._upload("nap.xlsx", payload, chunk=9000)
        preview = self.client.post("/v1/customers/preview", headers=self.headers, json={"uploads": [upload_id]})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()["files"][0]["rowCount"], 1501)
        body = {
            "uploads": [upload_id],
            "mapping": {
                "name": {"index": 0, "header": "Tên khách"},
                "phone": {"index": 1, "header": "SĐT"},
                "address": {"index": 2, "header": "Địa chỉ", "columns": [{"index": 2, "header": "Địa chỉ"}]},
            },
            "requestId": "req-nap-mot-lan-0001",
            "expectedRows": 1501,
        }
        started = self.client.post("/v1/customers/import", headers=self.headers, json=body)
        self.assertEqual(started.status_code, 200, started.text)
        job = self._wait_job(started.json()["job"])
        self.assertEqual(job["status"], "done", job)
        stats = job["result"]["stats"]
        self.assertEqual((stats["incoming"], stats["created"], stats["unchanged"]), (1501, 1500, 1))
        self.assertEqual(job["progress"]["incoming"], 1501)
        repeat = self.client.post("/v1/customers/import", headers=self.headers, json=body)
        self.assertEqual(repeat.json()["job"]["id"], job["id"])
        sessions = self.client.get("/v1/customers/sessions", headers=self.headers).json()
        self.assertEqual(len(sessions["sessions"]), 1)
        self.assertEqual(sessions["total"], 1500)
        kept = list((settings.data_dir / "imports").rglob("nap.xlsx"))
        self.assertTrue(kept)
        self.assertTrue(khach_upload_exists(upload_id))
        missing = self.client.get("/v1/customers/jobs/" + "f" * 32, headers=self.headers)
        self.assertEqual(missing.status_code, 404)
        broken = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            json={"uploads": ["0" * 32], "mapping": body["mapping"], "requestId": "req-nap-loi-0002"},
        )
        self.assertEqual(broken.status_code, 404, broken.text)
        self.assertEqual(job["progress"].get("completedFiles"), 1)

    def _plant_import_job(self, job_id: str, names: list[str], *, file_index: int, completed: int | None) -> None:
        progress: dict[str, object] = {
            "phase": "map",
            "file": names[min(file_index, len(names) - 1)] if names else "",
            "fileIndex": file_index,
            "fileCount": len(names),
        }
        if completed is not None:
            progress["completedFiles"] = completed
        payload = {
            "id": job_id,
            "kind": "import",
            "status": "running",
            "progress": progress,
            "info": {"files": names, "rows": len(names)},
            "result": None,
            "error": None,
            "requestId": "",
            "pid": 0,
            "createdAt": time.time(),
            "updatedAt": time.time(),
        }
        root = settings.data_dir / "khach-jobs"
        root.mkdir(parents=True, exist_ok=True)
        (root / f"{job_id}.json").write_text(json.dumps(payload), encoding="utf-8")

    def test_resume_continues_from_the_unfinished_file(self) -> None:
        denied = self.client.get("/v1/customers/imports/paused")
        self.assertEqual(denied.status_code, 401)
        lan = write_xlsx(["Tên khách", "SĐT", "Địa chỉ"], [["Lan", "0901222333", LONG_HUE]])
        minh = write_xlsx(["Tên khách", "SĐT", "Địa chỉ"], [["Minh", "0901888999", "Đà Nẵng"]])
        self._upload("resume-lan.xlsx", lan, modified=501)
        self._upload("resume-minh.xlsx", minh, modified=502)
        started = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            json={
                "uploads": [self._upload("resume-lan.xlsx", lan, modified=501)],
                "mapping": {
                    "name": {"index": 0, "header": "Tên khách"},
                    "phone": {"index": 1, "header": "SĐT"},
                    "address": {"index": 2, "header": "Địa chỉ", "columns": [{"index": 2, "header": "Địa chỉ"}]},
                },
                "requestId": "req-resume-lan-0001",
                "expectedRows": 1,
            },
        )
        self.assertEqual(self._wait_job(started.json()["job"])["status"], "done")
        self.assertEqual(db.customer_count(settings.db_path), 1)
        planted = "ab" * 16
        self._plant_import_job(planted, ["resume-lan.xlsx", "resume-minh.xlsx"], file_index=1, completed=None)
        paused = self.client.get("/v1/customers/imports/paused", headers=self.headers)
        self.assertEqual(paused.status_code, 200, paused.text)
        listed = [item for item in paused.json()["jobs"] if item["id"] == planted]
        self.assertEqual(len(listed), 1, paused.text)
        self.assertEqual(listed[0]["resumeFrom"], 1)
        self.assertEqual(listed[0]["fileCount"], 2)
        self.assertNotIn("files", listed[0])
        resumed = self.client.post(f"/v1/customers/imports/{planted}/resume", headers=self.headers)
        self.assertEqual(resumed.status_code, 200, resumed.text)
        child = self._wait_job(resumed.json()["job"])
        self.assertEqual(child["status"], "done", child)
        self.assertNotEqual(child["id"], planted)
        stats = child["result"]["stats"]
        self.assertEqual((stats["incoming"], stats["created"], stats["unchanged"]), (1, 1, 0))
        self.assertEqual(db.customer_count(settings.db_path), 2)
        self.assertEqual(
            self.client.get("/v1/customers", headers=self.headers, params={"q": "0901222333"}).json()["matched"],
            1,
        )
        self.assertEqual(
            self.client.get("/v1/customers", headers=self.headers, params={"q": "0901888999"}).json()["matched"],
            1,
        )
        again = self.client.post(f"/v1/customers/imports/{planted}/resume", headers=self.headers)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["job"]["id"], child["id"])
        self.assertEqual(db.customer_count(settings.db_path), 2)
        self.assertEqual(len(self.client.get("/v1/customers/sessions", headers=self.headers).json()["sessions"]), 2)
        after = self.client.get("/v1/customers/imports/paused", headers=self.headers).json()["jobs"]
        self.assertNotIn(planted, [item["id"] for item in after])
        missing_id = "cd" * 16
        self._plant_import_job(missing_id, ["khong-co-resume.xlsx"], file_index=0, completed=None)
        missed = self.client.post(f"/v1/customers/imports/{missing_id}/resume", headers=self.headers)
        self.assertEqual(missed.status_code, 404, missed.text)
        self.assertEqual(db.customer_count(settings.db_path), 2)
        finished = "ef" * 16
        self._plant_import_job(
            finished,
            ["resume-lan.xlsx", "resume-minh.xlsx"],
            file_index=0,
            completed=2,
        )
        closed = self._wait_job(
            self.client.post(f"/v1/customers/imports/{finished}/resume", headers=self.headers).json()["job"]
        )
        self.assertEqual(closed["status"], "done", closed)
        self.assertTrue(closed["result"].get("alreadyDone"))
        self.assertEqual(db.customer_count(settings.db_path), 2)
        self.assertEqual(len(self.client.get("/v1/customers/sessions", headers=self.headers).json()["sessions"]), 2)

    def test_list_and_sessions_read_the_saved_total(self) -> None:
        db.set_customer_total(settings.db_path, 42)
        listed = self.client.get("/v1/customers", headers=self.headers)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["total"], 42)
        history = self.client.get("/v1/customers/sessions", headers=self.headers)
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json()["total"], 42)
        self.assertEqual(history.json()["uniquePhones"], 42)
        self.assertEqual(history.json()["emptyPhone"], 0)
        self.assertEqual(history.json()["completeContacts"], 0)

    def test_resume_keeps_the_later_checkpoint_when_the_child_has_no_progress(self) -> None:
        first = write_xlsx(["Tên khách", "SĐT", "Địa chỉ"], [["An", "0912000111", "Huế"]])
        second = write_xlsx(["Tên khách", "SĐT", "Địa chỉ"], [["Bình", "0912000222", "Đà Nẵng"]])
        self._upload("checkpoint-mot.xlsx", first, modified=601)
        self._upload("checkpoint-hai.xlsx", second, modified=602)
        parent_id = "a1" * 16
        child_id = "b2" * 16
        mapping = {
            "name": {"index": 0, "header": "Tên khách"},
            "phone": {"index": 1, "header": "SĐT"},
            "address": {"index": 2, "header": "Địa chỉ", "columns": [{"index": 2, "header": "Địa chỉ"}]},
        }
        names = ["checkpoint-mot.xlsx", "checkpoint-hai.xlsx"]
        root = settings.data_dir / "khach-jobs"
        root.mkdir(parents=True, exist_ok=True)
        now = time.time()
        parent = {
            "id": parent_id,
            "kind": "import",
            "status": "running",
            "progress": {"phase": "map", "file": names[1], "fileIndex": 1, "fileCount": 2},
            "info": {"files": names, "rows": 2, "mapping": mapping, "resumedBy": child_id},
            "result": None,
            "error": None,
            "requestId": "",
            "pid": 0,
            "createdAt": now,
            "updatedAt": now,
        }
        child = {
            "id": child_id,
            "kind": "import",
            "status": "running",
            "progress": {"phase": "waiting", "fileCount": 2},
            "info": {"files": names, "rows": 2, "mapping": mapping, "resumeOf": parent_id},
            "result": None,
            "error": None,
            "requestId": "",
            "pid": 0,
            "createdAt": now,
            "updatedAt": now,
        }
        (root / f"{parent_id}.json").write_text(json.dumps(parent), encoding="utf-8")
        (root / f"{child_id}.json").write_text(json.dumps(child), encoding="utf-8")
        paused = self.client.get("/v1/customers/imports/paused", headers=self.headers)
        self.assertEqual(paused.status_code, 200, paused.text)
        listed = [item for item in paused.json()["jobs"] if item["id"] == child_id]
        self.assertEqual(len(listed), 1, paused.text)
        self.assertEqual(listed[0]["resumeFrom"], 1)
        self.assertEqual(listed[0]["fileCount"], 2)
        self.assertNotIn(parent_id, [item["id"] for item in paused.json()["jobs"]])
        resumed = self.client.post(f"/v1/customers/imports/{child_id}/resume", headers=self.headers)
        self.assertEqual(resumed.status_code, 200, resumed.text)
        done = self._wait_job(resumed.json()["job"])
        self.assertEqual(done["status"], "done", done)
        stats = done["result"]["stats"]
        self.assertEqual((stats["incoming"], stats["created"], stats["unchanged"]), (1, 1, 0))
        self.assertEqual(db.customer_count(settings.db_path), 1)
        self.assertEqual(
            self.client.get("/v1/customers", headers=self.headers, params={"q": "0912000111"}).json()["matched"],
            0,
        )
        self.assertEqual(
            self.client.get("/v1/customers", headers=self.headers, params={"q": "0912000222"}).json()["matched"],
            1,
        )

    def test_lookup_job_exports_without_resending(self) -> None:
        now = "2026-01-01T00:00:00+00:00"
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": f"c{index}",
                    "name": f"Lan {index}",
                    "phone": f"0909{index:06d}",
                    "address": "Huế",
                    "adminAddress": "Thừa Thiên Huế",
                    "createdAt": now,
                    "updatedAt": now,
                }
                for index in range(300)
            ],
            [],
        )
        payload = write_xlsx(
            ["SĐT người nhận", "Ghi chú"],
            [[f"84909{index:06d}", "gọi 0909000005 - 0901999888" if index == 0 else ""] for index in range(250)],
        )
        upload_id = self._upload("tra.xlsx", payload)
        previous_limit = api.LOOKUP_RETURN_LIMIT
        api.LOOKUP_RETURN_LIMIT = 100
        try:
            started = self.client.post(
                "/v1/customers/lookup",
                headers=self.headers,
                json={"text": "0909000299\n0900111222", "uploads": [upload_id], "requestId": "req-tra-0001"},
            )
            self.assertEqual(started.status_code, 200, started.text)
            job = self._wait_job(started.json()["job"])
        finally:
            api.LOOKUP_RETURN_LIMIT = previous_limit
        self.assertEqual(job["status"], "done", job)
        result = job["result"]
        self.assertEqual(result["stats"]["queried"], 254)
        self.assertEqual(result["stats"]["found"], 252)
        self.assertEqual(result["stats"]["missing"], 2)
        self.assertEqual(len(result["items"]), 100)
        self.assertEqual(result["stats"]["hidden"], 152)
        exported = self.client.get(f"/v1/customers/lookup/jobs/{job['id']}/export", headers=self.headers)
        self.assertEqual(exported.status_code, 200)
        rows = list(iter_xlsx_rows(exported.content))
        self.assertEqual(len(rows), 253)
        self.assertEqual(rows[0][1], "Có địa chỉ")
        self.assertEqual(rows[1][:2], ["0909000299", "Có"])
        self.assertEqual(sum(1 for row in rows[1:] if row[1] == "Không"), 1)
        self.assertEqual(sum(1 for row in rows[1:] if row[4] == "."), 1)

    def test_lookup_copy_keeps_found_address_and_phone(self) -> None:
        now = "2026-01-01T00:00:00+00:00"
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "lan",
                    "name": "Lan",
                    "phone": "0901222333",
                    "address": "12 Lê Lợi\nPhường Phú Hội",
                    "adminAddress": "Thừa Thiên Huế",
                    "createdAt": now,
                    "updatedAt": now,
                },
                {
                    "id": "minh",
                    "name": "Minh",
                    "phone": "0375866792",
                    "address": "",
                    "adminAddress": "Đà Nẵng",
                    "createdAt": now,
                    "updatedAt": now,
                },
            ],
            [],
        )
        started = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            json={"text": "0901222333\n0375866792\n0985000000", "requestId": "req-copy-0001"},
        )
        self.assertEqual(started.status_code, 200, started.text)
        job = self._wait_job(started.json()["job"])
        self.assertEqual(job["status"], "done", job)
        copied = self.client.get(f"/v1/customers/lookup/jobs/{job['id']}/copy", headers=self.headers)
        self.assertEqual(copied.status_code, 200, copied.text)
        self.assertIn("text/plain", copied.headers["content-type"])
        lines = [line for line in copied.text.splitlines() if line]
        self.assertEqual(lines[0], "Số điện thoại\tĐịa chỉ")
        self.assertEqual(
            lines[1:],
            [
                "0901222333\t12 Lê Lợi | Phường Phú Hội | Thừa Thiên Huế",
                "0375866792\tĐà Nẵng",
                "0985000000\t.",
            ],
        )

    def test_two_phones_on_one_line_share_one_address_cell(self) -> None:
        now = "2026-01-01T00:00:00+00:00"
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "a",
                    "name": "An",
                    "phone": "0901000001",
                    "address": "12 Lê Lợi",
                    "adminAddress": "Phường Phú Hội",
                    "createdAt": now,
                    "updatedAt": now,
                },
                {
                    "id": "b",
                    "name": "Bình",
                    "phone": "0901000002",
                    "address": "45 Nguyễn Huệ",
                    "adminAddress": "Phường Bến Nghé",
                    "createdAt": now,
                    "updatedAt": now,
                },
                {
                    "id": "c",
                    "name": "Chi",
                    "phone": "0901000003",
                    "address": "88 Trần Phú",
                    "adminAddress": "Quận 1",
                    "createdAt": now,
                    "updatedAt": now,
                },
                {
                    "id": "d",
                    "name": "Dung",
                    "phone": "0901000004",
                    "address": "88 Trần Phú",
                    "adminAddress": "Quận 1",
                    "createdAt": now,
                    "updatedAt": now,
                },
                {
                    "id": "e",
                    "name": "Em",
                    "phone": "0901000006",
                    "address": "9 Bà Triệu",
                    "adminAddress": "Phường Trần Hưng Đạo",
                    "createdAt": now,
                    "updatedAt": now,
                },
            ],
            [],
        )
        text = "\n".join(
            [
                "0901000001 - 0901000002",
                "0901000003 - 0901000004",
                "0901000005",
                "0901000006 - 0988000111",
            ]
        )
        looked = self.client.post("/v1/customers/lookup", headers=self.headers, json={"text": text})
        self.assertEqual(looked.status_code, 200, looked.text)
        items = looked.json()["items"]
        self.assertEqual(len(items), 4)
        self.assertEqual(looked.json()["stats"]["queried"], 7)
        self.assertEqual(looked.json()["stats"]["found"], 5)
        self.assertEqual(looked.json()["stats"]["missing"], 2)
        self.assertEqual(items[0]["query"], "0901000001\n0901000002")
        self.assertEqual(items[0]["customer"]["address"], "12 Lê Lợi\n45 Nguyễn Huệ")
        self.assertEqual(
            items[0]["resultAddress"],
            "12 Lê Lợi | Phường Phú Hội\n45 Nguyễn Huệ | Phường Bến Nghé",
        )
        self.assertTrue(items[0]["found"])
        self.assertEqual(items[1]["query"], "0901000003\n0901000004")
        self.assertEqual(items[1]["customer"]["address"], "88 Trần Phú\n88 Trần Phú")
        self.assertEqual(items[1]["resultAddress"], "88 Trần Phú | Quận 1\n88 Trần Phú | Quận 1")
        self.assertEqual(items[2]["query"], "0901000005")
        self.assertEqual(items[2]["customer"]["address"], ".")
        self.assertEqual(items[2]["resultAddress"], ".")
        self.assertFalse(items[2]["found"])
        self.assertEqual(items[3]["query"], "0901000006")
        self.assertEqual(items[3]["customer"]["address"], "9 Bà Triệu")
        self.assertEqual(items[3]["resultAddress"], "9 Bà Triệu | Phường Trần Hưng Đạo")
        exported = self.client.post(
            "/v1/customers/lookup/export",
            headers=self.headers,
            json={"text": "0901000001 - 0901000002"},
        )
        self.assertEqual(exported.status_code, 200, exported.text)
        rows = list(iter_xlsx_rows(exported.content))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], "0901000001\n0901000002")
        self.assertEqual(rows[1][1], "Có")
        self.assertEqual(rows[1][4], "12 Lê Lợi\n45 Nguyễn Huệ")

    def test_lookup_keeps_blank_lines_at_the_edges(self) -> None:
        looked = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            json={"text": "\n0901000005\n\n"},
        )
        self.assertEqual(looked.status_code, 200, looked.text)
        items = looked.json()["items"]
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["query"], "")
        self.assertEqual(items[0]["customer"]["address"], ".")
        self.assertFalse(items[0]["found"])
        self.assertEqual(items[1]["query"], "0901000005")
        self.assertEqual(items[1]["customer"]["address"], ".")
        self.assertEqual(items[2]["query"], "")
        self.assertEqual(items[2]["customer"]["address"], ".")
        self.assertEqual(looked.json()["stats"]["queried"], 1)
        self.assertEqual(looked.json()["stats"]["invalid"], 2)
        self.assertEqual(looked.json()["stats"]["missing"], 1)

    def test_lookup_file_keeps_a_phone_already_seen(self) -> None:
        now = "2026-01-01T00:00:00+00:00"
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "lan",
                    "name": "Lan",
                    "phone": "0901222333",
                    "address": "12 Lê Lợi",
                    "adminAddress": "Huế",
                    "createdAt": now,
                    "updatedAt": now,
                }
            ],
            [],
        )
        name, file_body = self._xlsx(
            "lap.xlsx",
            ["SĐT", "Ghi chú"],
            [["0901222333", ""], ["84901222333", "gọi lại"]],
        )
        looked = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            data={"text": "0901222333"},
            files=[("files", (name, file_body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(looked.status_code, 200, looked.text)
        items = looked.json()["items"]
        self.assertEqual(len(items), 3)
        self.assertEqual(looked.json()["stats"]["queried"], 3)
        self.assertEqual(looked.json()["stats"]["found"], 3)
        self.assertEqual(looked.json()["stats"]["missing"], 0)
        self.assertTrue(all(item["found"] and item["customer"]["address"] == "12 Lê Lợi" for item in items))
        self.assertEqual([item["query"] for item in items], ["0901222333", "0901222333", "0901222333"])

    def test_list_caps_visible_items_without_hiding_total(self) -> None:
        now = "2026-01-01T00:00:00+00:00"
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": f"c{index}",
                    "name": f"K{index}",
                    "phone": f"0901{index:06d}",
                    "address": "",
                    "facebookUid": "",
                    "tiktokId": "",
                    "createdAt": now,
                    "updatedAt": now,
                }
                for index in range(2005)
            ],
            [],
        )
        listed = self.client.get("/v1/customers", headers=self.headers)
        self.assertEqual(listed.status_code, 200, listed.text)
        body = listed.json()
        self.assertEqual(body["total"], 2005)
        self.assertEqual(len(body["items"]), 2000)
        self.assertEqual(body["count"], 2000)
        self.assertEqual(body["matched"], 2005)
        searched = self.client.get("/v1/customers?q=K", headers=self.headers)
        self.assertEqual(searched.status_code, 200, searched.text)
        found = searched.json()
        self.assertEqual(found["total"], 2005)
        self.assertEqual(found["matched"], 2005)
        self.assertEqual(found["count"], 2000)
        self.assertEqual(len(found["items"]), 2000)

    def test_export_xlsx_roundtrip(self) -> None:
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "c1",
                    "name": "Hoa",
                    "phone": "0901888777",
                    "address": "",
                    "facebookUid": "",
                    "tiktokId": "hoa.tt",
                    "createdAt": "2026-01-01T00:00:00+00:00",
                    "updatedAt": "2026-01-01T00:00:00+00:00",
                }
            ],
            [],
        )
        response = self.client.get("/v1/customers/export", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertIn("spreadsheetml", response.headers["content-type"])
        self.assertGreater(len(response.content), 100)

    def test_import_batches_keep_every_row(self) -> None:
        previous = api.IMPORT_BATCH
        api.IMPORT_BATCH = 3
        try:
            rows = [[f"K{index}", f"0902{index:06d}", f"Địa chỉ {index}"] for index in range(11)]
            imported = self.client.post(
                "/v1/customers/import",
                headers=self.headers,
                data={
                    "mapping": json.dumps(
                        {
                            "name": {"index": 0, "header": "Tên khách"},
                            "phone": {"index": 1, "header": "SĐT"},
                            "address": {"index": 2, "header": "Địa chỉ"},
                        }
                    )
                },
                files=[self._file("lo.xlsx", ["Tên khách", "SĐT", "Địa chỉ"], rows)],
            )
        finally:
            api.IMPORT_BATCH = previous
        self.assertEqual(imported.status_code, 200, imported.text)
        body = imported.json()
        self.assertEqual(body["stats"]["created"], 11)
        self.assertEqual(body["files"][0]["rows"], 11)
        listed = self.client.get("/v1/customers", headers=self.headers)
        self.assertEqual(listed.json()["total"], 11)
        phones = {item["phone"] for item in listed.json()["items"]}
        self.assertEqual(len(phones), 11)

    def test_preview_and_import_thousands_of_rows(self) -> None:
        rows = [[f"K{index}", f"0903{index:06d}", f"Huế {index}"] for index in range(1200)]
        name, body = self._xlsx("ngan.xlsx", ["Tên khách", "SĐT", "Địa chỉ"], rows)
        preview = self.client.post(
            "/v1/customers/preview",
            headers=self.headers,
            files=[("files", (name, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        data = preview.json()
        self.assertEqual(data["files"][0]["rowCount"], 1200)
        self.assertTrue(data["files"][0]["truncated"])
        self.assertIn("đĩa", data["applyNote"])
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Tên khách"},
                        "phone": {"index": 1, "header": "SĐT"},
                        "address": {"index": 2, "header": "Địa chỉ"},
                    }
                )
            },
            files=[self._file("ngan.xlsx", ["Tên khách", "SĐT", "Địa chỉ"], rows)],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["stats"]["created"], 1200)
        self.assertEqual(imported.json()["total"], 1200)
        leftover = list((settings.data_dir / "uploads").glob("khach-up-*")) if (settings.data_dir / "uploads").exists() else []
        self.assertEqual(leftover, [])
        kept = list((settings.data_dir / "imports").rglob("*.xlsx")) if (settings.data_dir / "imports").exists() else []
        self.assertTrue(any(path.name == "ngan.xlsx" for path in kept), kept)
        history = self.client.get("/v1/customers/sessions", headers=self.headers)
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json()["total"], 1200)
        self.assertEqual(history.json()["uniquePhones"], 1200)
        self.assertEqual(history.json()["emptyPhone"], 0)
        self.assertEqual(history.json()["completeContacts"], 0)
        self.assertEqual(history.json()["duplicatePhones"], 0)
        self.assertEqual(history.json()["rowSum"], 1200)
        self.assertEqual(history.json()["repeatRows"], 0)
        self.assertTrue(history.json()["sessions"])
        latest = history.json()["sessions"][0]
        self.assertEqual(latest["incoming"], 1200)
        self.assertEqual(latest["created"], 1200)
        self.assertEqual(latest["unchanged"], 0)
        self.assertTrue(latest["readOk"])
        self.assertTrue(history.json()["complete"])

    def test_import_keeps_all_unique_phones_across_batches(self) -> None:
        rows = [[f"K{index}", f"0905{index:06d}", f"Huế {index}"] for index in range(3500)]
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Tên khách"},
                        "phone": {"index": 1, "header": "SĐT"},
                        "address": {"index": 2, "header": "Địa chỉ"},
                    }
                )
            },
            files=[self._file("du.xlsx", ["Tên khách", "SĐT", "Địa chỉ"], rows)],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        body = imported.json()
        self.assertEqual(body["stats"]["incoming"], 3500)
        self.assertEqual(body["stats"]["created"], 3500)
        self.assertEqual(body["total"], 3500)
        listed = self.client.get("/v1/customers", headers=self.headers)
        self.assertEqual(listed.json()["total"], 3500)

    def test_import_headerless_file_keeps_name_phone_address(self) -> None:
        rows = [
            ["Nguyễn Lan", "0901222333", "12 Lê Lợi, phường Bến Nghé, Quận 1, TP.HCM"],
            ["Trần Minh", "0901444555", "Ha Noi"],
        ]
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Cột A"},
                        "phone": {"index": 1, "header": "Cột B"},
                        "address": {"index": 2, "header": "Cột C"},
                    }
                )
            },
            files=[self._file("khong-tieu-de.xlsx", rows[0], rows[1:])],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["stats"]["created"], 2)
        listed = self.client.get("/v1/customers", headers=self.headers)
        items = {item["phone"]: item for item in listed.json()["items"]}
        self.assertEqual(items["0901222333"]["name"], "Nguyễn Lan")
        self.assertIn("Lê Lợi", items["0901222333"]["address"])
        self.assertEqual(items["0901444555"]["name"], "Trần Minh")

    def test_import_fills_name_phone_when_client_only_mapped_address(self) -> None:
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "address": {
                            "index": 2,
                            "header": "lô 41 đường số 2, KCN An Đồn, Sơn Trà, Đà Nẵng",
                        }
                    }
                )
            },
            files=[
                self._file(
                    "tong-hop.xlsx",
                    ["Nguyễn Lan", "0901222333", "lô 41 đường số 2, KCN An Đồn, Sơn Trà, Đà Nẵng"],
                    [["Trần Minh", "0901444555", "12 Lê Lợi, phường Bến Nghé, Quận 1, TP.HCM"]],
                )
            ],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["stats"]["created"], 2)
        items = {item["phone"]: item for item in self.client.get("/v1/customers", headers=self.headers).json()["items"]}
        self.assertEqual(items["0901222333"]["name"], "Nguyễn Lan")
        self.assertIn("An Đồn", items["0901222333"]["address"])
        self.assertEqual(items["0901444555"]["name"], "Trần Minh")
        self.assertIn("Lê Lợi", items["0901444555"]["address"])

    def test_import_receiver_headers_still_fill_when_only_address_chosen(self) -> None:
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {"address": {"index": 2, "header": "Địa chỉ người nhận"}}
                )
            },
            files=[
                self._file(
                    "nhan-thieu.xlsx",
                    ["Tên người nhận", "SĐT người nhận", "Địa chỉ người nhận"],
                    [["Nguyễn Lan", "0901222333", LONG_HUE]],
                )
            ],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        item = self.client.get("/v1/customers", headers=self.headers).json()["items"][0]
        self.assertEqual(item["name"], "Nguyễn Lan")
        self.assertEqual(item["phone"], "0901222333")
        self.assertEqual(item["address"], LONG_HUE)

    def test_import_second_file_with_different_layout_still_keeps_customers(self) -> None:
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Tên khách"},
                        "phone": {"index": 1, "header": "SĐT"},
                        "address": {"index": 2, "header": "Địa chỉ"},
                    }
                )
            },
            files=[
                self._file(
                    "file-a.xlsx",
                    ["Tên khách", "SĐT", "Địa chỉ"],
                    [["Lan", "0901222333", LONG_HUE]],
                ),
                self._file(
                    "file-b.xlsx",
                    ["Số điện thoại", "Họ tên", "Địa chỉ giao"],
                    [["0901444555", "Trần Minh", "12 Lê Lợi, phường Bến Nghé, Quận 1, TP.HCM"]],
                ),
                self._file(
                    "file-c.xlsx",
                    ["Nguyễn Hoa", "0901999888", "lô 41 đường số 2, Sơn Trà, Đà Nẵng"],
                    [],
                ),
            ],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["stats"]["created"], 3)
        self.assertEqual(imported.json()["emptyFiles"], [])
        items = {item["phone"]: item for item in self.client.get("/v1/customers", headers=self.headers).json()["items"]}
        self.assertEqual(items["0901222333"]["name"], "Lan")
        self.assertEqual(items["0901444555"]["name"], "Trần Minh")
        self.assertIn("Lê Lợi", items["0901444555"]["address"])
        self.assertEqual(items["0901999888"]["name"], "Nguyễn Hoa")

    def test_import_receiver_headers_keeps_name_phone_address(self) -> None:
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Tên người nhận"},
                        "phone": {"index": 1, "header": "SĐT người nhận"},
                        "address": {"index": 2, "header": "Địa chỉ người nhận"},
                    }
                )
            },
            files=[
                self._file(
                    "nhan.xlsx",
                    ["Tên người nhận", "SĐT người nhận", "Địa chỉ người nhận"],
                    [["Nguyễn Lan", "0901222333", LONG_HUE]],
                )
            ],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        item = self.client.get("/v1/customers", headers=self.headers).json()["items"][0]
        self.assertEqual(item["name"], "Nguyễn Lan")
        self.assertEqual(item["phone"], "0901222333")
        self.assertEqual(item["address"], LONG_HUE)

    def test_later_import_clears_old_empty_file(self) -> None:
        db.record_action(
            settings.db_path,
            at="2026-10-24T04:33:56+00:00",
            actor="me",
            source="hub",
            kind="note",
            summary="Nạp Excel: thêm 0, bổ sung 0, giữ 0, gộp 0.",
            detail=json.dumps(
                {
                    "stats": {"created": 0, "updated": 0, "unchanged": 0, "incoming": 0},
                    "files": [{"name": "delivery_export_1.xlsx", "rows": 0}],
                    "emptyFiles": ["delivery_export_1.xlsx"],
                    "fileCount": 1,
                    "okFiles": 0,
                },
                ensure_ascii=False,
            ),
        )
        stale = self.client.get("/v1/customers/sessions", headers=self.headers)
        self.assertEqual(stale.status_code, 200, stale.text)
        self.assertIn("delivery_export_1.xlsx", stale.json()["needReupload"])
        self.assertFalse(stale.json()["complete"])
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Tên người nhận"},
                        "phone": {"index": 1, "header": "SĐT người nhận"},
                        "address": {"index": 2, "header": "Địa chỉ người nhận"},
                    }
                )
            },
            files=[
                self._file(
                    "delivery_export_1.xlsx",
                    ["Tên người nhận", "SĐT người nhận", "Địa chỉ người nhận"],
                    [["Nguyễn Lan", "0901222333", LONG_HUE]],
                )
            ],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["stats"]["created"], 1)
        history = self.client.get("/v1/customers/sessions", headers=self.headers)
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json()["needReupload"], [])
        self.assertTrue(history.json()["complete"])
        old = [item for item in history.json()["sessions"] if item["at"] == "2026-10-24T04:33:56+00:00"][0]
        self.assertEqual(old["emptyFiles"], [])
        self.assertEqual(old["resolvedEmpty"], ["delivery_export_1.xlsx"])
        self.assertTrue(old["laterOk"])
        self.assertEqual(history.json()["uniquePhones"], 1)
        self.assertEqual(history.json()["emptyPhone"], 0)
        self.assertEqual(history.json()["duplicatePhones"], 0)

    def test_large_warehouse_does_not_call_a_finished_batch_missing(self) -> None:
        db.set_customer_total(settings.db_path, 200_000)
        db.record_action(
            settings.db_path,
            at="2026-10-25T10:54:15+00:00",
            actor="me",
            source="hub",
            kind="note",
            summary="Nạp Excel: thêm 5000, bổ sung 1, giữ 1, gộp 0.",
            detail=json.dumps(
                {
                    "stats": {"created": 5000, "updated": 1, "unchanged": 1, "incoming": 5002},
                    "importedAt": "2026-10-25T10:54:15+00:00",
                    "files": [{"name": "data-a.xlsx", "rows": 5002}],
                    "fileCount": 1,
                    "okFiles": 1,
                },
                ensure_ascii=False,
            ),
        )
        history = self.client.get("/v1/customers/sessions", headers=self.headers)
        self.assertEqual(history.status_code, 200, history.text)
        body = history.json()
        self.assertTrue(body["complete"])
        self.assertEqual(body["needReupload"], [])
        self.assertEqual(body["needCount"], 0)
        self.assertFalse(body["sessions"][0]["missing"])

    def test_reread_reads_the_kept_copy_of_an_unread_file(self) -> None:
        db.record_action(
            settings.db_path,
            at="2026-10-24T04:33:56+00:00",
            actor="me",
            source="hub",
            kind="note",
            summary="Nạp Excel: thêm 0, bổ sung 0, giữ 0, gộp 0.",
            detail=json.dumps(
                {
                    "stats": {"created": 0, "updated": 0, "unchanged": 0, "incoming": 0},
                    "files": [{"name": "delivery_export_1.xlsx", "rows": 0}],
                    "emptyFiles": ["delivery_export_1.xlsx"],
                    "fileCount": 1,
                    "okFiles": 0,
                },
                ensure_ascii=False,
            ),
        )
        folder = settings.imports_dir() / "20261024T010101"
        folder.mkdir(parents=True)
        (folder / "delivery_export_1.xlsx").write_bytes(
            write_xlsx(
                ["Tên khách", "SĐT", "Địa chỉ"],
                [["Nguyễn Lan", "0901222333", LONG_HUE]],
            )
        )
        started = self.client.post("/v1/customers/imports/reread", headers=self.headers, json={})
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(started.json()["found"], 1)
        self.assertEqual(started.json()["missing"], [])
        job = self._wait_job(started.json()["job"])
        self.assertEqual(job["status"], "done", job.get("error"))
        self.assertEqual(job["result"]["stats"]["created"], 1)
        history = self.client.get("/v1/customers/sessions", headers=self.headers)
        self.assertEqual(history.json()["needReupload"], [])
        again = self.client.post("/v1/customers/imports/reread", headers=self.headers, json={})
        self.assertEqual(again.status_code, 200, again.text)
        self.assertIsNone(again.json()["job"])
        self.assertIn("Không còn file", again.json()["detail"])

    def test_store_page_filters_customers_who_have_the_chosen_fields(self) -> None:
        now = "2026-10-26T00:00:00+00:00"
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "full",
                    "name": "Nguyễn Lan",
                    "phone": "0901111111",
                    "address": "Huế",
                    "adminAddress": "Thừa Thiên Huế",
                    "orderContent": "Nước mắm",
                    "codAmount": "120000",
                    "facebookUid": "1001",
                    "tiktokId": "tt1",
                    "createdAt": now,
                    "updatedAt": now,
                },
                {
                    "id": "thin",
                    "name": "Trần Minh",
                    "phone": "0902222222",
                    "address": "",
                    "createdAt": now,
                    "updatedAt": now,
                },
            ],
            [],
        )
        listed = self.client.get(
            "/v1/customers",
            headers=self.headers,
            params={"has": "name,address,codAmount", "limit": 50},
        )
        self.assertEqual(listed.status_code, 200, listed.text)
        phones = [item["phone"] for item in listed.json()["items"]]
        self.assertEqual(phones, ["0901111111"])
        self.assertFalse(listed.json()["hasMore"])
        unknown = self.client.get("/v1/customers", headers=self.headers, params={"has": "matKhau"})
        self.assertEqual(unknown.status_code, 400, unknown.text)

    def test_store_filter_finds_old_rows_without_scanning_the_whole_warehouse(self) -> None:
        now = "2026-10-26T00:00:00+00:00"
        rows = [
            {
                "id": "old",
                "name": "Cũ",
                "phone": "0901000001",
                "address": "Huế",
                "createdAt": now,
                "updatedAt": now,
            }
        ]
        rows.extend(
            {
                "id": f"new{index}",
                "name": f"Mới {index}",
                "phone": f"0902{index:06d}",
                "address": "",
                "createdAt": now,
                "updatedAt": now,
            }
            for index in range(8)
        )
        db.replace_customers(settings.db_path, rows, [])
        shown, before, after, has_more = db.browse_customers(
            settings.db_path,
            limit=2,
            filled=["address"],
            budget=3,
        )
        self.assertEqual([item["phone"] for item in shown], ["0901000001"])
        self.assertIsNone(before)
        self.assertTrue(has_more)
        self.assertTrue(after)
        empty, _before, next_after, more = db.browse_customers(
            settings.db_path,
            limit=2,
            filled=["tiktokId"],
            budget=3,
        )
        self.assertEqual(empty, [])
        self.assertTrue(more)
        self.assertTrue(next_after)

    def test_store_page_walks_every_saved_customer(self) -> None:
        now = "2026-10-26T00:00:00+00:00"
        db.replace_customers(
            settings.db_path,
            [
                {"id": "a", "name": "An", "phone": "0901000001", "address": "Huế", "createdAt": now, "updatedAt": now},
                {"id": "b", "name": "Bình", "phone": "0901000002", "address": "Đà Nẵng", "createdAt": now, "updatedAt": now},
                {"id": "c", "name": "Chi", "phone": "0901000003", "address": "Hà Nội", "createdAt": now, "updatedAt": now},
            ],
            [],
        )
        seen: list[str] = []
        before = 0
        for _ in range(5):
            params = {"limit": 1}
            if before:
                params["before"] = before
            page = self.client.get("/v1/customers", headers=self.headers, params=params)
            self.assertEqual(page.status_code, 200, page.text)
            body = page.json()
            self.assertEqual(len(body["items"]), 1)
            seen.append(body["items"][0]["phone"])
            if not body["hasMore"]:
                break
            before = int(body["nextBefore"])
        self.assertEqual(seen, ["0901000003", "0901000002", "0901000001"])

    def test_lookup_file_skips_facebook_uid(self) -> None:
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "c1",
                    "name": "Lan",
                    "phone": "0901222333",
                    "address": "Huế",
                    "adminAddress": "Thừa Thiên Huế",
                    "facebookUid": "1000123456789",
                    "tiktokId": "",
                    "createdAt": "2026-01-01T00:00:00+00:00",
                    "updatedAt": "2026-01-01T00:00:00+00:00",
                }
            ],
            [],
        )
        name, file_body = self._xlsx(
            "so.xlsx",
            ["SĐT", "UID Facebook"],
            [["0901222333", "1000123456789"], ["", "1000999888777"]],
        )
        looked = self.client.post(
            "/v1/customers/lookup",
            headers=self.headers,
            data={"text": ""},
            files=[("files", (name, file_body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(looked.status_code, 200, looked.text)
        body = looked.json()
        self.assertEqual(body["stats"]["queried"], 1)
        self.assertEqual(body["stats"]["found"], 1)
        self.assertEqual(body["stats"]["missing"], 0)
        self.assertEqual(body["items"][0]["customer"]["name"], "Lan")

    def test_search_phone_variant_does_not_need_full_warehouse(self) -> None:
        db.replace_customers(
            settings.db_path,
            [
                {
                    "id": "c1",
                    "name": "Lan",
                    "phone": "0901222333",
                    "address": "Huế",
                    "facebookUid": "",
                    "tiktokId": "",
                    "createdAt": "2026-01-01T00:00:00+00:00",
                    "updatedAt": "2026-01-01T00:00:00+00:00",
                }
            ],
            [],
        )
        found = self.client.get("/v1/customers?q=84901222333", headers=self.headers)
        self.assertEqual(found.status_code, 200, found.text)
        self.assertEqual(found.json()["matched"], 1)
        self.assertEqual(found.json()["items"][0]["name"], "Lan")

    def test_import_uses_phone_on_row_and_keeps_every_number_from_new_file(self) -> None:
        first = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={
                "mapping": json.dumps(
                    {
                        "name": {"index": 0, "header": "Tên"},
                        "phone": {"index": 1, "header": "SĐT"},
                        "address": {"index": 2, "header": "Địa chỉ"},
                    }
                )
            },
            files=[self._file("cu.xlsx", ["Tên", "SĐT", "Địa chỉ"], [["Lan", "0901111111", LONG_HUE]])],
        )
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["stats"]["created"], 1)
        mapping = {
            "name": {"index": 0, "header": "Tên"},
            "phone": {"index": 1, "header": "Giới tính"},
            "facebookUid": {"index": 2, "header": "UID Facebook"},
            "address": {"index": 4, "header": "Địa chỉ"},
        }
        rows = [
            ["Lan", "Nữ", "100007416894544", "0901111111", "45 Trần Phú, phường An Hải Tây, Sơn Trà"],
            ["Minh", "Nam", "100007416894545", "0902222222", "15 Hùng Vương, phường Lộc Thọ, Nha Trang"],
            ["Hoa", "Nữ", "100007416894546", "84903333333", "9 Quang Trung, phường Lê Lợi, Quy Nhơn"],
            ["Không số", "Nam", "100007416894547", "", "Chỉ địa chỉ"],
        ]
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={"mapping": json.dumps(mapping)},
            files=[self._file("moi.xlsx", ["Tên", "Giới tính", "UID Facebook", "Ghi chú", "Địa chỉ"], rows)],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        stats = imported.json()["stats"]
        files = imported.json()["files"]
        self.assertEqual(stats["incoming"], 3)
        self.assertEqual(stats["created"], 2)
        self.assertEqual(stats["updated"], 1)
        self.assertEqual(stats["skipped"], 0)
        self.assertEqual(files[0]["phonesOnFile"], 3)
        self.assertEqual(files[0]["rows"], 3)
        listed = self.client.get("/v1/customers", headers=self.headers)
        items = {item["phone"]: item for item in listed.json()["items"]}
        self.assertEqual(set(items), {"0901111111", "0902222222", "0903333333"})
        self.assertEqual(items["0901111111"]["name"], "Lan")
        self.assertEqual(
            items["0901111111"]["address"],
            LONG_HUE + "\n45 Trần Phú, phường An Hải Tây, Sơn Trà",
        )
        self.assertEqual(items["0902222222"]["name"], "Minh")
        self.assertEqual(items["0903333333"]["name"], "Hoa")
        again = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={"mapping": json.dumps(mapping)},
            files=[self._file("moi2.xlsx", ["Tên", "Giới tính", "UID Facebook", "Ghi chú", "Địa chỉ"], rows)],
        )
        self.assertEqual(again.status_code, 200, again.text)
        again_stats = again.json()["stats"]
        self.assertEqual(again_stats["created"], 0)
        self.assertEqual(again_stats["incoming"], 3)
        self.assertEqual(again_stats["created"] + again_stats["updated"] + again_stats["unchanged"], 3)
        self.assertEqual(self.client.get("/v1/customers", headers=self.headers).json()["total"], 3)

    def test_import_complete_scenarios_every_row_is_a_customer(self) -> None:
        from control_plane.excel_import import write_xlsx_sheets

        mapping = {
            "name": {"index": 0, "header": "Tên"},
            "phone": {"index": 1, "header": "SĐT"},
            "address": {"index": 2, "header": "Địa chỉ"},
        }
        payload = write_xlsx_sheets(
            [
                (
                    "Mot",
                    [
                        ["Tên", "SĐT", "Địa chỉ"],
                        ["Lan", "0901111111", LONG_HUE],
                        ["", "", ""],
                        ["Minh", "LH 0902.222.222", "45 Trần Phú, phường An Hải Tây, Sơn Trà"],
                    ],
                ),
                (
                    "Hai",
                    [
                        ["Họ tên", "Số điện thoại", "Địa chỉ nhận"],
                        ["Hoa", "84903333333", "15 Hùng Vương, phường Lộc Thọ, Nha Trang"],
                        ["An", "0901444444", "9 Quang Trung, phường Lê Lợi, Quy Nhơn"],
                    ],
                ),
                (
                    "Ba",
                    [
                        ["Bình", "0901555555", "88 Lý Thường Kiệt, phường Hàng Trống, Hoàn Kiếm"],
                        ["Lan lại", "0901111111", "Số 15 đường Nguyễn Huệ, phường Phú Hội"],
                    ],
                ),
            ]
        )
        imported = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={"mapping": json.dumps(mapping)},
            files=[
                (
                    "files",
                    (
                        "du-kien.xlsx",
                        payload,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    ),
                )
            ],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        stats = imported.json()["stats"]
        self.assertEqual(stats["incoming"], 6)
        self.assertEqual(stats["created"], 5)
        self.assertEqual(stats["updated"], 1)
        self.assertEqual(stats["created"] + stats["updated"] + stats["unchanged"], 6)
        self.assertEqual(imported.json()["files"][0]["phonesOnFile"], 6)
        items = {item["phone"]: item for item in self.client.get("/v1/customers", headers=self.headers).json()["items"]}
        self.assertEqual(
            set(items),
            {"0901111111", "0902222222", "0903333333", "0901444444", "0901555555"},
        )
        self.assertEqual(
            items["0901111111"]["address"],
            LONG_HUE + "\nSố 15 đường Nguyễn Huệ, phường Phú Hội",
        )
        self.assertEqual(items["0901111111"]["name"], "Lan\nLan lại")
        again = self.client.post(
            "/v1/customers/import",
            headers=self.headers,
            data={"mapping": json.dumps(mapping)},
            files=[
                (
                    "files",
                    (
                        "du-kien-2.xlsx",
                        payload,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    ),
                )
            ],
        )
        self.assertEqual(again.status_code, 200, again.text)
        again_stats = again.json()["stats"]
        self.assertEqual(again_stats["created"], 0)
        self.assertEqual(again_stats["incoming"], 6)
        self.assertEqual(again_stats["created"] + again_stats["updated"] + again_stats["unchanged"], 6)
        self.assertEqual(self.client.get("/v1/customers", headers=self.headers).json()["total"], 5)


if __name__ == "__main__":
    unittest.main()
