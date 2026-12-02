from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from fb_poller.desk import (
    accepted_post_url,
    apply_update_zip,
    client_allowed,
    comments_csv,
    kpi_interval,
    layout_warning,
    newer_version,
    save_shot,
    systemctl_args,
)
from fb_poller.workers.proxy_manager import ProxyConfig, ProxyManager


class DeskTests(unittest.TestCase):
    def test_urls_network_and_kpi(self) -> None:
        self.assertEqual(
            accepted_post_url("https://www.facebook.com/groups/1/posts/2"),
            "https://www.facebook.com/groups/1/posts/2",
        )
        self.assertIsNone(accepted_post_url("http://www.facebook.com/posts/2"))
        self.assertIsNone(accepted_post_url("https://example.com/posts/2"))
        self.assertTrue(client_allowed("127.0.0.1"))
        self.assertTrue(client_allowed("10.1.1.5"))
        self.assertFalse(client_allowed("8.8.8.8"))
        with tempfile.TemporaryDirectory() as raw:
            allow = Path(raw) / "clean-allow.txt"
            allow.write_text("# ghi chú\n203.0.113.9\n", encoding="utf-8")
            self.assertTrue(client_allowed("203.0.113.9", allow))
        rows = [{"ok": False, "error_code": "nav", "error_detail": "login wall"} for _ in range(6)]
        rows += [{"ok": True, "latency_ms": 100} for _ in range(4)]
        self.assertIsNotNone(layout_warning(rows))
        steady = [{"ok": True, "latency_ms": 1000} for _ in range(60)]
        self.assertEqual(kpi_interval(steady, current=45), 30)
        slow = [{"ok": True, "latency_ms": 9000} for _ in range(60)]
        self.assertEqual(kpi_interval(slow, current=45), 45)
        self.assertIn("xin chào", comments_csv([{"comment_id": "1", "post_id": 2, "text": "xin chào"}]))
        self.assertTrue(newer_version("0.2.0", "0.1.0"))
        self.assertFalse(newer_version("0.1.0", "0.1.0"))
        with self.assertRaises(ValueError):
            systemctl_args("reboot")

    def test_update_zip_skips_data_and_parent_paths(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            archive = root / "pack.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("fb_poller/demo.py", "VALUE = 1\n")
                bundle.writestr("data/secret.txt", "nope")
                bundle.writestr("../outside.txt", "nope")
            copied = apply_update_zip(archive, root)
            self.assertEqual(copied, 1)
            self.assertEqual((root / "fb_poller" / "demo.py").read_text(encoding="utf-8"), "VALUE = 1\n")
            self.assertFalse((root / "data" / "secret.txt").exists())
            shot = save_shot(root / "data", 4, b"png")
            self.assertIsNotNone(shot)

    def test_resting_static_proxy_uses_4g(self) -> None:
        now = {"t": 0.0}
        manager = ProxyManager(object(), clock=lambda: now["t"], rest_seconds=10, fail_limit=1)
        manager._configs = [ProxyConfig(id=3, server="http://static:1", raw="static")]
        manager._mobile = [ProxyConfig(id=None, server="http://mobile:1", raw="mobile")]
        self.assertEqual(manager.proxy_for_slot(0).server, "http://static:1")
        self.assertTrue(manager.note_failure(3))
        self.assertEqual(manager.proxy_for_slot(0).server, "http://mobile:1")


if __name__ == "__main__":
    unittest.main()
