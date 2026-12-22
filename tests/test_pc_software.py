"""Phần mềm PC một cửa: tự chạy khi mở, cập nhật phiên bản mới nhất."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

os.environ["PC_SOFTWARE_AUTOSTART"] = "0"
os.environ["PC_SOFTWARE_OPEN_BROWSER"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from control_plane import pc_software as pcs  # noqa: E402
from control_plane.pc_software import (  # noqa: E402
    PcSoftware,
    apply_git_update,
    apply_zip_update,
    check_update,
    ensure_config,
    parse_version,
    read_version,
    software_jobs,
    version_ahead,
)


ROOT = Path(__file__).resolve().parents[1]


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True)


def _init_repo(path: Path, version: str) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "VERSION").write_text(version + "\n", encoding="utf-8")
    (path / "requirements.txt").write_text("# none\n", encoding="utf-8")
    (path / "pc-call-lab.json").write_text('{"hubUrl":"keep-me","recordingsDir":"data/recordings-in"}\n', encoding="utf-8")
    (path / "data").mkdir(exist_ok=True)
    (path / "data" / "keep.txt").write_text("local-data\n", encoding="utf-8")
    _git(path, "-c", "init.defaultBranch=main", "init")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test")
    _git(path, "config", "commit.gpgsign", "false")
    _git(path, "add", "-A")
    _git(path, "commit", "-m", "init")
    _git(path, "branch", "-M", "main")


class PcSoftwareTests(unittest.TestCase):
    def test_version_compare(self) -> None:
        self.assertEqual(parse_version("0.2.0"), (0, 2, 0))
        self.assertTrue(version_ahead("0.2.0", "0.1.0"))
        self.assertFalse(version_ahead("0.2.0", "0.2.0"))
        self.assertFalse(version_ahead("0.1.9", "0.2.0"))

    def test_apply_update_already_latest_on_git(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_repo(root, "9.9.9")
            done = pcs.apply_update(root, force=True)
            self.assertTrue(done.get("ok"), done)
            self.assertFalse(done.get("updated"))
            self.assertEqual(done.get("reason"), "already_latest")

    def test_github_version_marks_update(self) -> None:
        class _Resp:
            status_code = 200
            text = "0.9.0\n"

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "VERSION").write_text("0.5.0\n", encoding="utf-8")
            with patch("control_plane.pc_software.httpx.get", return_value=_Resp()):
                check = check_update(root, skip_cache=True)
            self.assertTrue(check.get("available"), check)
            self.assertEqual(check.get("source"), "github")
            self.assertEqual(check.get("remoteVersion"), "0.9.0")

    def test_jobs_cover_connect_analyze_watch_update(self) -> None:
        ids = {item["id"] for item in software_jobs()}
        self.assertGreaterEqual(len(ids), 10)
        for need in ("config", "update", "hub", "ity", "analyze", "sync", "watch", "desk"):
            self.assertIn(need, ids)

    def test_ensure_config_adds_auto_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pc-call-lab.example.json").write_text(
                (ROOT / "pc-call-lab.example.json").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            cfg = ensure_config(root)
            self.assertTrue((root / "pc-call-lab.json").is_file())
            self.assertTrue(cfg.get("autoUpdate"))
            self.assertTrue(cfg.get("autoDownload"))
            self.assertEqual(int(cfg.get("pcPort") or 0), 8103)
            self.assertTrue(Path(str(cfg["_recordingsDir"])).is_dir())
            self.assertEqual(cfg.get("hubUrl"), "http://14.225.198.188:8088")

    def test_ensure_config_fills_empty_hub_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pc-call-lab.json").write_text('{"hubUrl":""}\n', encoding="utf-8")
            cfg = ensure_config(root)
            self.assertEqual(cfg.get("hubUrl"), "http://14.225.198.188:8088")
            saved = json.loads((root / "pc-call-lab.json").read_text(encoding="utf-8"))
            self.assertEqual(saved.get("hubUrl"), "http://14.225.198.188:8088")

    def test_save_connect_keeps_ity_password_out_of_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pc-call-lab.example.json").write_text(
                (ROOT / "pc-call-lab.example.json").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            pcs.save_connect_settings(
                root,
                hub_url="http://14.225.198.188:8088",
                hub_token="tok-keep",
                ity_username="shop-ity",
                ity_password="secret-ity",
            )
            saved = json.loads((root / "pc-call-lab.json").read_text(encoding="utf-8"))
            self.assertEqual(saved.get("hubToken"), "tok-keep")
            self.assertNotIn("secret-ity", (root / "pc-call-lab.json").read_text(encoding="utf-8"))
            env_text = (root / ".env").read_text(encoding="utf-8")
            self.assertIn("ITY_USERNAME=shop-ity", env_text)
            self.assertIn("ITY_PASSWORD=secret-ity", env_text)
            from control_plane.pc_lab_stats import has_ity_credentials

            try:
                self.assertTrue(has_ity_credentials())
            finally:
                os.environ.pop("ITY_USERNAME", None)
                os.environ.pop("ITY_PASSWORD", None)

    def test_git_update_preserves_lab_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            origin = base / "origin"
            local = base / "local"
            _init_repo(origin, "0.2.0")
            subprocess.run(["git", "clone", str(origin), str(local)], check=True, capture_output=True, text=True)
            _git(local, "checkout", "main")
            (origin / "VERSION").write_text("0.3.0\n", encoding="utf-8")
            (origin / "NEW.txt").write_text("hello\n", encoding="utf-8")
            _git(origin, "add", "-A")
            _git(origin, "commit", "-m", "bump")
            (local / "pc-call-lab.json").write_text('{"hubUrl":"http://vps:8088","secret":"stay"}\n', encoding="utf-8")
            check = check_update(local)
            self.assertTrue(check.get("available"), check)
            self.assertGreaterEqual(int(check.get("behind") or 0), 1)
            done = apply_git_update(local)
            self.assertTrue(done.get("ok"), done)
            self.assertEqual(read_version(local), "0.3.0")
            self.assertTrue((local / "NEW.txt").is_file())
            saved = json.loads((local / "pc-call-lab.json").read_text(encoding="utf-8"))
            self.assertEqual(saved.get("hubUrl"), "http://vps:8088")
            self.assertEqual(saved.get("secret"), "stay")

    def test_zip_update_preserves_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "app"
            root.mkdir()
            (root / "VERSION").write_text("0.2.0\n", encoding="utf-8")
            (root / "pc-call-lab.json").write_text('{"hubUrl":"keep"}\n', encoding="utf-8")
            (root / "data").mkdir()
            (root / "data" / "keep.txt").write_text("mine\n", encoding="utf-8")
            pack = Path(tmp) / "pkg.zip"
            inner = Path(tmp) / "pkg"
            inner.mkdir()
            (inner / "VERSION").write_text("0.4.0\n", encoding="utf-8")
            (inner / "requirements.txt").write_text("# none\n", encoding="utf-8")
            (inner / "fresh.py").write_text("ok\n", encoding="utf-8")
            (inner / "control_plane").mkdir()
            (inner / "control_plane" / "__init__.py").write_text("", encoding="utf-8")
            with zipfile.ZipFile(pack, "w") as archive:
                for path in inner.rglob("*"):
                    archive.write(path, path.relative_to(inner))
            done = apply_zip_update(root, pack)
            self.assertTrue(done.get("ok"), done)
            self.assertEqual(read_version(root), "0.4.0")
            self.assertTrue((root / "fresh.py").is_file())
            self.assertEqual((root / "data" / "keep.txt").read_text(encoding="utf-8"), "mine\n")
            self.assertIn("keep", (root / "pc-call-lab.json").read_text(encoding="utf-8"))
            (root / ".env").write_text("ITY_USERNAME=keep-user\n", encoding="utf-8")
            (root / "data" / "recordings-in").mkdir(parents=True, exist_ok=True)
            (root / "data" / "recordings-in" / "cu.wav").write_bytes(b"RIFF")
            again = apply_zip_update(root, pack, expected_version="0.4.0")
            self.assertTrue(again.get("ok"), again)
            self.assertEqual((root / ".env").read_text(encoding="utf-8"), "ITY_USERNAME=keep-user\n")
            self.assertEqual((root / "data" / "recordings-in" / "cu.wav").read_bytes(), b"RIFF")
            bad = apply_zip_update(root, pack, expected_version="9.9.9")
            self.assertFalse(bad.get("ok"))
            self.assertEqual(read_version(root), "0.4.0")

    def test_analysis_continues_while_download_is_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pc-call-lab.example.json").write_text(
                (ROOT / "pc-call-lab.example.json").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (root / "VERSION").write_text("0.2.0\n", encoding="utf-8")
            incoming = root / "data" / "recordings-in"
            incoming.mkdir(parents=True)
            wav = incoming / "song-song.wav"
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=180:duration=1.2", "-ac", "1", "-ar", "16000", str(wav)],
                check=True,
                capture_output=True,
            )
            old = wav.stat().st_mtime - 5
            os.utime(wav, (old, old))
            soft = PcSoftware(root=root)
            soft.cfg = ensure_config(root)
            started = threading.Event()
            release = threading.Event()

            def fake_ingest(*_args, **_kwargs):
                started.set()
                release.wait(12)
                return {"ok": True, "downloaded": 0, "skipped": 1, "failed": 0, "listed": 1, "bytes": 0, "sources": ["disk"], "ity": {}, "hub": {}}

            with patch("control_plane.pc_software.ingest_recordings", side_effect=fake_ingest):
                soft.start_background()
                self.assertTrue(started.wait(4))
                deadline = time.time() + 25
                saw_parallel = False
                while time.time() < deadline:
                    lab = soft.refresh_lab()
                    if soft.downloading and int(lab.get("filesAnalyzed") or 0) >= 1:
                        saw_parallel = True
                        break
                    time.sleep(0.2)
                soft.stop_watch()
                release.set()
            self.assertTrue(saw_parallel)

    def test_run_cycle_probes_ffmpeg_without_boot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pc-call-lab.example.json").write_text(
                (ROOT / "pc-call-lab.example.json").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (root / "VERSION").write_text("0.2.0\n", encoding="utf-8")
            soft = PcSoftware(root=root)
            done = soft.run_cycle()
            self.assertTrue(soft.pc.get("ffmpeg"))
            self.assertTrue(done.get("ok"), done)

    def test_pc_app_status_and_update_button_page(self) -> None:
        prev = pcs.SOFTWARE
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "pc-call-lab.example.json").write_text(
                    (ROOT / "pc-call-lab.example.json").read_text(encoding="utf-8"),
                    encoding="utf-8",
                )
                (root / "VERSION").write_text("0.2.0\n", encoding="utf-8")
                pcs.SOFTWARE = PcSoftware(root=root)
                from control_plane.pc_app import app

                with TestClient(app) as client:
                    page = client.get("/")
                    self.assertEqual(page.status_code, 200)
                    self.assertIn("Cập nhật phiên bản mới nhất", page.text)
                    self.assertIn("Tải ghi âm ngay", page.text)
                    self.assertIn("Đã phân tích được", page.text)
                    self.assertIn("Mở là tự tải ghi âm về ổ đĩa PC", page.text)
                    self.assertIn("Tổng quan", page.text)
                    self.assertIn("Ghi âm", page.text)
                    self.assertIn('role="tablist"', page.text)
                    self.assertIn("connectForm", page.text)
                    self.assertIn("/v1/pc/connect", page.text)
                    self.assertIn("File đã tải về PC", page.text)
                    self.assertIn("File đã phân tích", page.text)
                    self.assertIn("Chỉ số phân tích", page.text)
                    status = client.get("/v1/pc/status")
                    self.assertEqual(status.status_code, 200)
                    body = status.json()
                    self.assertTrue(body.get("ok"))
                    self.assertEqual(body.get("version"), "0.2.0")
                    self.assertIn("lab", body)
                    self.assertIn("download", body)
                    self.assertIn("verdict", body)
                    self.assertIn("state", body.get("verdict") or {})
                    missing = client.get("/v1/pc/audio/no-such.wav")
                    self.assertEqual(missing.status_code, 404)
                    jobs = {item["id"] for item in body.get("catalog") or []}
                    self.assertIn("update", jobs)
                    self.assertIn("ity", jobs)
                    health = client.get("/health")
                    self.assertEqual(health.json().get("software"), "pc")
                    connected = client.post(
                        "/v1/pc/connect",
                        json={
                            "hubUrl": "http://14.225.198.188:8088",
                            "hubToken": "tok-ui",
                            "ityUsername": "ui-ity",
                            "ityPassword": "ui-secret",
                        },
                    )
                    self.assertEqual(connected.status_code, 200, connected.text)
                    self.assertTrue(connected.json().get("ok"))
                    self.assertNotIn("ui-secret", connected.text)
                    os.environ.pop("ITY_USERNAME", None)
                    os.environ.pop("ITY_PASSWORD", None)
                    lab = client.get("/v1/pc/lab")
                    self.assertEqual(lab.status_code, 200)
                    self.assertIn("filesOnDisk", lab.json().get("lab") or {})
        finally:
            pcs.SOFTWARE = prev

    def test_hub_lists_pc_software(self) -> None:
        from control_plane.app import app

        with TestClient(app) as client:
            info = client.get("/v1/pc/software")
            self.assertEqual(info.status_code, 200)
            body = info.json()
            self.assertTrue(body.get("oneClick"))
            self.assertEqual(body.get("launcher"), "MO-PHAN-MEM-PC.bat")
            ids = {item["id"] for item in body.get("jobs") or []}
            self.assertIn("watch", ids)
            health = client.get("/health")
            self.assertEqual(health.json().get("softwareVersion"), read_version())
            desk = client.get("/")
            self.assertIn("Cập nhật phiên bản mới nhất", desk.text)
            self.assertIn("MO-PHAN-MEM-PC.bat", desk.text)
            self.assertIn("pcUpdateBtn", desk.text)
            self.assertIn("pcDownloadBtn", desk.text)
            self.assertIn("pcZipLink", desk.text)
            self.assertIn("pcExeLink", desk.text)
            self.assertIn("/tai/pc.zip", desk.text)
            self.assertIn("/tai/pc.exe", desk.text)
            self.assertEqual(body.get("downloadPath"), "/tai/pc.zip")
            self.assertEqual(body.get("downloadExe"), "/tai/pc.exe")
            self.assertTrue(body.get("autoDownload"))
            self.assertEqual(health.json().get("pcDownload"), "/tai/pc.zip")
            self.assertEqual(health.json().get("pcDownloadExe"), "/tai/pc.exe")
            self.assertIn("ghiam-phan-mem-pc.zip", body.get("githubZip") or "")
            self.assertIn("ghiam-phan-mem-pc-setup.exe", body.get("githubExe") or "")
            self.assertIn("14.225.198.188:8088/tai/pc.zip", body.get("hubZip") or "")
            self.assertIn("14.225.198.188:8088/tai/pc.exe", body.get("hubExe") or "")


if __name__ == "__main__":
    unittest.main()
