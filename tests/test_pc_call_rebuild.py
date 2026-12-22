"""Tái tạo cuộc gọi từ file ghi âm đã lưu và cập nhật không dừng ở nguồn lỗi."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from control_plane.pc_call_rebuild import method_catalog, rebuild_call
from control_plane.pc_software import apply_update


def _wav(path: Path, seconds: float = 3.0) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=frequency=180:duration={seconds}", "-ac", "1", "-ar", "16000", str(path)],
        check=True,
        capture_output=True,
    )


class CallRebuildTests(unittest.TestCase):
    def test_catalog_lists_saved_call_methods(self) -> None:
        ids = {item["id"] for item in method_catalog()}
        for need in ("goc", "cuoc_goi", "nhan_vien", "khach", "lam_sach", "cau"):
            self.assertIn(need, ids)

    def test_rebuild_call_from_saved_turns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            recordings = root / "in"
            output = root / "out"
            recordings.mkdir()
            (output / "reports").mkdir(parents=True)
            wav = recordings / "cuoc.wav"
            _wav(wav, 3.0)
            report = {
                "file": {"originalName": "cuoc.wav"},
                "hasTranscript": True,
                "turns": [
                    {"role": "agent", "text": "Dạ em chào anh.", "start": 0.2, "end": 1.1},
                    {"role": "customer", "text": "Đặt giúp em.", "start": 1.4, "end": 2.2},
                ],
            }
            (output / "reports" / "cuoc.json").write_text(json.dumps(report), encoding="utf-8")
            original = rebuild_call(recordings, output, "cuoc.wav", "goc")
            self.assertTrue(original.get("ok"), original)
            rebuilt = rebuild_call(recordings, output, "cuoc.wav", "cuoc_goi")
            self.assertTrue(rebuilt.get("ok"), rebuilt)
            self.assertEqual(rebuilt.get("turns"), 2)
            agent = rebuild_call(recordings, output, "cuoc.wav", "nhan_vien")
            self.assertTrue(agent.get("ok"), agent)
            cleaned = rebuild_call(recordings, output, "cuoc.wav", "lam_sach")
            self.assertTrue(cleaned.get("ok"), cleaned)

    def test_update_falls_through_when_first_package_is_wrong(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "app"
            root.mkdir()
            (root / "VERSION").write_text("0.1.0\n", encoding="utf-8")
            (root / "control_plane").mkdir()
            good = Path(tmp) / "good.zip"
            inner = Path(tmp) / "pkg"
            inner.mkdir()
            (inner / "VERSION").write_text("0.2.0\n", encoding="utf-8")
            (inner / "control_plane").mkdir()
            (inner / "control_plane" / "__init__.py").write_text("x" * 1200, encoding="utf-8")
            with zipfile.ZipFile(good, "w") as archive:
                for path in inner.rglob("*"):
                    archive.write(path, path.relative_to(inner))

            def fake_download(url: str, dest: Path, *, headers: dict) -> None:
                if url.endswith("/tai/pc.zip"):
                    dest.write_bytes(b"not-a-zip")
                    return
                dest.write_bytes(good.read_bytes())

            check = {
                "available": True,
                "remoteVersion": "0.2.0",
                "source": "hub",
                "manifest": {"packageUrl": "/tai/pc.zip"},
            }
            with patch("control_plane.pc_software.check_update", return_value=check), patch(
                "control_plane.pc_software._download_zip", side_effect=fake_download
            ), patch("control_plane.pc_software.time.sleep", return_value=None):
                done = apply_update(root, hub_url="http://hub.example", force=True)
            self.assertTrue(done.get("ok"), done)
            self.assertTrue(done.get("updated"), done)
            self.assertEqual((root / "VERSION").read_text(encoding="utf-8").strip(), "0.2.0")


if __name__ == "__main__":
    unittest.main()
