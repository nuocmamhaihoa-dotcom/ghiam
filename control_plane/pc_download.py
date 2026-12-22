"""Phục vụ bộ cài Windows từ dist/ — gắn được vào hub cũ, không kéo desk/PC lab."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = Path(__file__).resolve().parent / "static"
DIST_DIR = ROOT / "dist"
EXE_NAME = "ghiam-phan-mem-pc-setup.exe"
ZIP_NAME = "ghiam-phan-mem-pc.zip"

router = APIRouter()


def _version() -> str:
    path = ROOT / "VERSION"
    if not path.is_file():
        return "0.6.12"
    first = path.read_text(encoding="utf-8").splitlines()
    return (first[0] if first else "").strip() or "0.6.12"


def _send(path: Path, filename: str, media_type: str) -> FileResponse:
    try:
        resolved = path.resolve()
    except OSError as exc:
        raise HTTPException(status_code=404, detail="file missing") from exc
    if not resolved.is_file() or resolved.stat().st_size < 1000:
        raise HTTPException(status_code=404, detail="file missing")
    return FileResponse(
        resolved,
        media_type=media_type,
        filename=filename,
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/tai/pc.exe")
@router.get("/tai/cai-dat-pc.exe")
def pc_installer() -> FileResponse:
    version = _version()
    return _send(
        DIST_DIR / EXE_NAME,
        f"ghiam-phan-mem-pc-setup-{version}.exe",
        "application/vnd.microsoft.portable-executable",
    )


@router.get("/tai/pc.zip")
@router.get("/tai/phan-mem-pc.zip")
def pc_zip() -> FileResponse:
    version = _version()
    return _send(
        DIST_DIR / ZIP_NAME,
        f"ghiam-phan-mem-pc-{version}.zip",
        "application/zip",
    )


@router.get("/tai-pc")
def pc_download_page() -> HTMLResponse:
    path = STATIC_DIR / "tai-pc.html"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="page missing")
    return HTMLResponse(path.read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache"})


@router.get("/v1/pc/software")
def software_info() -> dict:
    """Phiên bản + dung lượng cho trang /tai-pc. Không kéo desk/PC lab."""
    version = _version()
    exe = DIST_DIR / EXE_NAME
    zip_path = DIST_DIR / ZIP_NAME
    exe_bytes = exe.stat().st_size if exe.is_file() else 0
    zip_bytes = zip_path.stat().st_size if zip_path.is_file() else 0
    return {
        "version": version,
        "download": "/tai/pc.zip",
        "downloadExe": "/tai/pc.exe",
        "installer": {
            "name": f"ghiam-phan-mem-pc-setup-{version}.exe",
            "bytes": exe_bytes,
        },
        "package": {
            "name": f"ghiam-phan-mem-pc-{version}.zip",
            "bytes": zip_bytes,
        },
    }
