"""Gói zip phần mềm PC: link tải công khai, đủ file chạy, không secret."""

from __future__ import annotations

import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

os.environ.setdefault("PC_SOFTWARE_AUTOSTART", "0")
os.environ.setdefault("PC_SOFTWARE_OPEN_BROWSER", "0")
if "CONTROL_DATA_DIR" not in os.environ:
    _TMP = tempfile.mkdtemp(prefix="pc-package-")
    os.environ["CONTROL_DATA_DIR"] = _TMP
    os.environ.setdefault("CONTROL_DB", str(Path(_TMP) / "server.db"))
    os.environ.setdefault("CONTROL_PROXIES_FILE", str(Path(_TMP) / "proxies.txt"))
    os.environ.setdefault("CONTROL_PACKAGES_DIR", str(Path(_TMP) / "packages"))
    Path(_TMP, "proxies.txt").write_text("", encoding="utf-8")

from fastapi.testclient import TestClient  # noqa: E402

from control_plane.app import app  # noqa: E402
from control_plane.delivery import (  # noqa: E402
    GITHUB_PC_EXE,
    PC_EXE_NAME,
    PC_EXE_PATH,
    PC_INNER,
    PC_NAME,
    PC_PAGE,
    PC_PATH,
    PC_PATH_VI,
    ensure_pc_installer,
    ensure_pc_package,
    list_pc_package_files,
    pc_download_filename,
    pc_setup_filename,
)
from control_plane.pc_software import apply_zip_update, read_version  # noqa: E402
from control_plane.settings import ROOT, settings  # noqa: E402


class PcPackageTests(unittest.TestCase):
    def test_package_lists_launcher_and_skips_secrets(self) -> None:
        names = {rel for rel, _path in list_pc_package_files(ROOT)}
        self.assertIn("MO-PHAN-MEM-PC.bat", names)
        self.assertIn("MO-PHAN-MEM-PC.vbs", names)
        self.assertIn("control_plane/pc_app.py", names)
        self.assertIn("control_plane/static/pc.html", names)
        self.assertIn("pc_agent/windows/Start-CallDesk.ps1", names)
        self.assertIn("pc_agent/windows/probe_imports.py", names)
        self.assertIn("pc-call-lab.example.json", names)
        self.assertIn("requirements-pc.txt", names)
        self.assertNotIn("pc-call-lab.json", names)
        self.assertNotIn(".env", names)
        self.assertFalse(any("FbPollerAgent.ps1" in name for name in names))
        self.assertFalse(any("__pycache__" in name for name in names))
        self.assertFalse(any(name.endswith(".db") for name in names))
        self.assertFalse(any(name.split("/")[0] == "dist" for name in names))
        self.assertFalse(any(name.split("/")[0] == "installer" for name in names))
        self.assertFalse(any(name.split("/")[0] == "runtime" for name in names))

    def test_public_pc_zip_download(self) -> None:
        version = read_version()
        with TestClient(app) as client:
            health = client.get("/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json().get("pcDownload"), PC_PATH)
            self.assertEqual(health.json().get("pcDownloadExe"), PC_EXE_PATH)
            self.assertEqual(health.json().get("pcDownloadPage"), PC_PAGE)

            info = client.get("/v1/pc/software")
            self.assertEqual(info.status_code, 200, info.text)
            body = info.json()
            self.assertEqual(body.get("downloadPath"), PC_PATH)
            self.assertEqual(body.get("downloadPathVi"), PC_PATH_VI)
            self.assertEqual(body.get("downloadPage"), PC_PAGE)
            self.assertEqual(body.get("downloadExe"), PC_EXE_PATH)
            self.assertEqual(body.get("githubExe"), GITHUB_PC_EXE)
            self.assertEqual(body.get("launcher"), "MO-PHAN-MEM-PC.bat")
            package = body.get("package") or {}
            self.assertEqual(package.get("path"), PC_PATH)
            self.assertEqual(package.get("name"), pc_download_filename(version))
            self.assertGreater(int(package.get("bytes") or 0), 1000)
            self.assertEqual(len(package.get("sha256") or ""), 64)

            page = client.get("/tai-pc")
            self.assertEqual(page.status_code, 200, page.text)
            self.assertIn("Tải bộ cài Windows (.exe)", page.text)
            self.assertIn("/tai/pc.exe", page.text)
            self.assertIn("/tai/pc.zip", page.text)
            self.assertIn("ghiam-phan-mem-pc-setup.exe", page.text)
            self.assertIn("github.com/nuocmamhaihoa-dotcom/ghiam/blob/", page.text)
            self.assertIn("mũi tên tải", page.text)
            self.assertIn("bộ cài", page.text.lower())

            tai = client.get("/tai")
            self.assertEqual(tai.status_code, 200)
            self.assertIn('href="/tai/pc.exe"', tai.text)
            self.assertIn('href="/tai/pc.zip"', tai.text)
            self.assertIn("Tải bộ cài Windows (.exe)", tai.text)

            desk = client.get("/")
            self.assertEqual(desk.status_code, 200)
            self.assertIn('href="/tai/pc.exe"', desk.text)
            self.assertIn('href="/tai/pc.zip"', desk.text)
            self.assertIn("pcZipLink", desk.text)
            self.assertIn("pcExeLink", desk.text)
            self.assertIn("/tai-pc", desk.text)

            downloaded = client.get(PC_PATH)
            self.assertEqual(downloaded.status_code, 200)
            self.assertEqual(downloaded.headers["cache-control"], "no-cache")
            self.assertTrue(downloaded.content.startswith(b"PK"))
            self.assertIn(pc_download_filename(version), downloaded.headers.get("content-disposition", ""))
            with zipfile.ZipFile(io.BytesIO(downloaded.content)) as archive:
                names = archive.namelist()
                self.assertIn(f"{PC_INNER}/HUONG-DAN.txt", names)
                self.assertIn(f"{PC_INNER}/MO-PHAN-MEM-PC.bat", names)
                self.assertIn(f"{PC_INNER}/MO-PHAN-MEM-PC.vbs", names)
                self.assertIn(f"{PC_INNER}/control_plane/pc_app.py", names)
                self.assertIn(f"{PC_INNER}/control_plane/static/pc.html", names)
                self.assertIn(f"{PC_INNER}/pc_agent/windows/Start-CallDesk.ps1", names)
                launcher = archive.read(f"{PC_INNER}/pc_agent/windows/Start-CallDesk.ps1")
                self.assertTrue(launcher.startswith(b"\xef\xbb\xbf"))
                launcher_body = launcher[3:]
                self.assertTrue(all(byte < 128 for byte in launcher_body))
                self.assertNotIn("—".encode("utf-8"), launcher)
                self.assertNotIn(b"$Args", launcher)
                self.assertIn(b"CreateNoWindow", launcher)
                self.assertIn(b"--app=", launcher)
                self.assertIn(b"probe_imports.py", launcher)
                self.assertIn(b"Quote-Arg", launcher)
                self.assertNotIn(b'Start-Process -FilePath $File -ArgumentList $ArgumentList', launcher)
                self.assertIn(f"{PC_INNER}/pc-call-lab.example.json", names)
                joined = " ".join(names)
                self.assertNotIn("server.env", joined)
                self.assertNotIn(".db", joined)
                self.assertNotIn("pc-call-lab.json", joined.replace("pc-call-lab.example.json", ""))
                self.assertNotIn("FbPollerAgent.ps1", joined)
                guide = archive.read(f"{PC_INNER}/HUONG-DAN.txt").decode("utf-8")
                self.assertIn("/tai/pc.exe", guide)
                self.assertIn("/tai/pc.zip", guide)
                self.assertIn("MO-PHAN-MEM-PC.bat", guide)
                self.assertIn("không chứa mật khẩu", guide)
                self.assertIn("github.com/nuocmamhaihoa-dotcom/ghiam/blob/", guide)
                self.assertIn("mũi tên", guide)
                self.assertIn("ghiam-phan-mem-pc-setup.exe", guide)
                self.assertIn("14.225.198.188:8088/tai/pc.exe", guide)
                self.assertIn("14.225.198.188:8088/tai/pc.zip", guide)

            alias = client.get(PC_PATH_VI)
            self.assertEqual(alias.status_code, 200)
            self.assertTrue(alias.content.startswith(b"PK"))
            self.assertEqual(len(alias.content), len(downloaded.content))

            delivery = client.get("/v1/delivery")
            self.assertEqual(delivery.status_code, 200)
            pc = delivery.json().get("pcSoftware") or {}
            self.assertEqual(pc.get("path"), PC_PATH)
            self.assertEqual(pc.get("page"), PC_PAGE)
            self.assertEqual(pc.get("exePath"), PC_EXE_PATH)
            self.assertEqual(pc.get("githubExe"), GITHUB_PC_EXE)

            installer = ensure_pc_installer(ROOT, settings.data_dir)
            exe_res = client.get(PC_EXE_PATH)
            if installer is not None and installer.is_file():
                self.assertEqual(exe_res.status_code, 200)
                self.assertTrue(exe_res.content.startswith(b"MZ"))
                self.assertIn(
                    pc_setup_filename(version),
                    exe_res.headers.get("content-disposition", ""),
                )
                alias_exe = client.get("/tai/cai-dat-pc.exe")
                self.assertEqual(alias_exe.status_code, 200)
                self.assertTrue(alias_exe.content.startswith(b"MZ"))
                setup_info = body.get("installer") or {}
                self.assertEqual(setup_info.get("name"), pc_setup_filename(version))
                self.assertGreater(int(setup_info.get("bytes") or 0), 1000)
            else:
                self.assertEqual(exe_res.status_code, 404)

        pkg = ensure_pc_package(ROOT, settings.data_dir)
        self.assertEqual(pkg.name, PC_NAME)
        self.assertTrue(pkg.is_file())
        dist_exe = ROOT / "dist" / PC_EXE_NAME
        if dist_exe.is_file():
            copied = ensure_pc_installer(ROOT, settings.data_dir)
            self.assertIsNotNone(copied)
            self.assertTrue(copied.is_file())
            self.assertTrue(copied.read_bytes()[:2] == b"MZ")

    def test_zip_update_from_pc_package(self) -> None:
        pkg = ensure_pc_package(ROOT, settings.data_dir)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "app"
            root.mkdir()
            (root / "VERSION").write_text("0.0.1\n", encoding="utf-8")
            (root / "pc-call-lab.json").write_text('{"hubUrl":"keep-me"}\n', encoding="utf-8")
            (root / "data").mkdir()
            (root / "data" / "keep.txt").write_text("local\n", encoding="utf-8")
            done = apply_zip_update(root, pkg)
            self.assertTrue(done.get("ok"), done)
            self.assertEqual(read_version(root), read_version())
            self.assertTrue((root / "MO-PHAN-MEM-PC.bat").is_file())
            self.assertTrue((root / "control_plane" / "pc_app.py").is_file())
            self.assertEqual((root / "data" / "keep.txt").read_text(encoding="utf-8"), "local\n")
            saved = (root / "pc-call-lab.json").read_text(encoding="utf-8")
            self.assertIn("keep-me", saved)


if __name__ == "__main__":
    unittest.main()
