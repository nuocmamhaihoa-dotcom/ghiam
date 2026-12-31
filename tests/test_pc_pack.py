"""Đóng gói bộ cài Windows khớp tên file máy chủ đang phát, không nhét zip lên trang."""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from control_plane import pc_pack
from control_plane.pc_reader import OPEN_SCRIPT, PC_TOOL_FILES, launcher_text


class PackSourceTests(unittest.TestCase):
    def test_every_hub_tool_has_a_source(self) -> None:
        sources = pc_pack.tool_sources()
        self.assertEqual(set(sources), set(PC_TOOL_FILES))
        self.assertTrue(sources["python.zip"].startswith("https://www.python.org/ftp/python/3.12.7/"))
        self.assertIn("python-3.12.7-embed-amd64.zip", sources["python.zip"])
        self.assertEqual(sources["ffmpeg.zip"], "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip")
        self.assertIn("tesseract-ocr-w64-setup-5.4.0.20240606.exe", sources["tesseract.exe"])
        self.assertEqual(sources["tesseract.zip"], sources["tesseract.exe"])
        self.assertEqual(sources["crt.zip"], "https://aka.ms/vs/17/release/vc_redist.x64.exe")
        self.assertIn("pip-download", sources["wheels.zip"])
        self.assertIn("torch-cpu", sources["runtime.zip"])

    def test_page_and_installer_still_use_one_bat_from_the_hub(self) -> None:
        page = (Path(__file__).resolve().parents[1] / "control_plane" / "static" / "video.html").read_text(
            encoding="utf-8"
        )
        self.assertIn("ghiam-pc.bat", page)
        self.assertIn("/tai/ghiam-pc.bat", page)
        self.assertNotIn("ghiam-pc.zip", page)
        self.assertIn("python -m control_plane.pc_pack", page)
        self.assertIn("Nhiều PC có thể mở cùng lúc", page)
        self.assertNotIn("python.org", OPEN_SCRIPT.read_text(encoding="utf-8"))
        self.assertNotIn("gyan.dev", OPEN_SCRIPT.read_text(encoding="utf-8"))
        opened = launcher_text("http://203.0.113.10:8088", "abc12345tokenvalue")
        self.assertIn("/v1/pc/open.ps1", opened)
        self.assertNotIn("python.org", opened)

    def test_install_hub_runs_the_packer(self) -> None:
        root = Path(__file__).resolve().parents[1]
        script = (root / "deploy" / "vps" / "install-hub.sh").read_text(encoding="utf-8")
        self.assertIn("p7zip-full", script)
        self.assertIn("python -m control_plane.pc_pack", script)

    def test_vps_sync_keeps_live_data(self) -> None:
        script = (Path(__file__).resolve().parents[1] / "deploy" / "vps" / "sync-now.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn("exclude 'control_data/'", script)
        self.assertIn("codeload.github.com", script)
        self.assertIn("cursor/download-full-warehouse-ed01", script)
        self.assertIn("SSH_PUBKEY", script)
        self.assertIn('cd "$APP_DIR"', script)
        self.assertIn("systemctl restart fb-poller-hub fb-poller-video", script)
        self.assertNotIn("uninstall-hub", script)


class UniqueWheelTests(unittest.TestCase):
    def test_keeps_one_wheel_per_package(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "numpy-2.5.4-cp312-cp312-win_amd64.whl").write_bytes(b"old")
            (folder / "numpy-2.5.5-cp312-cp312-win_amd64.whl").write_bytes(b"new")
            (folder / "torch-2.11.0+cpu-cp312-cp312-win_amd64.whl").write_bytes(b"torch")
            names = [path.name for path in pc_pack._unique_wheels(folder)]
            self.assertEqual(
                names,
                [
                    "numpy-2.5.5-cp312-cp312-win_amd64.whl",
                    "torch-2.11.0+cpu-cp312-cp312-win_amd64.whl",
                ],
            )


class HarvestCrtTests(unittest.TestCase):
    def test_harvests_wix_amd64_suffix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            nested = folder / "n2" / "a12"
            nested.mkdir(parents=True)
            (nested / "msvcp140.dll_amd64").write_bytes(b"ms")
            (nested / "vcruntime140.dll_amd64").write_bytes(b"vr")
            (nested / "vcruntime140_1.dll_amd64").write_bytes(b"vr1")
            found = pc_pack.harvest_crt(folder)
            self.assertEqual(set(found), {"msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"})
            self.assertTrue(found["msvcp140.dll"].name.endswith("_amd64"))


class PackRunTests(unittest.TestCase):
    def test_status_lists_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            present = pc_pack.tools_status(folder)
            self.assertEqual(set(present), set(PC_TOOL_FILES))
            self.assertFalse(any(present.values()))
            code = pc_pack.main(["--dir", str(folder), "--status"])
            self.assertEqual(code, 1)

    def test_pack_writes_every_tool_from_fetched_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "pc-tools"
            python_zip = Path(tmp) / "py.zip"
            with zipfile.ZipFile(python_zip, "w") as archive:
                archive.writestr("python.exe", b"py")
            ffmpeg_zip = Path(tmp) / "ff.zip"
            with zipfile.ZipFile(ffmpeg_zip, "w") as archive:
                archive.writestr("bin/ffmpeg.exe", b"ff")
            pip_py = Path(tmp) / "get-pip.py"
            pip_py.write_text("print(1)\n", encoding="utf-8")
            setup = Path(tmp) / "tess.exe"
            setup.write_bytes(b"nsis")
            redist = Path(tmp) / "vc.exe"
            redist.write_bytes(b"redist")

            def fake_fetch(url: str, path: Path, timeout: int = 600) -> None:
                del timeout
                if "python-3.12.7" in url:
                    path.write_bytes(python_zip.read_bytes())
                elif "get-pip" in url:
                    path.write_bytes(pip_py.read_bytes())
                elif "ffmpeg" in url:
                    path.write_bytes(ffmpeg_zip.read_bytes())
                elif "tesseract-ocr-w64" in url:
                    path.write_bytes(setup.read_bytes())
                elif "vc_redist" in url or "aka.ms" in url:
                    path.write_bytes(redist.read_bytes())
                else:
                    raise AssertionError(url)

            def fake_extract(archive: Path, extracted: Path) -> None:
                extracted.mkdir(parents=True, exist_ok=True)
                if archive.name == PC_TOOL_FILES["tesseract.exe"] or archive.read_bytes() == b"nsis":
                    (extracted / "tesseract.exe").write_bytes(b"tess")
                    (extracted / "libpng.dll").write_bytes(b"dll")
                    return
                (extracted / "msvcp140.dll").write_bytes(b"crt")
                (extracted / "vcruntime140.dll").write_bytes(b"crt")
                (extracted / "vcruntime140_1.dll").write_bytes(b"crt")

            def fake_pip(packages: tuple[str, ...], folder: Path, extra: list[str] | None = None) -> None:
                folder.mkdir(parents=True, exist_ok=True)
                extra = extra or []
                if "--index-url" in extra:
                    (folder / "torch-2.5.1+cpu-cp312-cp312-win_amd64.whl").write_bytes(b"torch")
                    (folder / "torchvision-0.20.1+cpu-cp312-cp312-win_amd64.whl").write_bytes(b"vision")
                    return
                if packages == pc_pack.WHEEL_PACKAGES:
                    (folder / "pip-24.0-py3-none-any.whl").write_bytes(b"pip")
                    (folder / "pillow-10.4.0-cp312-cp312-win_amd64.whl").write_bytes(b"pil")
                    (folder / "numpy-2.0.0-cp312-cp312-win_amd64.whl").write_bytes(b"np")
                    return
                self.assertIn("vietocr", packages)
                self.assertIn("--no-deps", extra or [])
                (folder / "vietocr-0.3.0-py3-none-any.whl").write_bytes(b"viet")
                (folder / "einops-0.8.0-py3-none-any.whl").write_bytes(b"ein")

            with (
                patch.object(pc_pack, "_fetch", fake_fetch),
                patch.object(pc_pack, "_extract_archive", fake_extract),
                patch.object(pc_pack, "_pip_download", fake_pip),
            ):
                written = pc_pack.pack_tools(dest)
            self.assertEqual(set(written), set(PC_TOOL_FILES))
            for path in written.values():
                self.assertTrue(path.is_file())
                self.assertGreater(path.stat().st_size, 0)
            with zipfile.ZipFile(written["wheels.zip"]) as archive:
                names = archive.namelist()
            self.assertTrue(any(name.startswith("pip-") and name.endswith(".whl") for name in names))
            self.assertTrue(any(name.startswith("pillow-") for name in names))
            with zipfile.ZipFile(written["tesseract.zip"]) as archive:
                self.assertIn("tesseract.exe", archive.namelist())
            with zipfile.ZipFile(written["crt.zip"]) as archive:
                self.assertIn("msvcp140.dll", archive.namelist())
            with zipfile.ZipFile(written["runtime.zip"]) as archive:
                self.assertTrue(any(name.startswith("torch-") for name in archive.namelist()))
            present = pc_pack.tools_status(dest)
            self.assertTrue(all(present.values()))
            code = pc_pack.main(["--dir", str(dest), "--status"])
            self.assertEqual(code, 0)

    def test_skip_runtime_leaves_torch_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)

            def fake_fetch(url: str, path: Path, timeout: int = 600) -> None:
                del url, timeout
                path.write_bytes(b"file")

            def fake_extract(archive: Path, extracted: Path) -> None:
                del archive
                extracted.mkdir(parents=True, exist_ok=True)
                (extracted / "tesseract.exe").write_bytes(b"tess")
                (extracted / "msvcp140.dll").write_bytes(b"a")
                (extracted / "vcruntime140.dll").write_bytes(b"b")
                (extracted / "vcruntime140_1.dll").write_bytes(b"c")

            def fake_pip(packages: tuple[str, ...], folder: Path, extra: list[str] | None = None) -> None:
                del extra
                folder.mkdir(parents=True, exist_ok=True)
                (folder / f"{packages[0]}-1.0-py3-none-any.whl").write_bytes(b"whl")
                if packages == pc_pack.WHEEL_PACKAGES:
                    (folder / "pip-24.0-py3-none-any.whl").write_bytes(b"pip")
                    (folder / "pillow-1.0-py3-none-any.whl").write_bytes(b"pil")
                    (folder / "numpy-1.0-py3-none-any.whl").write_bytes(b"np")

            with (
                patch.object(pc_pack, "_fetch", fake_fetch),
                patch.object(pc_pack, "_extract_archive", fake_extract),
                patch.object(pc_pack, "_pip_download", fake_pip),
            ):
                written = pc_pack.pack_tools(dest, skip_runtime=True)
            self.assertNotIn("runtime.zip", written)
            self.assertFalse((dest / PC_TOOL_FILES["runtime.zip"]).exists())


if __name__ == "__main__":
    unittest.main()
