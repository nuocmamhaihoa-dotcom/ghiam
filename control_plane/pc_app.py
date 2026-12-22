"""Phần mềm PC một cửa: mở là tự chạy, có nút cập nhật bản mới nhất."""

from __future__ import annotations

import os
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
import webbrowser
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field

from control_plane import pc_software as pc_soft
from control_plane.call_close import AUDIO_SUFFIXES
from control_plane.customers import collapse
from control_plane.pc_software import (
    check_update,
    ensure_config,
    load_local_env,
    read_version,
    save_connect_settings,
    software_jobs,
)
from control_plane.pc_call_rebuild import method_catalog, rebuild_call
from control_plane.pc_file_research import recreate_from_recordings, research_payload
from control_plane.pc_voice_lab import probe_pc

STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_PORT = 8103


def engine() -> pc_soft.PcSoftware:
    return pc_soft.SOFTWARE


def _autostart() -> bool:
    return os.environ.get("PC_SOFTWARE_AUTOSTART", "1") != "0"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    soft = engine()
    if _autostart():
        soft.boot(apply_updates=True, open_browser=os.environ.get("PC_SOFTWARE_OPEN_BROWSER") != "0")
        if not soft.restart_needed:
            soft.start_background()
    yield
    soft.stop_watch()


app = FastAPI(
    title="Phần mềm PC ghi âm — chốt đơn",
    version=read_version(),
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class UpdateBody(BaseModel):
    force: bool = Field(default=True)


class RecreateBody(BaseModel):
    text: str = ""
    fileName: str = ""


class RebuildBody(BaseModel):
    fileName: str = ""
    mode: str = "cuoc_goi"


class ConnectBody(BaseModel):
    hubUrl: str = ""
    hubToken: str = ""
    ityUsername: str = ""
    ityPassword: str = ""
    ityUsername2: str = ""
    ityPassword2: str = ""


@app.get("/", response_class=HTMLResponse)
def home() -> HTMLResponse:
    path = STATIC_DIR / "pc.html"
    if not path.is_file():
        return HTMLResponse("<p>Thiếu giao diện phần mềm PC.</p>", status_code=500)
    return HTMLResponse(path.read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache"})


@app.get("/pc.html")
def pc_file() -> FileResponse:
    return FileResponse(STATIC_DIR / "pc.html")


@app.get("/v1/pc/status")
def status() -> dict[str, Any]:
    soft = engine()
    try:
        if not soft.cfg:
            soft.cfg = ensure_config(soft.root)
        if not soft.pc:
            soft.pc = probe_pc()
        soft.refresh_lab()
    except Exception:  # noqa: BLE001
        pass
    return soft.snapshot()


@app.get("/v1/pc/jobs")
def jobs() -> dict[str, Any]:
    return {"ok": True, "jobs": software_jobs(), "version": read_version()}


@app.get("/v1/pc/update-check")
def update_check() -> dict[str, Any]:
    soft = engine()
    cfg = soft.cfg or ensure_config(soft.root)
    token = collapse(cfg.get("hubToken") or os.environ.get("GHIAM_TOKEN") or os.environ.get("CONTROL_TOKEN") or "")
    hub_url = collapse(cfg.get("hubUrl") or os.environ.get("GHIAM_HUB_URL") or "")
    checked = check_update(soft.root, hub_url=hub_url, token=token)
    return {"ok": True, **checked}


@app.post("/v1/pc/update")
def update(body: UpdateBody | None = None) -> dict[str, Any]:
    payload = body or UpdateBody()
    applied = engine().update_now(force=payload.force)
    return {"ok": bool(applied.get("ok")), **applied}


@app.post("/v1/pc/run-now")
def run_now() -> dict[str, Any]:
    soft = engine()
    soft.start_background()
    started = soft.ingest_now(background=True)
    return {"ok": True, "download": started, "status": soft.snapshot()}


@app.post("/v1/pc/download-now")
def download_now() -> dict[str, Any]:
    started = engine().ingest_now(background=True)
    return {"ok": True, **started, "status": engine().snapshot()}


@app.post("/v1/pc/connect")
def connect_pc(body: ConnectBody) -> dict[str, Any]:
    """Lưu hubToken và tài khoản ITY trên máy. Không trả mật khẩu."""
    soft = engine()
    save_connect_settings(
        soft.root,
        hub_url=body.hubUrl,
        hub_token=body.hubToken,
        ity_username=body.ityUsername,
        ity_password=body.ityPassword,
        ity_username_2=body.ityUsername2,
        ity_password_2=body.ityPassword2,
    )
    soft.cfg = ensure_config(soft.root)
    hub_url = collapse(soft.cfg.get("hubUrl") or "")
    token = collapse(soft.cfg.get("hubToken") or os.environ.get("GHIAM_TOKEN") or os.environ.get("CONTROL_TOKEN") or "")
    if hub_url:
        soft.hub = pc_soft.connect_hub(hub_url, token)
        soft.set_job("hub", ok=bool(soft.hub.get("ok")), detail="đã nối hub" if soft.hub.get("ok") else str(soft.hub.get("reason") or "hub lỗi"))
    started = soft.ingest_now(background=True)
    return {"ok": True, "download": started, "status": soft.snapshot()}


def _recordings_dir(path: Path) -> Path:
    return path


def _output_dir() -> Path:
    soft = engine()
    cfg = soft.cfg or ensure_config(soft.root)
    return Path(str(cfg.get("_outputDir") or ""))


def _safe_child(folder: Path, name: str) -> Path:
    safe = Path(name).name
    if not safe or safe != name:
        raise HTTPException(status_code=404, detail="file missing")
    path = folder / safe
    try:
        root = folder.resolve()
        resolved = path.resolve()
    except OSError as exc:
        raise HTTPException(status_code=404, detail="file missing") from exc
    if not resolved.is_file() or not resolved.is_relative_to(root):
        raise HTTPException(status_code=404, detail="file missing")
    return resolved


@app.get("/v1/pc/files/{name}/research")
def file_research(name: str) -> dict[str, Any]:
    payload = research_payload(_output_dir(), name)
    if not payload.get("ok"):
        raise HTTPException(status_code=404, detail=str(payload.get("reason") or "chua_phan_tich"))
    return payload


@app.get("/v1/pc/voice/methods")
def voice_methods() -> dict[str, Any]:
    return {"ok": True, "methods": method_catalog()}


@app.post("/v1/pc/calls/rebuild")
def call_rebuild(body: RebuildBody) -> dict[str, Any]:
    soft = engine()
    cfg = soft.cfg or ensure_config(soft.root)
    recordings = Path(str(cfg.get("_recordingsDir") or ""))
    return rebuild_call(_recordings_dir(recordings), _output_dir(), body.fileName, collapse(body.mode) or "cuoc_goi")


@app.post("/v1/pc/voice/recreate")
def voice_recreate(body: RecreateBody) -> dict[str, Any]:
    soft = engine()
    cfg = soft.cfg or ensure_config(soft.root)
    recordings = Path(str(cfg.get("_recordingsDir") or ""))
    return recreate_from_recordings(
        _output_dir(),
        body.text,
        file_name=body.fileName,
        recordings_dir=recordings,
        cfg=cfg,
    )


@app.get("/v1/pc/voice/renders/{name}")
def voice_render_file(name: str) -> FileResponse:
    path = _safe_child(_output_dir() / "renders", name)
    return FileResponse(path, media_type="audio/wav", filename=path.name)


@app.get("/v1/pc/voice/clips/{name}")
def voice_clip_file(name: str) -> FileResponse:
    path = _safe_child(_output_dir() / "call-audio" / "voice", name)
    return FileResponse(path, media_type="audio/wav", filename=path.name)


@app.get("/v1/pc/audio/{name}")
def audio_file(name: str) -> FileResponse:
    """Nghe file ghi âm đã tải về ổ đĩa PC. Chỉ phục vụ file trong thư mục recordings."""
    soft = engine()
    cfg = soft.cfg or ensure_config(soft.root)
    folder = Path(str(cfg.get("_recordingsDir") or ""))
    safe = Path(name).name
    if not safe or safe != name:
        raise HTTPException(status_code=404, detail="file missing")
    path = folder / safe
    try:
        root = folder.resolve()
        resolved = path.resolve()
    except OSError as exc:
        raise HTTPException(status_code=404, detail="file missing") from exc
    if not resolved.is_file() or not resolved.is_relative_to(root):
        raise HTTPException(status_code=404, detail="file missing")
    if resolved.suffix.lower() not in AUDIO_SUFFIXES:
        raise HTTPException(status_code=404, detail="file missing")
    return FileResponse(resolved, filename=safe)


@app.get("/v1/pc/lab")
def lab() -> dict[str, Any]:
    soft = engine()
    try:
        if not soft.cfg:
            soft.cfg = ensure_config(soft.root)
        soft.refresh_lab()
    except Exception:  # noqa: BLE001
        pass
    snap = soft.snapshot()
    return {"ok": True, "lab": snap.get("lab") or {}, "download": snap.get("download") or {}}


@app.get("/v1/pc/log")
def log_text() -> PlainTextResponse:
    lines = engine().snapshot().get("log") or []
    return PlainTextResponse("\n".join(str(item) for item in lines))


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "software": "pc", "version": read_version()}


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.4)
    try:
        return sock.connect_ex((host, port)) == 0
    finally:
        sock.close()


def main() -> None:
    os.environ.setdefault("PC_SOFTWARE_AUTOSTART", "1")
    load_local_env()
    cfg = ensure_config()
    port = int(os.environ.get("GHIAM_PC_PORT") or cfg.get("pcPort") or DEFAULT_PORT)
    url = f"http://127.0.0.1:{port}/"
    if port_in_use(port):
        print(f"Phần mềm đã chạy tại {url} — mở lại cửa sổ trình duyệt.", file=sys.stderr)
        if os.environ.get("PC_SOFTWARE_OPEN_BROWSER") != "0":
            webbrowser.open(url)
        return
    print(f"Phần mềm PC ghi âm: {url}", file=sys.stderr)
    uvicorn.run(
        "control_plane.pc_app:app",
        host="127.0.0.1",
        port=port,
        workers=1,
        log_level="info",
        access_log=True,
    )


if __name__ == "__main__":
    main()
