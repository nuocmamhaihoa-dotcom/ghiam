"""Giao diện dọn rác: phải có mã, phải xác nhận, và không nhận đường dẫn xoá."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from fb_poller.clean_ui import CleanUI, build_server


class CleanUITests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.project = self.root / "proj"
        self.home = self.root / "home"
        self.temp = self.root / "temp"
        self.project.mkdir()
        self.home.mkdir()
        (self.project / "data").mkdir()
        self.temp.mkdir()
        self.old = self.temp / "old.tmp"
        self.old.write_bytes(b"junk-data")
        stamp = time.time() - 10 * 24 * 3600
        os.utime(self.old, (stamp, stamp))
        (self.project / ".env").write_text("TOKEN=secret\n", encoding="utf-8")
        self.token = "ma-vao-cua-du-dai-123"
        ui = CleanUI(
            self.project,
            self.token,
            home=self.home,
            temp_dir=self.temp,
            include_system=False,
        )
        self.server = build_server(ui, "127.0.0.1", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()
        self._tmp.cleanup()

    def _call(self, method: str, path: str, body: dict | None = None, cookie: str | None = None) -> tuple[int, dict, str | None]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.base + path, data=data, method=method)
        if body is not None:
            request.add_header("Content-Type", "application/json")
        if cookie:
            request.add_header("Cookie", cookie)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                payload = json.loads(response.read().decode("utf-8"))
                set_cookie = response.headers.get("Set-Cookie")
                return response.status, payload, set_cookie
        except urllib.error.HTTPError as exc:
            payload = json.loads(exc.read().decode("utf-8"))
            return exc.code, payload, exc.headers.get("Set-Cookie")

    def _login(self) -> str:
        status, _payload, header = self._call("POST", "/api/login", {"token": self.token})
        self.assertEqual(status, 200)
        self.assertIsNotNone(header)
        assert header is not None
        return header.split(";", 1)[0]

    def test_guest_cannot_clean_and_confirm_is_required(self) -> None:
        status, payload, _header = self._call("POST", "/api/apply", {"confirm": True, "only": ["temp"]})
        self.assertEqual(status, 401)
        self.assertIn("mã", payload["error"].casefold())
        self.assertTrue(self.old.exists())

        status, _payload, _header = self._call("POST", "/api/login", {"token": "sai-mat-khau-qua"})
        self.assertEqual(status, 401)

        cookie = self._login()
        status, payload, _header = self._call("POST", "/api/apply", {"only": ["temp"]}, cookie)
        self.assertEqual(status, 400)
        self.assertTrue(self.old.exists())
        self.assertTrue((self.project / ".env").read_text(encoding="utf-8").startswith("TOKEN="))

        status, preview, _header = self._call("POST", "/api/preview", {"only": ["temp"]}, cookie)
        self.assertEqual(status, 200)
        self.assertGreater(preview["files"], 0)
        self.assertTrue(self.old.exists())

        status, applied, _header = self._call(
            "POST",
            "/api/apply",
            {"confirm": True, "only": ["temp"]},
            cookie,
        )
        self.assertEqual(status, 200)
        self.assertFalse(self.old.exists())
        self.assertGreater(applied["quarantined_files"], 0)
        self.assertEqual((self.project / ".env").read_text(encoding="utf-8"), "TOKEN=secret\n")

        status, restored, _header = self._call("POST", "/api/restore", {"confirm": True, "ids": []}, cookie)
        self.assertEqual(status, 400)
        listed, rows, _header = self._call("GET", "/api/quarantine", cookie=cookie)
        self.assertEqual(listed, 200)
        self.assertEqual(len(rows["items"]), 1)
        status, restored, _header = self._call(
            "POST",
            "/api/restore",
            {"confirm": True, "ids": [rows["items"][0]["id"]]},
            cookie,
        )
        self.assertEqual(status, 200)
        self.assertEqual(restored["restored"], 1)
        self.assertEqual(self.old.read_bytes(), b"junk-data")

    def test_empty_selection_deletes_nothing(self) -> None:
        cookie = self._login()
        status, _payload, _header = self._call(
            "POST",
            "/api/apply",
            {"confirm": True, "only": []},
            cookie,
        )
        self.assertEqual(status, 200)
        self.assertTrue(self.old.exists())

    def test_page_loads(self) -> None:
        request = urllib.request.Request(self.base + "/")
        with urllib.request.urlopen(request, timeout=10) as response:
            html = response.read().decode("utf-8")
        self.assertIn("Dọn rác máy", html)
        self.assertIn("Cookie", html)


if __name__ == "__main__":
    unittest.main()
