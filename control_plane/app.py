"""
High-bandwidth LAN control plane — run on a PC server.

Features:
- Agent register / heartbeat (unlimited PCs)
- Serve update manifest + packages over LAN (prefer vs Internet)
- Bulk comment sync from scanner PCs
- GZip, large uploads, keep-alive friendly defaults
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware

from control_plane import db
from control_plane.delivery import DANHBA_NAME, PACKAGE_NAME, ensure_danhba_package, ensure_package
from control_plane.people import apply_novel, complete_rows
from control_plane.version import DANHBA_BUILD, IPHONE_BUILD
from control_plane.recordings import (
    blanks_of,
    default_title,
    events_to_steps,
    prepare_clip_steps,
    resolve_scenario,
    sanitize_events,
    sanitize_parts,
    sanitize_steps,
    script_lines,
    steps_to_events,
)
from control_plane.settings import ROOT, settings
from control_plane.video_api import BROKEN_CHUNK_DETAIL, prepare_upload_room, router as video_router
from control_plane.video_store import guard_disk, init_db as init_video_db
from control_plane.video_store import merge_close_results

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(
    title="fb-poller high-bandwidth control plane",
    version="1.3.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.include_router(video_router)
app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


_UPLOAD_PATHS = {"/v1/videos", "/v1/videos/chunks"}
# FastAPI và Starlette đổi câu này theo phiên bản. Cả hai đều là mảnh bị đứt hoặc đĩa không ghi được.
_BROKEN_BODY = {
    "There was an error parsing the body",
    "Invalid multipart data.",
}


class LimitUploadSizeMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        cl = request.headers.get("content-length")
        if cl and request.url.path == "/v1/videos/chunks" and int(cl) > 9 * 1024 * 1024:
            return JSONResponse({"detail": "Mảnh quá lớn."}, status_code=413)
        if cl and int(cl) > settings.max_upload_mb * 1024 * 1024:
            return JSONResponse({"detail": "upload too large"}, status_code=413)
        if request.method == "POST" and request.url.path in _UPLOAD_PATHS:
            incoming = int(cl) if cl and cl.isdigit() else 8 * 1024 * 1024
            try:
                detail = await run_in_threadpool(prepare_upload_room, incoming)
            except OSError:
                detail = "Ổ đĩa gần đầy. Đợi đọc xong video đang chờ rồi tải tiếp."
            if detail:
                return JSONResponse({"detail": detail}, status_code=507)
        return await call_next(request)


@app.exception_handler(StarletteHTTPException)
async def upload_body_error(request: Request, exc: StarletteHTTPException) -> Response:
    """Mảnh bị cắt giữa chừng không được tính là lỗi vĩnh viễn. Điện thoại gửi lại mảnh đó."""
    if (
        exc.status_code == 400
        and exc.detail in _BROKEN_BODY
        and request.method == "POST"
        and request.url.path in _UPLOAD_PATHS
    ):
        return JSONResponse({"detail": BROKEN_CHUNK_DETAIL}, status_code=503)
    return await http_exception_handler(request, exc)


app.add_middleware(LimitUploadSizeMiddleware)


def _raw_transfer(path: str) -> bool:
    """File đã nén hoặc video lớn. Nén thêm chỉ tốn CPU và không làm đường truyền nhanh hơn."""
    if path in {
        "/v1/pc/weights",
        "/v1/pc/reader.zip",
        "/v1/pc/tessdata.zip",
        "/v1/pc/tessdata-default.zip",
        "/v1/pc/open.ps1",
        "/v1/pc/connector.py",
        "/v1/pc/launcher.bat",
        "/tai/ghiam-pc.bat",
        "/ghiam-pc.bat",
    }:
        return True
    if path.startswith(("/v1/pc/package/", "/v1/pc/join/", "/v1/pc/tools/", "/v1/results/export/", "/v1/he-thong/", "/v1/phan-mem/", "/v1/backup/")):
        return True
    return path.startswith("/v1/pc/videos/") and path.endswith("/file")


class RawTransferMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        if _raw_transfer(request.url.path):
            request.scope["headers"] = [
                (key, value) for key, value in request.scope["headers"] if key.lower() != b"accept-encoding"
            ]
        return await call_next(request)


app.add_middleware(RawTransferMiddleware)


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


_ACTION_KINDS = {"note", "cli", "proxy_check", "proxy_upload", "package_upload", "input_replay"}


def _remember_hub(kind: str, summary: str, detail: str | None = None, actor: str = "me") -> None:
    """Persist an operator action. A journal failure must not break the action itself."""
    try:
        db.record_action(
            settings.db_path,
            at=utcnow(),
            actor=actor,
            source="hub",
            kind=kind,
            summary=summary,
            detail=detail,
        )
    except Exception:
        return


_GUARD_LOCK = threading.Lock()
_GUARD_STARTED = False


def _guard_disk_loop() -> None:
    """Dọn đĩa đều, kể cả khi không có điện thoại nào đang tải."""
    while True:
        try:
            guard_disk(settings.video_db_path, settings.video_dir, percent=settings.video_disk_percent)
        except Exception as exc:
            print(f"Chưa dọn được đĩa: {exc.__class__.__name__}", flush=True)
        time.sleep(30)


def _start_disk_guard() -> None:
    global _GUARD_STARTED
    with _GUARD_LOCK:
        if _GUARD_STARTED:
            return
        _GUARD_STARTED = True
        threading.Thread(target=_guard_disk_loop, name="guard-disk", daemon=True).start()


@app.on_event("startup")
async def _startup() -> None:
    settings.ensure_dirs()
    db.init_db(settings.db_path)
    init_video_db(settings.video_db_path)
    merge_close_results(settings.video_db_path)
    _start_disk_guard()
    # Import proxy list into DB immediately; live/die loop runs in background
    from control_plane.proxy_check import load_proxy_lines, start_background_checker

    lines = load_proxy_lines(settings.proxies_file)
    if lines:
        db.upsert_proxy_endpoints(settings.db_path, lines, "static")
        cd_copy = settings.data_dir / "proxies_static.txt"
        if not cd_copy.exists():
            cd_copy.write_text("\n".join(lines) + "\n", encoding="utf-8")
    start_background_checker()


def _auth(authorization: str | None) -> None:
    expected = settings.token or os.environ.get("CONTROL_TOKEN")
    if not expected:
        return
    if not authorization or authorization != f"Bearer {expected}":
        raise HTTPException(status_code=401, detail="unauthorized")


class RegisterBody(BaseModel):
    machine_id: str
    hostname: str | None = None
    agent_version: str | None = None
    poller_version: str | None = None
    os: str | None = None
    channel: str | None = None
    started_at: str | None = None
    link_speed_mbps: float | None = None
    ip: str | None = None


class HeartbeatBody(BaseModel):
    machine_id: str
    hostname: str | None = None
    agent_version: str | None = None
    poller_version: str | None = None
    poller_running: bool | None = None
    comments_local: int | None = None
    ts: str | None = None
    link_speed_mbps: float | None = None


class CommentItem(BaseModel):
    comment_id: str
    post_url: str | None = None
    post_id: str | int | None = None
    text: str | None = None
    author_name: str | None = None
    author_id: str | None = None
    created_time: str | None = None
    first_seen_at: str | None = None
    raw: dict[str, Any] | None = None


class SyncCommentsBody(BaseModel):
    machine_id: str
    comments: list[CommentItem] = Field(default_factory=list)


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "time": utcnow(),
        "mode": "vps-hub-high-bandwidth",
        "max_upload_mb": settings.max_upload_mb,
        "packages_dir": str(settings.packages_dir),
        "dashboard": "/",
        "iphoneBuild": IPHONE_BUILD,
        "danhbaBuild": DANHBA_BUILD,
        "danhba": "/danhba/",
        "delivery": "/tai",
        "pcSoftware": "/tai-pc",
        "pcDownload": "/tai/ghiam-pc.bat",
    }


def _page_password() -> str:
    return os.environ.get("PAGE_PASSWORD", "").strip()


def _session_value() -> str:
    password = _page_password()
    return hmac.new(
        (settings.token or "ghiam").encode("utf-8"),
        f"phien:{password}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _same_text(left: str, right: str) -> bool:
    if len(left) != len(right):
        return False
    return hmac.compare_digest(left, right)


def _page_open(request: Request) -> bool:
    if not _page_password():
        return True
    return _same_text(request.cookies.get("ghiam_phien", ""), _session_value())


def _login_page(wrong: bool = False) -> HTMLResponse:
    note = "<p class='warn'>Mật khẩu chưa đúng.</p>" if wrong else ""
    body = f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Đăng nhập</title>
  <style>
    body {{ margin: 0; font-family: system-ui, sans-serif; background: #f4f1ea; color: #1c1915; }}
    main {{ max-width: 22rem; margin: 12vh auto; padding: 1.4rem; background: #fff; border-radius: 12px; }}
    h1 {{ font-size: 1.25rem; margin: 0 0 0.8rem; }}
    label {{ display: block; margin: 0.7rem 0 0.25rem; }}
    input {{ width: 100%; box-sizing: border-box; padding: 0.55rem 0.7rem; font-size: 1rem; }}
    button {{ margin-top: 0.9rem; padding: 0.55rem 1rem; font-size: 1rem; }}
    .warn {{ color: #8a1f1f; }}
    .account {{ font-weight: 600; }}
  </style>
</head>
<body>
  <main>
    <h1>Đăng nhập</h1>
    <p>Tài khoản <span class="account">admin</span></p>
    {note}
    <form method="post" action="/v1/phien">
      <label for="password">Mật khẩu</label>
      <input id="password" name="password" type="password" autocomplete="current-password" autofocus />
      <button type="submit">Vào trang</button>
    </form>
  </main>
</body>
</html>"""
    return HTMLResponse(body, status_code=401 if wrong else 200, headers={"Cache-Control": "no-store"})


def _html(name: str) -> HTMLResponse:
    path = STATIC_DIR / name
    if not path.exists():
        return HTMLResponse("<p>Missing page.</p>", status_code=404)
    text = path.read_text(encoding="utf-8").replace("__IPHONE_BUILD__", str(IPHONE_BUILD))
    baked = json.dumps(settings.page_token or "").replace("<", "\\u003c")
    text = text.replace("__CONTROL_TOKEN__", baked)
    return HTMLResponse(text, headers={"Cache-Control": "no-cache"})


@app.post("/v1/phien")
async def open_session(request: Request) -> Response:
    """Mở trang bằng mật khẩu. Điện thoại và PC vẫn dùng mã máy chủ, không đi qua cửa này."""
    if not _page_password():
        return RedirectResponse("/", status_code=303)
    form = await request.form()
    password = str(form.get("password") or "")
    if not _same_text(password, _page_password()):
        return _login_page(wrong=True)
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        "ghiam_phien",
        _session_value(),
        max_age=7 * 24 * 3600,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request) -> HTMLResponse:
    """Trang duy nhất: thêm video, xem thống kê, tải bản sao lưu."""
    if not _page_open(request):
        return _login_page()
    page = _html("video.html")
    page.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return page


@app.get("/ket-qua", response_class=HTMLResponse)
def result_board(request: Request) -> HTMLResponse:
    """Bảng kết quả đọc được: lọc thống kê theo ngày, máy và loại, tải toàn bộ, nạp file."""
    if not _page_open(request):
        return _login_page()
    page = _html("ketqua.html")
    page.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return page


@app.get("/phone", response_class=HTMLResponse)
def phone() -> HTMLResponse:
    """Khung điện thoại trên PC. Trang trong khung là dashboard, chuột được ghi như ngón tay."""
    return _html("phone.html")


@app.get("/iphone", response_class=HTMLResponse)
def iphone_app() -> HTMLResponse:
    """App trên iPhone: lướt để lưu tên, điều khiển để ghi và làm lại thao tác."""
    return _html("iphone.html")


@app.get("/tai", response_class=HTMLResponse)
def delivery_page() -> HTMLResponse:
    """Đường truyền tải: mở app trên iPhone hoặc tải gói zip."""
    return _html("tai.html")


@app.get("/tai-pc", response_class=HTMLResponse)
def pc_software_page() -> HTMLResponse:
    """Trang tải phần mềm kết nối PC. Mở trên Windows rồi bấm tải ghiam-pc.bat."""
    return _html("tai-pc.html")


@app.get("/v1/delivery")
def delivery_info() -> dict[str, Any]:
    pkg = ensure_package(STATIC_DIR, settings.data_dir)
    body: dict[str, Any] = {
        "iphoneBuild": IPHONE_BUILD,
        "iphonePath": "/iphone",
        "installPath": "/tai",
        "danhbaBuild": DANHBA_BUILD,
        "danhbaPath": "/danhba/",
        "package": {
            "name": pkg.name,
            "bytes": pkg.stat().st_size,
            "sha256": _sha256(pkg),
            "path": "/tai/goi.zip",
        },
        "pcPath": "/tai-pc",
        "pcFile": "/tai/ghiam-pc.bat",
    }
    danhba = ensure_danhba_package(ROOT / "ios" / "DanhBa", settings.data_dir)
    if danhba is not None and danhba.is_file():
        body["danhba"] = {
            "name": danhba.name,
            "bytes": danhba.stat().st_size,
            "sha256": _sha256(danhba),
            "path": "/tai/danhba.zip",
        }
    return body


@app.get("/tai/goi.zip")
def delivery_package() -> FileResponse:
    pkg = ensure_package(STATIC_DIR, settings.data_dir)
    if pkg.name != PACKAGE_NAME:
        raise HTTPException(status_code=404, detail="package missing")
    return FileResponse(
        pkg,
        media_type="application/zip",
        filename=pkg.name,
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/tai/danhba.zip")
def danhba_package() -> FileResponse:
    pkg = ensure_danhba_package(ROOT / "ios" / "DanhBa", settings.data_dir)
    if pkg is None or not pkg.is_file() or pkg.name != DANHBA_NAME:
        raise HTTPException(status_code=404, detail="package missing")
    return FileResponse(
        pkg,
        media_type="application/zip",
        filename=pkg.name,
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/danhba")
def danhba_open() -> RedirectResponse:
    """Đường cài app Danh bạ. Dấu / cuối để iPhone cập nhật đúng thư mục."""
    return RedirectResponse(url="/danhba/", status_code=302)


@app.get("/danhba/")
def danhba_app() -> HTMLResponse:
    """App Danh bạ chạy trên iPhone. Bản mới có hiệu lực lần mở sau."""
    path = STATIC_DIR / "danhba.html"
    if not path.exists():
        return HTMLResponse("<p>Missing page.</p>", status_code=404)
    text = path.read_text(encoding="utf-8").replace("__DANHBA_BUILD__", str(DANHBA_BUILD))
    return HTMLResponse(text, headers={"Cache-Control": "no-cache"})


@app.get("/danhba/app.js")
def danhba_script() -> FileResponse:
    path = STATIC_DIR / "danhba-app.js"
    if not path.exists():
        raise HTTPException(status_code=404, detail="script missing")
    return FileResponse(
        path,
        media_type="text/javascript",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/danhba/sw.js")
def danhba_worker() -> HTMLResponse:
    path = STATIC_DIR / "danhba-sw.js"
    if not path.exists():
        return HTMLResponse("missing", status_code=404)
    text = path.read_text(encoding="utf-8").replace("__DANHBA_BUILD__", str(DANHBA_BUILD))
    return Response(
        content=text,
        media_type="text/javascript",
        headers={
            "Cache-Control": "no-cache",
            "Service-Worker-Allowed": "/danhba/",
        },
    )


@app.get("/danhba/manifest.webmanifest")
def danhba_manifest() -> FileResponse:
    path = STATIC_DIR / "danhba-manifest.webmanifest"
    if not path.exists():
        raise HTTPException(status_code=404, detail="manifest missing")
    return FileResponse(
        path,
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/danhba/version")
def danhba_version() -> dict[str, int]:
    return {"build": DANHBA_BUILD}


@app.get("/manifest.webmanifest")
def web_manifest() -> FileResponse:
    path = STATIC_DIR / "manifest.webmanifest"
    if not path.exists():
        raise HTTPException(status_code=404, detail="manifest missing")
    return FileResponse(path, media_type="application/manifest+json")


@app.get("/apple-touch-icon.png")
def apple_touch_icon() -> FileResponse:
    path = STATIC_DIR / "apple-touch-icon.png"
    if not path.exists():
        raise HTTPException(status_code=404, detail="icon missing")
    return FileResponse(path, media_type="image/png")


@app.get("/sample-people", response_class=HTMLResponse)
def sample_people() -> HTMLResponse:
    """Trang lướt mẫu: danh bạ rồi hồ sơ, để khung điện thoại tự ghép tên trùng."""
    return _html("sample-people.html")


class Sighting(BaseModel):
    kind: str
    name: str
    contactName: str = ""
    username: str = ""


class SightingsBody(BaseModel):
    items: list[Sighting] = Field(default_factory=list)


@app.get("/v1/people")
def people_list(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    rows = db.list_people(settings.db_path)
    ready = complete_rows(rows)
    return {"count": len(ready), "items": ready, "known": rows}


@app.post("/v1/people/sightings")
def people_sightings(
    body: SightingsBody,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    stored = db.list_people(settings.db_path)
    folded, added = apply_novel(stored, [item.model_dump() for item in body.items])
    if added:
        db.save_people(settings.db_path, folded, utcnow())
    ready = complete_rows(folded)
    return {"count": len(ready), "items": ready, "saved": added, "known": folded}


@app.get("/v1/server/stats")
def server_stats(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    base = db.transfer_summary(settings.db_path)
    base["proxies"] = db.proxy_summary(settings.db_path)
    return base


@app.get("/v1/proxies")
def proxies_list(
    authorization: str | None = Header(default=None),
    status: str | None = Query(default=None, description="live|die|unknown"),
    limit: int = Query(default=500, ge=1, le=2000),
) -> dict[str, Any]:
    _auth(authorization)
    items = db.list_proxies(settings.db_path, status=status, limit=limit)
    return {"summary": db.proxy_summary(settings.db_path), "count": len(items), "items": items}


@app.get("/v1/proxies/die")
def proxies_die(
    authorization: str | None = Header(default=None),
    limit: int = Query(default=500, ge=1, le=2000),
) -> dict[str, Any]:
    """Dead proxies — highlighted on VPS homepage."""
    _auth(authorization)
    items = db.list_proxies(settings.db_path, status="die", limit=limit)
    return {"count": len(items), "items": items, "summary": db.proxy_summary(settings.db_path)}


@app.get("/v1/proxies/live.txt", response_class=PlainTextResponse)
def proxies_live_txt(authorization: str | None = Header(default=None)) -> PlainTextResponse:
    """Plaintext list of live proxies for scanner PCs."""
    _auth(authorization)
    items = db.list_proxies(settings.db_path, status="live", limit=2000)
    body = "\n".join(i["endpoint"] for i in items) + ("\n" if items else "")
    return PlainTextResponse(body)


@app.post("/v1/proxies/check")
async def proxies_check_now(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Trigger an immediate live/die sweep."""
    _auth(authorization)
    from control_plane.proxy_check import run_proxy_check_once

    result = await run_proxy_check_once()
    _remember_hub(
        "proxy_check",
        f"Check proxy: live={result.get('live', 0)} die={result.get('die', 0)}",
        detail=f"checked={result.get('checked', 0)} elapsed_ms={result.get('elapsed_ms', 0)}",
    )
    return result


class ProxiesUploadBody(BaseModel):
    """Replace static proxy list. One endpoint per line: host:port or host:port:user:pass."""

    text: str
    run_check: bool = True


@app.post("/v1/proxies/upload")
async def proxies_upload(
    body: ProxiesUploadBody,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    lines = [ln.strip() for ln in body.text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    path = settings.data_dir / "proxies_static.txt"
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    settings.proxies_file = path
    # Also mirror into repo data path for scanner PCs that rsync later
    repo_data = Path(__file__).resolve().parents[1] / "data" / "proxies_static.txt"
    try:
        repo_data.write_text(
            "# Static proxies (synced from VPS hub)\n" + "\n".join(lines) + "\n",
            encoding="utf-8",
        )
    except Exception:
        pass
    inserted = db.upsert_proxy_endpoints(settings.db_path, lines, "static")
    result: dict[str, Any] = {"ok": True, "saved": inserted, "file": str(path)}
    try:
        if body.run_check:
            from control_plane.proxy_check import run_proxy_check_once

            result["check"] = await run_proxy_check_once()
    finally:
        check = result.get("check") or {}
        extra = f" · live={check.get('live', 0)} die={check.get('die', 0)}" if check else ""
        _remember_hub("proxy_upload", f"Cập nhật {inserted} proxy{extra}")
    return result


@app.get("/v1/comments")
def list_comments(
    authorization: str | None = Header(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    q: str = Query(default=""),
) -> dict[str, Any]:
    _auth(authorization)
    items = db.list_comments(settings.db_path, limit=limit, offset=offset, q=q)
    return {"count": len(items), "offset": offset, "items": items}


@app.post("/v1/agents/register")
def register(
    body: RegisterBody,
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    payload = body.model_dump()
    payload["last_seen_at"] = utcnow()
    payload["client_host"] = request.client.host if request.client else None
    db.upsert_agent(settings.db_path, body.machine_id, payload, status="connected")
    return {
        "ok": True,
        "machine_id": body.machine_id,
        "server": {
            "prefer_lan_updates": True,
            "manifest_path": "/v1/updates/manifest",
            "sync_path": "/v1/sync/comments",
            "max_upload_mb": settings.max_upload_mb,
        },
    }


@app.post("/v1/agents/heartbeat")
def heartbeat(body: HeartbeatBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    payload = body.model_dump()
    payload["last_seen_at"] = utcnow()
    status = "online" if body.poller_running else "agent_only"
    db.upsert_agent(settings.db_path, body.machine_id, payload, status=status)
    return {"ok": True, "server_time": utcnow()}


@app.get("/v1/agents")
def list_agents(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    items = db.list_agents(settings.db_path)
    return {"count": len(items), "agents": items}


def _latest_package() -> Path | None:
    files = sorted(settings.packages_dir.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


@app.get("/v1/updates/manifest")
def updates_manifest(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """LAN manifest — agents should prefer this over GitHub for high bandwidth."""
    _auth(authorization)
    pkg = _latest_package()
    manifest_path = settings.data_dir / "update-manifest.json"
    if manifest_path.exists():
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        # Rewrite package URL to LAN endpoint when package exists
        if pkg is not None:
            data.setdefault("agent", {})
            data["agent"]["package_url"] = f"/v1/updates/packages/{pkg.name}"
            data["agent"]["sha256"] = _sha256(pkg)
            data["agent"].setdefault("version", "1.0.0")
        data["channel"] = data.get("channel") or "stable"
        data["transport"] = "lan-high-bandwidth"
        return data

    if pkg is None:
        raise HTTPException(404, "No package on server. Put a .zip into control_data/packages/")

    root = Path(__file__).resolve().parents[1]
    agent_ver = root / "pc_agent" / "windows" / "VERSION"
    poller_ver = root / "VERSION"
    return {
        "schema_version": 1,
        "channel": "stable",
        "released_at": utcnow(),
        "transport": "lan-high-bandwidth",
        "agent": {
            "version": agent_ver.read_text(encoding="utf-8").strip() if agent_ver.exists() else "1.0.0",
            "package_url": f"/v1/updates/packages/{pkg.name}",
            "sha256": _sha256(pkg),
        },
        "poller": {
            "version": poller_ver.read_text(encoding="utf-8").strip() if poller_ver.exists() else "0.1.0",
            "notes": "Served from LAN PC server",
        },
        "rollout": {"force_update": False, "min_agent_version": "1.0.0"},
    }


@app.get("/v1/updates/packages/{name}")
def download_package(
    name: str,
    request: Request,
    authorization: str | None = Header(default=None),
) -> FileResponse:
    _auth(authorization)
    # Prevent path traversal
    safe = Path(name).name
    path = settings.packages_dir / safe
    if not path.exists() or not path.is_file():
        raise HTTPException(404, "package not found")
    size = path.stat().st_size
    mid = request.headers.get("x-machine-id", "unknown")
    db.record_transfer(settings.db_path, mid, "package_download", size, 0, utcnow())
    return FileResponse(
        path,
        media_type="application/zip",
        filename=safe,
        headers={
            "Cache-Control": "no-cache",
            "Accept-Ranges": "bytes",
            "X-Transfer-Mode": "lan-high-bandwidth",
        },
    )


@app.post("/v1/updates/packages/upload")
async def upload_package(
    file: UploadFile = File(...),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Admin: push a release zip onto the server PC over LAN."""
    _auth(authorization)
    name = Path(file.filename or "package.zip").name
    if not name.endswith(".zip"):
        raise HTTPException(400, "only .zip supported")
    dest = settings.packages_dir / name
    started = time.time()
    nbytes = 0
    with dest.open("wb") as out:
        while True:
            chunk = await file.read(8 * 1024 * 1024)  # 8MB chunks
            if not chunk:
                break
            out.write(chunk)
            nbytes += len(chunk)
    ms = int((time.time() - started) * 1000)
    db.record_transfer(settings.db_path, "admin", "package_upload", nbytes, ms, utcnow())
    # Refresh local manifest helper file
    manifest = {
        "schema_version": 1,
        "channel": "stable",
        "released_at": utcnow(),
        "transport": "lan-high-bandwidth",
        "agent": {
            "version": utcnow()[:10].replace("-", "."),
            "package_url": f"/v1/updates/packages/{name}",
            "sha256": _sha256(dest),
        },
        "poller": {"version": utcnow()[:10].replace("-", "."), "notes": name},
        "rollout": {"force_update": False, "min_agent_version": "1.0.0"},
    }
    (settings.data_dir / "update-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    mbps = (nbytes * 8 / 1_000_000) / (ms / 1000) if ms > 0 else 0
    _remember_hub(
        "package_upload",
        f"Upload gói {name} ({nbytes} bytes)",
        detail=f"ms={ms} approx_mbps={round(mbps, 1)}",
    )
    return {"ok": True, "name": name, "bytes": nbytes, "ms": ms, "approx_mbps": round(mbps, 1)}


class ActionBody(BaseModel):
    summary: str = Field(min_length=1, max_length=500)
    kind: str = Field(default="note", max_length=40)
    detail: str | None = Field(default=None, max_length=2000)
    source: str = Field(default="manual", max_length=40)
    actor: str = Field(default="me", max_length=80)


@app.post("/v1/actions")
def create_action(body: ActionBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Remember one thing the operator just did."""
    _auth(authorization)
    kind = body.kind.strip() or "note"
    if kind not in _ACTION_KINDS:
        raise HTTPException(400, "kind must be note, cli, proxy_check, proxy_upload, or package_upload")
    summary = " ".join(body.summary.split())
    if not summary:
        raise HTTPException(400, "summary is empty")
    action_id = db.record_action(
        settings.db_path,
        at=utcnow(),
        actor=body.actor.strip() or "me",
        source=body.source.strip() or "manual",
        kind=kind,
        summary=summary,
        detail=body.detail,
    )
    return {"ok": True, "id": action_id}


@app.get("/v1/actions")
def get_actions(
    authorization: str | None = Header(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    q: str = Query(default=""),
    kind: str | None = Query(default=None),
) -> dict[str, Any]:
    """List remembered operator actions, newest first."""
    _auth(authorization)
    if kind is not None and kind not in _ACTION_KINDS:
        raise HTTPException(400, "unknown kind")
    items = db.list_actions(settings.db_path, limit=limit, q=q, kind=kind)
    return {"count": len(items), "items": items}


class RecordingBody(BaseModel):
    title: str = Field(default="", max_length=200)
    events: list[dict[str, Any]] = Field(min_length=1, max_length=3000)


class ParseBody(BaseModel):
    events: list[dict[str, Any]] = Field(default_factory=list, max_length=3000)


class StepsBody(BaseModel):
    title: str = Field(default="", max_length=200)
    steps: list[dict[str, Any]] = Field(default_factory=list, max_length=400)


def _events_from_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    events = steps_to_events(steps)
    if not events:
        raise HTTPException(400, "no replayable steps")
    return events


@app.post("/v1/recordings")
def create_recording(body: RecordingBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Store a keyboard / pointer recording that can be replayed in order."""
    _auth(authorization)
    events = sanitize_events(body.events)
    if not events:
        raise HTTPException(400, "no replayable events")
    steps = script_lines(events)
    title = " ".join(body.title.split()) or default_title(events)
    recording_id = db.save_recording(
        settings.db_path,
        at=utcnow(),
        actor="me",
        title=title,
        steps=steps,
        events=events,
    )
    _remember_hub("input_replay", title, detail=" → ".join(steps[:20]) or None)
    return {"ok": True, "id": recording_id, "title": title, "steps": steps, "event_count": len(events)}


@app.post("/v1/recordings/parse")
def recordings_parse(body: ParseBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Collapse a raw recording into steps that can be edited."""
    _auth(authorization)
    steps = events_to_steps(sanitize_events(body.events))
    return {"steps": steps}


@app.post("/v1/recordings/compile")
def recordings_compile(body: StepsBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Turn edited steps into replay events without saving."""
    _auth(authorization)
    events = _events_from_steps(body.steps)
    title = " ".join(body.title.split()) or default_title(events)
    return {
        "title": title,
        "events": events,
        "lines": script_lines(events),
        "steps": sanitize_steps(body.steps),
        "event_count": len(events),
    }


@app.post("/v1/recordings/from-steps")
def recordings_from_steps(body: StepsBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Save an edited script as a new recording and keep the original."""
    _auth(authorization)
    events = _events_from_steps(body.steps)
    lines = script_lines(events)
    title = " ".join(body.title.split()) or default_title(events)
    recording_id = db.save_recording(
        settings.db_path,
        at=utcnow(),
        actor="me",
        title=title,
        steps=lines,
        events=events,
    )
    _remember_hub("input_replay", title, detail=" → ".join(lines[:20]) or None)
    return {"ok": True, "id": recording_id, "title": title, "steps": lines, "event_count": len(events)}


@app.get("/v1/recordings")
def recordings_list(
    authorization: str | None = Header(default=None),
    limit: int = Query(default=20, ge=1, le=50),
) -> dict[str, Any]:
    _auth(authorization)
    items = db.list_recordings(settings.db_path, limit=limit)
    return {"count": len(items), "items": items}


@app.get("/v1/recordings/{recording_id}")
def recordings_get(recording_id: int, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    item = db.get_recording(settings.db_path, recording_id)
    if item is None:
        raise HTTPException(404, "recording not found")
    return item


class ClipBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    steps: list[dict[str, Any]] = Field(min_length=1, max_length=400)


class ScenarioBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    parts: list[dict[str, Any]] = Field(min_length=1, max_length=40)


def _clip_payload(name: str, steps: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    title = " ".join(name.split())
    if not title:
        raise HTTPException(400, "name is empty")
    try:
        cleaned = prepare_clip_steps(steps)
    except ValueError as exc:
        raise HTTPException(400, "blank used for text and control") from exc
    if not cleaned:
        raise HTTPException(400, "no replayable steps")
    return title, cleaned


def _scenario_payload(name: str, parts: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]], dict[int, list[dict[str, Any]]]]:
    title = " ".join(name.split())
    if not title:
        raise HTTPException(400, "name is empty")
    cleaned = sanitize_parts(parts)
    if not cleaned:
        raise HTTPException(400, "scenario has no clips")
    found = db.clips_by_id(settings.db_path, [part["clipId"] for part in cleaned])
    missing = [part["clipId"] for part in cleaned if part["clipId"] not in found]
    if missing:
        raise HTTPException(400, "missing clip")
    return title, cleaned, found


def _public_clip(item: dict[str, Any]) -> dict[str, Any]:
    steps = item["steps"]
    try:
        blanks = blanks_of(steps)
    except ValueError:
        blanks = []
    return {
        "id": item["id"],
        "at": item["at"],
        "name": item["name"],
        "steps": steps,
        "captions": [str(step.get("caption") or "") for step in steps],
        "blanks": blanks,
        "scenarioCount": item.get("scenarioCount", 0),
        "scenarioNames": item.get("scenarioNames", []),
    }


@app.get("/v1/clips")
def clips_list(
    authorization: str | None = Header(default=None),
    limit: int = Query(default=50, ge=1, le=50),
) -> dict[str, Any]:
    _auth(authorization)
    items = [_public_clip(item) for item in db.list_clips(settings.db_path, limit=limit)]
    return {"count": len(items), "items": items}


@app.post("/v1/clips")
def clips_create(body: ClipBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Save a named clip. Scenarios keep a link to this id, not a frozen copy."""
    _auth(authorization)
    title, steps = _clip_payload(body.name, body.steps)
    clip_id = db.save_clip(settings.db_path, at=utcnow(), name=title, steps=steps)
    return _public_clip({"id": clip_id, "at": utcnow(), "name": title, "steps": steps, "scenarioCount": 0, "scenarioNames": []})


@app.get("/v1/clips/{clip_id}")
def clips_get(clip_id: int, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    item = db.get_clip(settings.db_path, clip_id)
    if item is None:
        raise HTTPException(404, "clip not found")
    listed = next((row for row in db.list_clips(settings.db_path) if row["id"] == clip_id), None)
    if listed:
        item["scenarioCount"] = listed["scenarioCount"]
        item["scenarioNames"] = listed["scenarioNames"]
    return _public_clip(item)


@app.put("/v1/clips/{clip_id}")
def clips_update(clip_id: int, body: ClipBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Replace a clip. Every scenario that names it plays the new steps."""
    _auth(authorization)
    title, steps = _clip_payload(body.name, body.steps)
    if not db.update_clip(settings.db_path, clip_id, at=utcnow(), name=title, steps=steps):
        raise HTTPException(404, "clip not found")
    item = db.get_clip(settings.db_path, clip_id)
    if item is None:
        raise HTTPException(404, "clip not found")
    listed = next((row for row in db.list_clips(settings.db_path) if row["id"] == clip_id), None)
    if listed:
        item["scenarioCount"] = listed["scenarioCount"]
        item["scenarioNames"] = listed["scenarioNames"]
    return _public_clip(item)


@app.delete("/v1/clips/{clip_id}")
def clips_delete(clip_id: int, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    result = db.delete_clip(settings.db_path, clip_id)
    if result == "missing":
        raise HTTPException(404, "clip not found")
    if result == "used":
        raise HTTPException(409, "clip is used by a scenario")
    return {"ok": True}


def _public_scenario(item: dict[str, Any], clips: dict[int, list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    parts = []
    for part in item["parts"]:
        clip_id = int(part["clipId"])
        steps = (clips or {}).get(clip_id)
        blanks: list[dict[str, Any]] = []
        if steps is not None:
            try:
                blanks = blanks_of(steps)
            except ValueError:
                blanks = []
        parts.append(
            {
                "clipId": clip_id,
                "clipName": part.get("clipName") or "",
                "fills": part.get("fills") or {},
                "blanks": blanks,
            }
        )
    return {"id": item["id"], "at": item["at"], "name": item["name"], "parts": parts}


@app.get("/v1/scenarios")
def scenarios_list(
    authorization: str | None = Header(default=None),
    limit: int = Query(default=50, ge=1, le=50),
) -> dict[str, Any]:
    _auth(authorization)
    items = db.list_scenarios(settings.db_path, limit=limit)
    return {"count": len(items), "items": [_public_scenario(item) for item in items]}


@app.post("/v1/scenarios/compile")
def scenarios_compile(body: ScenarioBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Resolve linked clips with this scenario's fills. Does not save."""
    _auth(authorization)
    title, parts, clips = _scenario_payload(body.name, body.parts)
    try:
        steps = resolve_scenario(clips, parts)
    except KeyError as exc:
        raise HTTPException(400, "missing clip") from exc
    events = steps_to_events(steps)
    if not events:
        raise HTTPException(400, "no replayable steps")
    return {"title": title, "events": events, "lines": script_lines(events), "steps": steps, "event_count": len(events)}


@app.post("/v1/scenarios")
def scenarios_create(body: ScenarioBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    title, parts, clips = _scenario_payload(body.name, body.parts)
    scenario_id = db.save_scenario(settings.db_path, at=utcnow(), name=title, parts=parts)
    stored = db.get_scenario(settings.db_path, scenario_id)
    if stored is None:
        raise HTTPException(404, "scenario not found")
    return _public_scenario(stored, clips)


@app.get("/v1/scenarios/{scenario_id}")
def scenarios_get(scenario_id: int, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    item = db.get_scenario(settings.db_path, scenario_id)
    if item is None:
        raise HTTPException(404, "scenario not found")
    clips = db.clips_by_id(settings.db_path, [part["clipId"] for part in item["parts"]])
    return _public_scenario(item, clips)


@app.put("/v1/scenarios/{scenario_id}")
def scenarios_update(scenario_id: int, body: ScenarioBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    title, parts, clips = _scenario_payload(body.name, body.parts)
    if not db.update_scenario(settings.db_path, scenario_id, at=utcnow(), name=title, parts=parts):
        raise HTTPException(404, "scenario not found")
    stored = db.get_scenario(settings.db_path, scenario_id)
    if stored is None:
        raise HTTPException(404, "scenario not found")
    return _public_scenario(stored, clips)


@app.delete("/v1/scenarios/{scenario_id}")
def scenarios_delete(scenario_id: int, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    if not db.delete_scenario(settings.db_path, scenario_id):
        raise HTTPException(404, "scenario not found")
    return {"ok": True}


@app.post("/v1/sync/comments")
def sync_comments(body: SyncCommentsBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Bulk sync comments from scanner PCs → server PC database."""
    _auth(authorization)
    started = time.time()
    payload = [c.model_dump() for c in body.comments]
    inserted = db.upsert_comments(settings.db_path, body.machine_id, payload, utcnow())
    raw_bytes = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    ms = int((time.time() - started) * 1000)
    db.record_transfer(settings.db_path, body.machine_id, "comments_sync", raw_bytes, ms, utcnow())
    return {
        "ok": True,
        "received": len(body.comments),
        "inserted_new": inserted,
        "bytes": raw_bytes,
        "ms": ms,
    }
