"""Giao diện dọn rác: một công tắc, không nhận đường dẫn xoá."""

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
        ui = CleanUI(
            self.project,
            home=self.home,
            temp_dir=self.temp,
            include_system=False,
            maintenance=False,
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

    def test_switch_runs_every_safe_clean(self) -> None:
        status, off, _header = self._call("POST", "/api/state", {"on": False})
        self.assertEqual(status, 200)
        self.assertFalse(off["on"])
        self.assertTrue(self.old.exists())

        status, denied, _header = self._call("POST", "/api/state", {"on": True})
        self.assertEqual(status, 400)
        self.assertIn("xác nhận", denied["error"].casefold())
        self.assertTrue(self.old.exists())

        status, on, _header = self._call("POST", "/api/state", {"on": True, "confirm": True})
        self.assertEqual(status, 200)
        self.assertTrue(on["on"])
        self.assertFalse(self.old.exists())
        self.assertEqual((self.project / ".env").read_text(encoding="utf-8"), "TOKEN=secret\n")
        self.assertGreater((on["last"]["deleted_files"] or 0) + (on["last"]["quarantined_files"] or 0), 0)

        status, again, _header = self._call("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(again["on"])

    def test_page_is_only_a_switch(self) -> None:
        request = urllib.request.Request(self.base + "/")
        with urllib.request.urlopen(request, timeout=10) as response:
            html = response.read().decode("utf-8")
        self.assertIn("Bật để dọn và giữ máy chạy đều", html)
        self.assertNotIn("Mã vào cửa", html)
        self.assertNotIn("Chọn nhóm", html)

    def test_posts_and_outside_network(self) -> None:
        status, added, _header = self._call(
            "POST",
            "/api/posts",
            {"url": "https://www.facebook.com/groups/1/posts/2"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(added["inserted"], 1)
        status, paused, _header = self._call("POST", "/api/posts/pause", {"id": 1, "paused": True})
        self.assertEqual(status, 200)
        self.assertTrue(paused["ok"])
        status, listed, _header = self._call("GET", "/api/posts")
        self.assertEqual(listed["posts"][0]["status"], "paused")
        status, exported, _header = self._call("GET", "/api/comments?post=1")
        self.assertEqual(exported["comments"], [])

        request = urllib.request.Request(self.base + "/api/state", headers={"X-Forwarded-For": "8.8.8.8"})
        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(raised.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
