#!/usr/bin/env python3
"""Đóng gói bộ cài Windows (.exe) từ mã nguồn PC. Chạy trên Linux với NSIS."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from control_plane.delivery import (  # noqa: E402
    PC_NAME,
    ensure_pc_package,
    list_pc_package_files,
    pc_download_filename,
    pc_setup_filename,
)
from control_plane.pc_software import read_version  # noqa: E402

PYTHON_EMBED_URL = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"
FFMPEG_WIN_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
WIN_PACKAGES = (
    "fastapi",
    "uvicorn",
    "httpx",
    "pydantic",
    "python-dotenv",
    "numpy",
    "pip",
    "setuptools",
    "wheel",
)
PTH_TEXT = """python312.zip
.
Lib\\site-packages
..\\..
import site
"""


def _run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, check=True, text=True, **kwargs)


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size > 1000:
        return
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url, timeout=120) as resp, tmp.open("wb") as out:
        shutil.copyfileobj(resp, out)
    tmp.replace(dest)


def _stage_app(staging: Path, hub_url: str) -> None:
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    for rel, path in list_pc_package_files(ROOT):
        dest = staging / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
    ps1 = staging / "pc_agent" / "windows" / "Start-CallDesk.ps1"
    if ps1.is_file():
        text = ps1.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\n", "\r\n")
        ps1.write_bytes(b"\xef\xbb\xbf" + text.encode("ascii"))
    guide = ROOT / "dist" / "HUONG-DAN-TAI.txt"
    if guide.is_file():
        shutil.copy2(guide, staging / "HUONG-DAN.txt")
    example = staging / "pc-call-lab.example.json"
    if example.is_file():
        data = json.loads(example.read_text(encoding="utf-8"))
        if hub_url:
            data["hubUrl"] = hub_url
        example.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _extract_wheel(wheel: Path, site: Path) -> None:
    site.mkdir(parents=True, exist_ok=True)
    root = site.resolve()
    with zipfile.ZipFile(wheel) as archive:
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            if not name or name.endswith("/"):
                continue
            parts = name.split("/")
            if parts[0].endswith(".data") and len(parts) >= 3 and parts[1] in {"purelib", "platlib"}:
                rel = "/".join(parts[2:])
            elif parts[0].endswith(".data"):
                continue
            else:
                rel = name
            dest = (site / rel).resolve()
            if root not in dest.parents and dest != root:
                raise SystemExit(f"Wheel path khong an toan: {wheel.name} {name}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(archive.read(info))


def _preinstall_wheels(staging: Path) -> None:
    wheels = staging / "runtime" / "wheels"
    site = staging / "runtime" / "python" / "Lib" / "site-packages"
    found = sorted(wheels.glob("*.whl"))
    if not found:
        raise SystemExit("Thieu wheel Windows de cai san thu vien")
    for wheel in found:
        _extract_wheel(wheel, site)
    for name in ("fastapi", "uvicorn", "numpy", "pydantic", "httpx"):
        if not (site / name).exists():
            raise SystemExit(f"Chua cai san {name} vao Python di kem")
    (site / ".ghiam-ready").write_text("ok\n", encoding="utf-8")
    shutil.rmtree(wheels)


def _stage_python(staging: Path, cache: Path) -> None:
    embed_zip = cache / "python-3.12.10-embed-amd64.zip"
    _download(PYTHON_EMBED_URL, embed_zip)
    runtime = staging / "runtime"
    py_dir = runtime / "python"
    py_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(embed_zip) as archive:
        archive.extractall(py_dir)
    (py_dir / "python312._pth").write_text(PTH_TEXT, encoding="utf-8")
    (py_dir / "Lib" / "site-packages").mkdir(parents=True, exist_ok=True)
    _download(GET_PIP_URL, runtime / "get-pip.py")
    wheels = runtime / "wheels"
    wheels.mkdir(parents=True, exist_ok=True)
    probe = Path("/tmp/ghiam-wheels-probe")
    if probe.is_dir():
        for wheel in probe.glob("*.whl"):
            dest = wheels / wheel.name
            if not dest.is_file():
                shutil.copy2(wheel, dest)
    pip = ROOT / ".venv" / "bin" / "pip"
    if not pip.is_file():
        pip = Path(shutil.which("pip") or "pip")
    _run(
        [
            str(pip),
            "download",
            "--dest",
            str(wheels),
            "--platform",
            "win_amd64",
            "--python-version",
            "312",
            "--implementation",
            "cp",
            "--abi",
            "cp312",
            "--only-binary=:all:",
            *WIN_PACKAGES,
        ]
    )


def _stage_ffmpeg(staging: Path, cache: Path) -> None:
    archive = cache / "ffmpeg-release-essentials.zip"
    _download(FFMPEG_WIN_URL, archive)
    extract = cache / "ffmpeg-extract"
    if extract.exists():
        shutil.rmtree(extract)
    extract.mkdir(parents=True)
    with zipfile.ZipFile(archive) as zipped:
        zipped.extractall(extract)
    found = next(extract.rglob("ffmpeg.exe"), None)
    probe = next(extract.rglob("ffprobe.exe"), None)
    if found is None or probe is None:
        raise SystemExit("Gói ffmpeg Windows thiếu ffmpeg.exe hoặc ffprobe.exe")
    dest = staging / "runtime" / "ffmpeg" / "bin"
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(found, dest / "ffmpeg.exe")
    shutil.copy2(probe, dest / "ffprobe.exe")


def build(out_dir: Path, hub_url: str, cache: Path) -> Path:
    version = read_version()
    staging = cache / "staging"
    _stage_app(staging, hub_url)
    _stage_python(staging, cache)
    _preinstall_wheels(staging)
    _stage_ffmpeg(staging, cache)
    out_dir.mkdir(parents=True, exist_ok=True)
    versioned = (out_dir / pc_setup_filename(version)).resolve()
    stable = (out_dir / "ghiam-phan-mem-pc-setup.exe").resolve()
    nsi = ROOT / "installer" / "ghiam-pc.nsi"
    _run(
        [
            "makensis",
            "-V2",
            f"-DSTAGING={staging.resolve()}",
            f"-DOUTFILE={versioned}",
            f"-DVERSION={version}",
            str(nsi),
        ]
    )
    if not versioned.is_file() or versioned.read_bytes()[:2] != b"MZ":
        raise SystemExit(f"NSIS không tạo được EXE: {versioned}")
    shutil.copy2(versioned, stable)
    data_dir = Path("/tmp/ghiam-installer-data")
    data_dir.mkdir(parents=True, exist_ok=True)
    pkg = ensure_pc_package(ROOT, data_dir)
    if pkg.is_file():
        shutil.copy2(pkg, out_dir / pc_download_filename(version))
        shutil.copy2(pkg, out_dir / PC_NAME)
    return versioned


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Windows setup EXE")
    parser.add_argument("--out", default=str(ROOT / "dist"))
    parser.add_argument("--hub-url", default="http://14.225.198.188:8088")
    parser.add_argument("--cache", default="/tmp/ghiam-installer-cache")
    args = parser.parse_args()
    path = build(Path(args.out), args.hub_url, Path(args.cache))
    print(path)
    print(path.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
