"""Thêm video từ nhiều máy, xem thống kê, tải bản sao lưu về PC."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import shutil
import sqlite3
import time
import zlib
from pathlib import Path
from typing import Any, BinaryIO

from fastapi import APIRouter, Cookie, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from control_plane.board_link import (
    apply_cookie,
    clear_cookie,
    client_key,
    customer_page,
    password_ok,
    reject_password,
    require_board,
)
from control_plane.settings import derive_secret, settings
from control_plane.upload_parts import (
    UploadRejected,
    check_upload_id,
    lookup_part,
    release_finish,
    save_done,
    write_part,
)
from control_plane.video_scan import IMAGE_SUFFIXES, VIDEO_SUFFIXES
from control_plane.pc_fleet import (
    create_invite,
    forget_pc,
    invite_codes,
    invite_open,
    list_invites,
    list_pcs,
    pc_checkin,
    pc_gate,
    pc_mark_idle,
    revoke_invite,
    update_pc,
)
from control_plane.pc_reader import (
    code_sha256,
    PC_TOOL_FILES,
    connector_bytes,
    connector_template_sha256,
    default_tessdata_zip,
    launcher_bytes,
    open_script_bytes,
    reader_manifest,
    reader_zip,
    table_from_payload,
    tessdata_zip,
    weights_file,
    weights_info,
)
from control_plane.row_grade import recent_grades
from control_plane.results_out import (
    api_key_ok,
    create_api_key,
    IMPORT_MAX_BYTES,
    export_xlsx,
    list_api_keys,
    parse_import,
    revoke_api_key,
    save_webhook,
    saved_rows_after,
    test_webhook,
    webhook_settings,
)
from control_plane.video_store import (
    BUCKET_OK,
    BUCKET_REVIEW,
    BUCKET_UNOPENED,
    ResultFilter,
    abort_upload,
    auth_is_limited,
    begin_upload,
    choose_review_pair,
    clear_auth_failures,
    claim_pc,
    clean_device,
    commit_upload,
    device_day,
    employee_report,
    disk_limit_bytes,
    guard_disk,
    upload_room,
    finish,
    get_meta,
    init_db,
    coverage_counts,
    import_results,
    iter_backup,
    list_videos,
    missing_text,
    note_auth_failure,
    missing_videos,
    pc_holding,
    pc_queue_ready,
    pc_video_path,
    prune_old_videos,
    reader_alive,
    record_pc_result,
    release_pc,
    result_page,
    result_summary,
    retry,
    set_priority,
    shrink_totals,
    start_full_check,
    stats,
    stop_full_check,
    touch_pc,
    touch_pc_many,
    video_pass_reads,
    worker_count,
)

router = APIRouter()
_ALLOWED = VIDEO_SUFFIXES | IMAGE_SUFFIXES
TICKET_SECONDS = 600


def _accepted_tokens() -> list[str]:
    return [token for token in (settings.token, settings.page_token) if token]


def _presented(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        return ""
    return authorization[len("Bearer ") :]


def _bearer_matches(authorization: str | None, accepted: list[str] | None = None) -> bool:
    tokens = _accepted_tokens() if accepted is None else accepted
    presented = _presented(authorization)
    if not presented or not tokens:
        return False
    return any(hmac.compare_digest(presented, token) for token in tokens)


def _auth(authorization: str | None) -> None:
    accepted = _accepted_tokens()
    if not accepted:
        raise HTTPException(status_code=401, detail="Chưa đặt CONTROL_TOKEN.")
    if not _bearer_matches(authorization, accepted):
        raise HTTPException(status_code=401, detail="unauthorized")


PAGE_COOKIE = "ghiam_phien"
# Phiên trang hết trong một ngày. Đổi mã máy chủ thì cookie cũ hết hiệu lực ngay.
PAGE_SECONDS = 24 * 3600


def _page_secret() -> bytes:
    token = settings.token or ""
    if not token:
        return b""
    return hashlib.sha256(f"ghiam-phien:{token}:{settings.page_token}".encode()).digest()


def page_cookie_value(now: float | None = None) -> str:
    secret = _page_secret()
    if not secret:
        raise HTTPException(status_code=401, detail="Chưa đặt CONTROL_TOKEN.")
    expiry = int(time.time() if now is None else now) + PAGE_SECONDS
    body = str(expiry).encode()
    signature = hmac.new(secret, body, hashlib.sha256).hexdigest()
    return f"{expiry}.{signature}"


def page_cookie_ok(value: str | None, now: float | None = None) -> bool:
    secret = _page_secret()
    if not secret or not value or "." not in value:
        return False
    expiry_text, signature = value.split(".", 1)
    try:
        expiry = int(expiry_text)
    except ValueError:
        return False
    expected = hmac.new(secret, expiry_text.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return False
    moment = time.time() if now is None else now
    return expiry >= int(moment)


def apply_page_cookie(response: Response, request: Request) -> None:
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    response.set_cookie(
        PAGE_COOKIE,
        page_cookie_value(),
        max_age=PAGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=proto == "https",
        path="/",
    )


def _invite_token(code: str) -> str:
    """Mã nối của PC vào bằng một mã mời. Không lưu trong cơ sở dữ liệu, tính lại từ mã mời."""
    return derive_secret(settings.token or "no-token", f"pc-invite:{code}")


def _invite_list() -> list[tuple[str, bool]]:
    """Đọc mã mời mỗi lần. Thu hồi có hiệu lực ngay, không chờ bộ nhớ đệm."""
    init_db(settings.video_db_path)
    codes = invite_codes(settings.video_db_path)
    return codes if isinstance(codes, list) else []


def _pc_auth(authorization: str | None) -> str:
    """Đường của PC nhận mã trang như trước, hoặc mã nối riêng của một mã mời.

    Trả về mã mời ("" là mã trang). Mã nối riêng chỉ mở các đường PC dùng, không mở trang hay kết quả.
    """
    accepted = _accepted_tokens()
    if not accepted:
        raise HTTPException(status_code=401, detail="Chưa đặt CONTROL_TOKEN.")
    if _bearer_matches(authorization, accepted):
        return ""
    presented = authorization[7:] if authorization and authorization.startswith("Bearer ") else ""
    if presented:
        for code, revoked in _invite_list():
            if hmac.compare_digest(presented, _invite_token(code)):
                if revoked:
                    raise HTTPException(status_code=401, detail="Mã mời của PC này đã bị thu hồi.")
                return code
    raise HTTPException(status_code=401, detail="unauthorized")


def _pc_token(invite: str) -> str:
    """Mã điền vào bản nối và file mở PC: mã nối riêng nếu PC vào bằng mã mời, không thì mã trang."""
    return _invite_token(invite) if invite else _page_token()


def _disk_snapshot() -> tuple[int, int, int, int]:
    usage = shutil.disk_usage(settings.video_dir)
    limit = disk_limit_bytes(usage.total, settings.video_disk_percent)
    return usage.used, usage.free, usage.total, limit


DISK_FULL_DETAIL = (
    "Ổ đĩa gần đầy. Video chưa đọc vẫn nằm trên đĩa. "
    "Đợi đọc xong hoặc nối thêm PC rồi tải tiếp."
)
BROKEN_CHUNK_DETAIL = "Mảnh vừa gửi bị đứt. Bấm Tải lại để nối tiếp phần đã lên."


def _usage_numbers(usage: object) -> tuple[int, int, int]:
    return int(getattr(usage, "used")), int(getattr(usage, "free")), int(getattr(usage, "total"))


def prepare_upload_room(
    incoming: int,
    *,
    root: Path | None = None,
    measure: Any = None,
    now: float | None = None,
) -> str | None:
    """Dọn bản tải dở đã cũ khi đĩa chặt. Trả câu tiếng Việt khi vẫn không đủ chỗ nhận mảnh này.

    Gọi trước khi đọc thân yêu cầu. Đĩa đầy làm trình phân tích multipart trả lỗi tiếng Anh
    và điện thoại dừng cả video.
    """
    folder = settings.video_dir if root is None else root
    read = measure or (lambda: shutil.disk_usage(folder))
    used, free, total = _usage_numbers(read())
    limit = disk_limit_bytes(total, settings.video_disk_percent)
    tight = used > limit or free <= 2 * 1024 * 1024 * 1024
    if tight:
        guard_disk(
            None if root is not None else settings.video_db_path,
            folder,
            percent=settings.video_disk_percent,
            measure=lambda: type("Usage", (), {"used": used, "free": free, "total": total})(),
            now=now,
        )
        if root is None:
            prune_old_videos(
                settings.video_db_path,
                settings.video_dir,
                percent=settings.video_disk_percent,
                protect_newest=False,
            )
        used, free, total = _usage_numbers(read())
    if free < max(int(incoming), 1) or not upload_room(used, free, total, settings.video_disk_percent):
        return DISK_FULL_DETAIL
    return None


def _ticket_key(purpose: str = "backup-ticket") -> bytes:
    return derive_secret(settings.token or "no-token", purpose).encode("utf-8")


def make_ticket(now: float, purpose: str = "backup-ticket", seconds: int = TICKET_SECONDS) -> str:
    """Vé tải tự kiểm được, nên chạy nhiều tiến trình web vẫn nhận ra vé của nhau."""
    expiry = str(int(now) + seconds)
    signature = hmac.new(_ticket_key(purpose), expiry.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return f"{expiry}-{signature}"


def ticket_ok(ticket: str, now: float, purpose: str = "backup-ticket") -> bool:
    expiry, _, signature = ticket.partition("-")
    if not expiry.isdigit() or int(expiry) < now:
        return False
    expected = hmac.new(_ticket_key(purpose), expiry.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(signature, expected)


PC_TICKET = "pc-ticket"
# Link cài trên nhiều PC. Vé sao lưu vẫn hết hạn sau TICKET_SECONDS.
PC_TICKET_SECONDS = 24 * 60 * 60


def _public_base(request: Request) -> str:
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    if not host or "\n" in host or "\r" in host:
        return str(request.base_url).rstrip("/")
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
    if scheme not in ("http", "https"):
        scheme = request.url.scheme
    return f"{scheme}://{host}".rstrip("/")


def _page_token() -> str:
    return settings.page_token or settings.token


class PcClaimBody(BaseModel):
    name: str = "PC"
    version: str = ""


class PcWaitBody(BaseModel):
    name: str = "PC"
    version: str = ""
    seconds: float = 20


class PcLeaseBody(BaseModel):
    lease: str = ""
    stage: str = ""
    done: int = 0
    total: int = 0


class PcBeatItem(BaseModel):
    id: int
    lease: str = ""
    stage: str = ""
    done: int = 0
    total: int = 0


class PcBeatsBody(BaseModel):
    items: list[PcBeatItem] = Field(default_factory=list, max_length=400)


class PcReleaseBody(BaseModel):
    lease: str = ""
    reason: str = "fail"
    error: str = ""


class PcResultBody(BaseModel):
    lease: str = ""
    rows: list[dict] = Field(default_factory=list)
    review: list[dict] = Field(default_factory=list)
    unopened: list[dict] = Field(default_factory=list)
    sights: list[dict] = Field(default_factory=list, max_length=4000)
    download_s: float | None = None
    read_s: float | None = None


class PcStatusBody(BaseModel):
    name: str = "PC"
    state: str = ""
    message: str = ""
    version: str = ""


class PcUpdateBody(BaseModel):
    name: str
    paused: bool | None = None
    schedule: str | None = None
    autostart: bool | None = None
    enable: bool = False


class PcNameBody(BaseModel):
    name: str


class InviteBody(BaseModel):
    label: str = ""


_LAST_REPORT: dict[str, object] | None = None
_STATS_CACHE = "ghiam-video-stats.json"
_STATS_TTL = 3.0
_stats_at = 0.0
_stats_db = ""
_stats_gate: asyncio.Lock | None = None


def _stats_lock() -> asyncio.Lock:
    global _stats_gate
    if _stats_gate is None:
        _stats_gate = asyncio.Lock()
    return _stats_gate


def _stats_cache_paths() -> list[Path]:
    paths = [settings.video_db_path.with_name("stats-cache.json")]
    shared = Path("/dev/shm")
    if shared.is_dir():
        paths.append(shared / _STATS_CACHE)
    return paths


def _remember_report(body: dict[str, object]) -> None:
    """Giữ bản thống kê vừa đọc được. Lần sau đĩa không ghi được vẫn trả bản này."""
    global _LAST_REPORT, _stats_at, _stats_db
    stored = {key: value for key, value in body.items() if key != "stale"}
    _LAST_REPORT = stored
    _stats_at = time.monotonic()
    _stats_db = str(settings.video_db_path)
    try:
        payload = json.dumps(stored, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError):
        return
    for path in _stats_cache_paths():
        try:
            temporary = path.with_name(path.name + ".tmp")
            temporary.write_bytes(payload)
            temporary.replace(path)
        except OSError:
            continue


def _recall_report() -> dict[str, object] | None:
    global _LAST_REPORT, _stats_db
    current = str(settings.video_db_path)
    if _LAST_REPORT is not None and _stats_db == current:
        return dict(_LAST_REPORT)
    best: tuple[float, dict[str, object]] | None = None
    for path in _stats_cache_paths():
        try:
            stamp = path.stat().st_mtime
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if isinstance(parsed, dict) and (best is None or stamp > best[0]):
            best = (stamp, parsed)
    if best is None:
        return None
    _LAST_REPORT = dict(best[1])
    _stats_db = current
    return dict(_LAST_REPORT)


def _stats_fresh() -> bool:
    return _stats_db == str(settings.video_db_path) and (time.monotonic() - _stats_at) < _STATS_TTL


def _for_span(body: dict[str, object], span: str, *, stale: bool = False) -> dict[str, object]:
    out = {key: value for key, value in body.items() if key != "stale"}
    if stale or body.get("stale"):
        out["stale"] = True
    out["phones"] = out.get("all") if span == "all" else out.get("today")
    return out


def _report(readonly: bool, span: str) -> dict[str, object]:
    db_path = settings.video_db_path
    body = stats(db_path, readonly=readonly)
    body["workers"] = worker_count()
    body["reader_alive"] = reader_alive(settings.data_dir / "video-worker.heartbeat")
    used, _free, _total, limit = _disk_snapshot()
    body["disk_used_bytes"] = used
    body["disk_limit_bytes"] = limit
    today_phones = device_day(db_path, span="today", readonly=readonly)
    all_phones = device_day(db_path, span="all", readonly=readonly)
    body["today"] = today_phones
    body["all"] = all_phones
    body["phones"] = all_phones if span == "all" else today_phones
    body["shrink"] = {
        **shrink_totals(db_path, readonly=readonly),
        "on": get_meta(db_path, "video_shrink", "off", readonly=readonly) == "on",
    }
    return body


def _saved_now(span: str) -> dict[str, object] | None:
    saved = _recall_report()
    if saved is not None and _stats_fresh():
        return _for_span(saved, span)
    return None


@router.get("/v1/videos/stats")
async def video_stats(
    authorization: str | None = Header(default=None),
    span: str = Query(default="today"),
) -> dict[str, object]:
    """span=today đếm video theo ngày giờ Việt Nam. span=all đếm toàn bộ thời gian.

    Trang này được mọi điện thoại hỏi vài giây một lần. Bản vừa đọc trả ngay, không ghi đĩa
    và không xếp hàng sau các việc đọc khác. Đĩa đầy hoặc SQLite lỗi thì vẫn trả bản đó.
    """
    _auth(authorization)
    ready = _saved_now(span)
    if ready is not None:
        return ready
    waiting = _recall_report()
    if waiting is not None and _stats_lock().locked():
        return _for_span(waiting, span, stale=True)
    async with _stats_lock():
        ready = _saved_now(span)
        if ready is not None:
            return ready
        saved = _recall_report()
        try:
            body = await run_in_threadpool(lambda: _report(True, span))
        except (sqlite3.OperationalError, OSError):
            global _stats_at
            _stats_at = time.monotonic()
            if saved is None:
                raise HTTPException(status_code=503, detail="Chưa tải được số liệu. Đang thử lại.") from None
            return _for_span(saved, span, stale=True)
        _remember_report(body)
        return _for_span(body, span)


_EMPLOYEE_TTL = 3.0
_EMPLOYEE_CACHE: dict[tuple[str, str, str, str], tuple[float, dict[str, object]]] = {}


def _employee_body(span: str, day_from: str, day_to: str) -> dict[str, object]:
    """Bản nhân viên riêng, không đi chung đường thống kê nhanh.

    Cache 3 giây theo khoảng đang lọc. Không giữ khóa thống kê và không tạo bảng.
    """
    chosen = "all" if span == "all" else "today"
    key = (str(settings.video_db_path), chosen, day_from.strip(), day_to.strip())
    cached = _EMPLOYEE_CACHE.get(key)
    now = time.monotonic()
    if cached is not None and (now - cached[0]) < _EMPLOYEE_TTL:
        return dict(cached[1])
    body = employee_report(
        settings.video_db_path,
        span=chosen,
        day_from=day_from,
        day_to=day_to,
        readonly=True,
    )
    _EMPLOYEE_CACHE[key] = (now, body)
    if len(_EMPLOYEE_CACHE) > 32:
        oldest = min(_EMPLOYEE_CACHE, key=lambda item: _EMPLOYEE_CACHE[item][0])
        _EMPLOYEE_CACHE.pop(oldest, None)
    return dict(body)


@router.get("/v1/videos/employees")
def video_employees(
    authorization: str | None = Header(default=None),
    span: str = Query(default="today"),
    day_from: str = Query(default=""),
    day_to: str = Query(default=""),
) -> dict[str, object]:
    """Video đã tải và kết quả mới theo nhân viên.

    span=today là hôm nay, span=all là toàn bộ thời gian. day_from và day_to
    là ngày giờ Việt Nam, tính cả hai đầu. @id chỉ tính lần quét đầu.
    """
    _auth(authorization)
    init_db(settings.video_db_path)
    try:
        return _employee_body(span, day_from, day_to)
    except ValueError:
        raise HTTPException(status_code=400, detail="Ngày không đúng. Chọn lại ngày.") from None


@router.get("/v1/videos")
def videos(
    authorization: str | None = Header(default=None),
    limit: int | None = Query(default=None, ge=1),
    device: str | None = Query(default=None),
    span: str = Query(default="all"),
) -> dict[str, object]:
    """Không truyền limit thì trả hết video, mới nhất trước. device có mặt thì chỉ máy đó.

    span=today là video của ngày giờ Việt Nam. span=all là mọi video.
    """
    _auth(authorization)
    init_db(settings.video_db_path)
    chosen = None if device is None else device
    items = list_videos(settings.video_db_path, limit, chosen, span="today" if span == "today" else "all")
    return {"count": len(items), "items": items}


def _write_chunk(handle: BinaryIO, hasher: Any, chunk: bytes) -> None:
    hasher.update(chunk)
    handle.write(chunk)


def _hash_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(1024 * 1024)
            if not block:
                break
            hasher.update(block)
    return hasher.hexdigest()


def _reject(error: UploadRejected) -> JSONResponse:
    body: dict[str, object] = {"detail": error.detail}
    if error.received is not None:
        body["received"] = error.received
    if error.restart:
        body["restart"] = True
    return JSONResponse(body, status_code=error.status)


async def _publish_file(src: Path, original: str, size: int, digest: str, device: str) -> dict[str, object]:
    """Đưa file đã nằm đủ trên đĩa vào hàng chờ. File nguồn được chuyển đi, không copy thêm một bản."""
    await run_in_threadpool(
        lambda: prune_old_videos(
            settings.video_db_path,
            settings.video_dir,
            percent=settings.video_disk_percent,
            protect_newest=False,
        )
    )
    used, free, total, _limit = _disk_snapshot()
    if not upload_room(used, free, total, settings.video_disk_percent):
        raise HTTPException(status_code=507, detail=DISK_FULL_DETAIL)
    created: dict[str, object] | None = None
    final: Path | None = None
    try:
        created = await run_in_threadpool(
            lambda: begin_upload(
                settings.video_db_path,
                name=original,
                size_bytes=size,
                sha256=digest,
                device=device,
            )
        )
        if created["duplicate"]:
            await run_in_threadpool(lambda: src.unlink(missing_ok=True))
            return created
        video_id = int(created["id"])
        final = settings.video_dir / f"{video_id}{Path(original).suffix.lower()}"
        await run_in_threadpool(lambda: os.replace(src, final))
        old_path = str(created.pop("old_path", "") or "")
        if old_path and old_path != str(final):
            await run_in_threadpool(lambda: Path(old_path).unlink(missing_ok=True))
        await run_in_threadpool(commit_upload, settings.video_db_path, video_id, str(final))
        created["status"] = "queued"
        return created
    except Exception:
        if created is not None and not created.get("duplicate"):
            await run_in_threadpool(
                abort_upload, settings.video_db_path, int(created["id"]), bool(created.get("reopened"))
            )
        if final is not None and final.is_file() and src != final:
            await run_in_threadpool(lambda: final.unlink(missing_ok=True))
        raise


@router.post("/v1/videos")
async def upload_video(
    file: UploadFile = File(...),
    device: str = Form(""),
    authorization: str | None = Header(default=None),
) -> dict[str, object]:
    """Ghi đĩa và cơ sở dữ liệu chạy ngoài vòng sự kiện, để một video lớn không làm đứng trang của máy khác."""
    _auth(authorization)
    await run_in_threadpool(init_db, settings.video_db_path)
    settings.ensure_dirs()
    original = Path(file.filename or "video.mp4").name
    suffix = Path(original).suffix.lower()
    if suffix not in _ALLOWED:
        raise HTTPException(status_code=400, detail="Chỉ nhận video hoặc ảnh chụp màn hình.")
    tmp = settings.video_dir / f"up-{secrets.token_hex(8)}{suffix}"
    hasher = hashlib.sha256()
    size = 0
    upload_limit = settings.max_upload_mb * 1024 * 1024
    try:
        with tmp.open("wb") as handle:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > upload_limit:
                    raise HTTPException(status_code=413, detail="Video quá lớn.")
                await run_in_threadpool(_write_chunk, handle, hasher, chunk)
        return await _publish_file(tmp, original, size, hasher.hexdigest(), device)
    finally:
        tmp.unlink(missing_ok=True)
        await file.close()


@router.get("/v1/videos/chunks/{upload_id}")
async def chunk_status(upload_id: str, authorization: str | None = Header(default=None)) -> JSONResponse:
    """Số byte đã nằm trên đĩa. Trình duyệt hỏi trước khi gửi tiếp, để không gửi lại phần đã lên."""
    _auth(authorization)
    try:
        checked = check_upload_id(upload_id)
    except UploadRejected as error:
        return _reject(error)
    found = await run_in_threadpool(lookup_part, settings.video_dir, checked)
    if found is None:
        return JSONResponse({"detail": "Chưa có phần nào.", "received": 0}, status_code=404)
    return JSONResponse(found)


@router.post("/v1/videos/chunks")
async def upload_chunk(
    upload_id: str = Form(...),
    name: str = Form(...),
    size: int = Form(...),
    offset: int = Form(...),
    device: str = Form(""),
    file: UploadFile = File(...),
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    """Nhận một mảnh. Đủ file thì đưa vào hàng chờ. Đứt mạng thì mảnh sau nối vào byte đã có."""
    _auth(authorization)
    await run_in_threadpool(init_db, settings.video_db_path)
    settings.ensure_dirs()
    phone = clean_device(device)
    try:
        checked = check_upload_id(upload_id)
        data = await file.read(8 * 1024 * 1024 + 1)
        outcome = await run_in_threadpool(
            lambda: write_part(
                settings.video_dir,
                upload_id=checked,
                name=name,
                size=size,
                device=phone,
                offset=offset,
                data=data,
                max_bytes=settings.max_upload_mb * 1024 * 1024,
            )
        )
    except UploadRejected as error:
        return _reject(error)
    finally:
        await file.close()
    saved = outcome.get("saved")
    if isinstance(saved, dict):
        return JSONResponse(saved)
    if not outcome.get("complete"):
        return JSONResponse(
            {
                "received": outcome.get("received", 0),
                "size": outcome.get("size", size),
                "complete": False,
                "pending": bool(outcome.get("pending")),
            }
        )
    try:
        digest = await run_in_threadpool(_hash_file, Path(str(outcome["path"])))
        created = await _publish_file(
            Path(str(outcome["path"])),
            str(outcome.get("name") or name),
            int(outcome["size"]),
            digest,
            str(outcome.get("device") or device),
        )
    except Exception:
        await run_in_threadpool(release_finish, settings.video_dir, checked)
        raise
    created["received"] = int(outcome["size"])
    created["complete"] = True
    await run_in_threadpool(save_done, settings.video_dir, checked, created)
    return JSONResponse(created)


@router.get("/v1/videos/{video_id}/reads")
def video_reads(video_id: int, authorization: str | None = Header(default=None)) -> dict[str, object]:
    """Mọi dòng hướng 1, hướng 2 và hướng 3 đã lưu của một video."""
    _auth(authorization)
    return video_pass_reads(settings.video_db_path, video_id)


@router.post("/v1/results/{result_id}/choose")
def choose_result(result_id: int, authorization: str | None = Header(default=None)) -> dict[str, bool]:
    """Chọn một cặp số và @id đang cần xem vì nhiều số cùng tên."""
    _auth(authorization)
    init_db(settings.video_db_path)
    if not choose_review_pair(settings.video_db_path, result_id):
        raise HTTPException(status_code=404, detail="Không chọn được cặp này.")
    return {"ok": True}


@router.post("/v1/videos/{video_id}/retry")
def retry_video(video_id: int, authorization: str | None = Header(default=None)) -> dict[str, bool]:
    _auth(authorization)
    if not retry(settings.video_db_path, video_id):
        raise HTTPException(status_code=404, detail="Không đọc lại được video này.")
    return {"ok": True}


class PriorityBody(BaseModel):
    urgent: bool = True


@router.post("/v1/videos/{video_id}/priority")
def video_priority(video_id: int, body: PriorityBody, authorization: str | None = Header(default=None)) -> dict[str, bool]:
    """Đọc gấp: video lên đầu hàng chờ cho cả máy chủ và PC. Đọc xong thì tự bỏ cờ."""
    _auth(authorization)
    init_db(settings.video_db_path)
    if not set_priority(settings.video_db_path, video_id, body.urgent):
        raise HTTPException(status_code=404, detail="Video này không còn trong hàng chờ.")
    return {"ok": True}


@router.post("/v1/results/check/start")
def start_result_check(authorization: str | None = Header(default=None)) -> dict[str, int]:
    _auth(authorization)
    init_db(settings.video_db_path)
    outcome = start_full_check(settings.video_db_path)
    print(
        f"Bắt đầu kiểm {outcome['videos']} video, {outcome['rows']} dòng đủ ba ô.",
        flush=True,
    )
    return outcome


@router.post("/v1/results/check/stop")
def stop_result_check(authorization: str | None = Header(default=None)) -> dict[str, int]:
    _auth(authorization)
    init_db(settings.video_db_path)
    outcome = stop_full_check(settings.video_db_path)
    print(
        f"Dừng kiểm {outcome['stopped']} video chưa đọc. Còn {outcome['reading']} video đang kiểm.",
        flush=True,
    )
    return outcome


_BUCKETS = {"saved": BUCKET_OK, "review": BUCKET_REVIEW, "unopened": BUCKET_UNOPENED}


def _filters(
    q: str = "",
    day_from: str = "",
    day_to: str = "",
    device: str | None = None,
    video: int = 0,
    bucket: str = "",
    checked: str = "",
    reader: str = "",
) -> ResultFilter:
    """Bộ lọc từ tham số trên đường dẫn. device có mặt nhưng rỗng là video chưa gắn tên điện thoại.

    reader rỗng là mọi máy quét. VPS là dòng không ghi máy, gồm dòng nạp để trống.
    """
    picked = clean_device(reader) if str(reader or "").strip() else ""
    chosen = ResultFilter(
        query=q,
        day_from=day_from.strip(),
        day_to=day_to.strip(),
        device=clean_device(device) if device is not None else None,
        video_id=max(0, int(video or 0)),
        bucket=_BUCKETS.get(bucket, 0),
        checked=checked if checked in ("ok", "diff", "none") else "",
        reader=picked or None,
    )
    try:
        _check_days(chosen)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Ngày ghi dạng năm-tháng-ngày.") from exc
    return chosen


def _check_days(chosen: ResultFilter) -> None:
    for day in (chosen.day_from, chosen.day_to):
        if day:
            time.strptime(day, "%Y-%m-%d")


@router.get("/v1/results")
def results(
    authorization: str | None = Header(default=None),
    q: str = "",
    limit: int = Query(default=500, ge=1, le=1000),
    before: int = Query(default=0, ge=0),
    after: int = Query(default=0, ge=0),
    day_from: str = "",
    day_to: str = "",
    device: str | None = Query(default=None),
    video: int = Query(default=0, ge=0),
    bucket: str = "",
    checked: str = "",
    reader: str = "",
) -> dict[str, object]:
    _auth(authorization)
    init_db(settings.video_db_path)
    chosen = _filters(q, day_from, day_to, device, video, bucket, checked, reader)
    page = result_page(settings.video_db_path, q, limit, before, after, filters=chosen)
    items = page["items"]
    page["count"] = len(items) if isinstance(items, list) else 0
    return page


@router.get("/v1/results/grade")
def results_grade(
    authorization: str | None = Header(default=None),
    limit: int = Query(default=200, ge=1, le=500),
) -> dict[str, object]:
    """Độ chắc của các dòng mới nhất. Không quét cả bảng."""
    _auth(authorization)
    init_db(settings.video_db_path)
    return recent_grades(settings.video_db_path, limit)


@router.get("/v1/results/summary")
def results_board(
    authorization: str | None = Header(default=None),
    q: str = "",
    day_from: str = "",
    day_to: str = "",
    device: str | None = Query(default=None),
    video: int = Query(default=0, ge=0),
    bucket: str = "",
    checked: str = "",
    reader: str = "",
) -> dict[str, object]:
    """Tổng hợp mọi dòng khớp bộ lọc, kèm danh sách máy quét để chọn."""
    _auth(authorization)
    init_db(settings.video_db_path)
    chosen = _filters(q, day_from, day_to, device, video, bucket, checked, reader)
    return result_summary(settings.video_db_path, chosen)


@router.post("/v1/results/import")
async def results_import(
    authorization: str | None = Header(default=None),
    file: UploadFile = File(...),
) -> dict[str, int]:
    """Nạp file Excel hoặc CSV vào bảng kết quả. Không ghi số, tên hay tên file ra nhật ký."""
    _auth(authorization)
    payload = await file.read(IMPORT_MAX_BYTES + 1)
    try:
        rows = parse_import(payload, file.filename or "")
        outcome = await run_in_threadpool(import_results, settings.video_db_path, rows)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    print(
        "Nạp kết quả: thêm {added}, cập nhật {updated}, bỏ qua {skipped}, không hợp lệ {invalid}.".format(**outcome),
        flush=True,
    )
    return outcome


EXPORT_TICKET = "export-ticket"
MISSING_TICKET = "missing-ticket"


@router.post("/v1/results/export/ticket")
def export_ticket(authorization: str | None = Header(default=None)) -> dict[str, str]:
    """Vé tải file Excel. Bộ lọc gửi kèm trên đường dẫn tải, vé chỉ cho biết ai được tải."""
    _auth(authorization)
    return {"url": f"/v1/results/export/{make_ticket(time.time(), EXPORT_TICKET)}"}


@router.get("/v1/results/export/{ticket}")
def export_download(
    ticket: str,
    q: str = "",
    day_from: str = "",
    day_to: str = "",
    device: str | None = Query(default=None),
    video: int = Query(default=0, ge=0),
    bucket: str = "",
    checked: str = "",
    reader: str = "",
) -> Response:
    if not ticket_ok(ticket, time.time(), EXPORT_TICKET):
        raise HTTPException(status_code=404, detail="Liên kết tải đã hết hạn. Bấm tải Excel lại.")
    init_db(settings.video_db_path)
    chosen = _filters(q, day_from, day_to, device, video, bucket, checked, reader)
    payload = export_xlsx(settings.video_db_path, chosen)
    stamp = time.strftime("%Y%m%d-%H%M")
    filename = f"toan-bo-ket-qua-{stamp}.xlsx" if chosen.empty() else f"ket-qua-{stamp}.xlsx"
    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


class BoardLogin(BaseModel):
    password: str = Field(min_length=1, max_length=100)


class SessionBody(BaseModel):
    token: str = Field(min_length=1, max_length=200)


@router.post("/v1/phien")
def open_session(body: SessionBody, response: Response, request: Request) -> dict[str, bool]:
    """Vào trang điều khiển. Cookie không đưa mã trang cho trang web khác."""
    key = client_key(request)
    if auth_is_limited(settings.video_db_path, "page", key):
        raise HTTPException(status_code=429, detail="Thử lại sau vài phút.")
    if not _bearer_matches(f"Bearer {body.token}"):
        note_auth_failure(settings.video_db_path, "page", key)
        raise HTTPException(status_code=401, detail="Mã trang không đúng.")
    clear_auth_failures(settings.video_db_path, "page", key)
    apply_page_cookie(response, request)
    return {"ok": True}


@router.post("/v1/phien/xong")
def close_session(response: Response) -> dict[str, bool]:
    response.delete_cookie(PAGE_COOKIE, path="/")
    return {"ok": True}


@router.post("/v1/bang/login")
def board_login(body: BoardLogin, response: Response, request: Request) -> dict[str, bool]:
    """Đăng nhập link bảng khách. Cookie chỉ mở ba cột, không mở trang điều khiển."""
    key = client_key(request)
    if auth_is_limited(settings.video_db_path, "board", key):
        raise HTTPException(status_code=429, detail="Thử lại sau vài phút.")
    if not password_ok(body.password):
        note_auth_failure(settings.video_db_path, "board", key)
        reject_password()
    clear_auth_failures(settings.video_db_path, "board", key)
    apply_cookie(response, request)
    return {"ok": True}


@router.post("/v1/bang/logout")
def board_logout(response: Response) -> dict[str, bool]:
    clear_cookie(response)
    return {"ok": True}


@router.get("/v1/bang/rows")
def board_rows(
    bang_khach: str | None = Cookie(default=None),
    q: str = "",
    before: int = Query(default=0, ge=0),
) -> dict[str, object]:
    """Danh sách khách đang hiện, chỉ ba cột. Ghép các cụm thì đủ 100%."""
    require_board(bang_khach)
    init_db(settings.video_db_path)
    return customer_page(settings.video_db_path, q.strip(), offset=before)


@router.get("/v1/results/missing")
def missing(authorization: str | None = Header(default=None)) -> dict[str, object]:
    """Số video còn số chưa mở hồ sơ. Không kèm số điện thoại."""
    _auth(authorization)
    init_db(settings.video_db_path)
    items = missing_videos(settings.video_db_path)
    return {"items": items, "unopened": sum(int(item["unopened"]) for item in items)}


@router.get("/v1/results/coverage")
def coverage(
    authorization: str | None = Header(default=None),
    span: str = Query(default="all"),
) -> dict[str, object]:
    """span=today đếm dòng ghi trong ngày. span=all đếm mọi dòng."""
    _auth(authorization)
    init_db(settings.video_db_path)
    return coverage_counts(settings.video_db_path, span="today" if span == "today" else "all")


@router.post("/v1/results/missing/ticket")
def missing_ticket(authorization: str | None = Header(default=None)) -> dict[str, str]:
    _auth(authorization)
    return {"url": f"/v1/results/missing/{make_ticket(time.time(), MISSING_TICKET)}"}


@router.get("/v1/results/missing/{ticket}")
def missing_download(ticket: str, video: int = Query(default=0, ge=0)) -> Response:
    if not ticket_ok(ticket, time.time(), MISSING_TICKET):
        raise HTTPException(status_code=404, detail="Liên kết tải đã hết hạn. Bấm lấy số chưa mở lại.")
    init_db(settings.video_db_path)
    payload = missing_text(settings.video_db_path, video)
    filename = f"so-chua-mo-{video}.txt" if video else "so-chua-mo.txt"
    return Response(
        content=payload.encode("utf-8"),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


class WebhookBody(BaseModel):
    url: str = ""
    include_old: bool = False


@router.get("/v1/webhook")
def webhook_get(authorization: str | None = Header(default=None)) -> dict[str, object]:
    _auth(authorization)
    init_db(settings.video_db_path)
    return webhook_settings(settings.video_db_path)


@router.post("/v1/webhook")
def webhook_save(body: WebhookBody, authorization: str | None = Header(default=None)) -> dict[str, object]:
    _auth(authorization)
    init_db(settings.video_db_path)
    try:
        save_webhook(settings.video_db_path, body.url, body.include_old)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return webhook_settings(settings.video_db_path)


@router.post("/v1/webhook/test")
def webhook_try(body: WebhookBody, authorization: str | None = Header(default=None)) -> dict[str, bool]:
    _auth(authorization)
    try:
        test_webhook(body.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=502, detail=f"Địa chỉ không nhận: {str(exc)[:200]}") from exc
    return {"ok": True}


class ApiKeyBody(BaseModel):
    name: str = ""


@router.get("/v1/api-keys")
def api_keys(authorization: str | None = Header(default=None)) -> dict[str, object]:
    _auth(authorization)
    init_db(settings.video_db_path)
    return {"items": list_api_keys(settings.video_db_path)}


@router.post("/v1/api-keys")
def api_key_create(body: ApiKeyBody, authorization: str | None = Header(default=None)) -> dict[str, object]:
    _auth(authorization)
    init_db(settings.video_db_path)
    return create_api_key(settings.video_db_path, body.name)


@router.post("/v1/api-keys/{key_id}/revoke")
def api_key_revoke(key_id: int, authorization: str | None = Header(default=None)) -> dict[str, bool]:
    _auth(authorization)
    init_db(settings.video_db_path)
    if not revoke_api_key(settings.video_db_path, key_id):
        raise HTTPException(status_code=404, detail="Khoá không có hoặc đã thu hồi.")
    return {"ok": True}


def _api_key_auth(authorization: str | None, api_key: str | None) -> None:
    """Khoá API chỉ mở hai đường đọc bên dưới, không mở trang, tải lên hay sao lưu."""
    key = api_key or (authorization[7:] if authorization and authorization.startswith("Bearer ") else "")
    init_db(settings.video_db_path)
    if not key or not api_key_ok(settings.video_db_path, key):
        raise HTTPException(status_code=401, detail="Khoá API không đúng hoặc đã thu hồi.")


@router.get("/v1/api/results")
def api_results(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
    after_id: int = Query(default=0, ge=0),
    limit: int = Query(default=1000, ge=1, le=5000),
) -> dict[str, object]:
    """Dòng đã lưu đủ số, tên, @id có id lớn hơn after_id, tăng dần. Gọi lại với next_after_id để lấy tiếp."""
    _api_key_auth(authorization, x_api_key)
    items = saved_rows_after(settings.video_db_path, after_id, limit)
    return {"items": items, "next_after_id": items[-1]["id"] if items else after_id, "done": len(items) < limit}


@router.get("/v1/api/stats")
def api_stats(authorization: str | None = Header(default=None), x_api_key: str | None = Header(default=None)) -> dict[str, object]:
    _api_key_auth(authorization, x_api_key)
    body = stats(settings.video_db_path)
    return {key: body[key] for key in ("saved", "review", "unopened", "queued", "done", "error")}


@router.post("/v1/backup/ticket")
def backup_ticket(authorization: str | None = Header(default=None)) -> dict[str, str]:
    _auth(authorization)
    return {"url": f"/v1/backup/{make_ticket(time.time())}"}


@router.get("/v1/backup/{ticket}")
def backup_download(ticket: str) -> StreamingResponse:
    if not ticket_ok(ticket, time.time()):
        raise HTTPException(status_code=404, detail="Liên kết tải đã hết hạn. Bấm sao lưu lại.")
    init_db(settings.video_db_path)

    def chunks():
        compressor = zlib.compressobj(6, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
        first = True
        for line in iter_backup(settings.video_db_path):
            payload = line.encode("utf-8")
            if first:
                payload = b"\xef\xbb\xbf" + payload
                first = False
            data = compressor.compress(payload)
            if data:
                yield data
        tail = compressor.flush()
        if tail:
            yield tail

    filename = time.strftime("sao-luu-danh-ba-%Y%m%d-%H%M.csv.gz")
    return StreamingResponse(
        chunks(),
        media_type="application/gzip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/v1/pc/reader")
def pc_reader_manifest(authorization: str | None = Header(default=None)) -> dict[str, object]:
    _pc_auth(authorization)
    return reader_manifest()


@router.get("/v1/pc/reader.zip")
def pc_reader_zip(authorization: str | None = Header(default=None)) -> Response:
    _pc_auth(authorization)
    digest = code_sha256()
    return Response(
        content=reader_zip(),
        media_type="application/zip",
        headers={
            "X-Reader-Sha256": digest,
            "Cache-Control": "no-cache",
        },
    )


@router.get("/v1/pc/weights")
def pc_weights(authorization: str | None = Header(default=None)) -> FileResponse:
    _pc_auth(authorization)
    info = weights_info()
    path = weights_file()
    if info is None or not path.is_file():
        raise HTTPException(status_code=404, detail="Máy chủ không có bộ đọc dấu.")
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename="vgg_transformer.pth",
        headers={"X-Weights-Sha256": str(info["sha256"]), "Cache-Control": "no-cache"},
    )


@router.get("/v1/pc/tessdata.zip")
def pc_tessdata(authorization: str | None = Header(default=None)) -> Response:
    _pc_auth(authorization)
    payload = tessdata_zip()
    if payload is None:
        raise HTTPException(status_code=404, detail="Máy chủ không có bộ chữ riêng.")
    return Response(content=payload, media_type="application/zip", headers={"Cache-Control": "no-cache"})


@router.get("/v1/pc/tessdata-default.zip")
def pc_tessdata_default(authorization: str | None = Header(default=None)) -> Response:
    _pc_auth(authorization)
    payload = default_tessdata_zip()
    if payload is None:
        raise HTTPException(status_code=404, detail="Máy chủ không có bộ chữ mặc định.")
    return Response(content=payload, media_type="application/zip", headers={"Cache-Control": "no-cache"})


@router.get("/v1/pc/open.ps1")
def pc_open_script(authorization: str | None = Header(default=None)) -> Response:
    _pc_auth(authorization)
    return Response(
        content=open_script_bytes(),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/v1/pc/tools/{name}")
def pc_tool(name: str, authorization: str | None = Header(default=None)) -> FileResponse:
    _pc_auth(authorization)
    filename = PC_TOOL_FILES.get(name)
    if filename is None or "/" in filename or "\\" in filename:
        raise HTTPException(status_code=404, detail="Không có bộ cài này.")
    path = settings.data_dir / "pc-tools" / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Máy chủ chưa có bộ cài này.")
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=name,
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/v1/pc/connector/version")
def pc_connector_version(authorization: str | None = Header(default=None)) -> dict[str, object]:
    _pc_auth(authorization)
    manifest = reader_manifest()
    return {"version": int(manifest["version"]), "sha256": connector_template_sha256()}


@router.get("/v1/pc/connector.py")
def pc_connector_script(request: Request, authorization: str | None = Header(default=None)) -> Response:
    token = _pc_token(_pc_auth(authorization))
    if not token:
        raise HTTPException(status_code=404, detail="Chưa có mã trang.")
    return Response(
        content=connector_bytes(_public_base(request), token),
        media_type="text/x-python",
        headers={"Cache-Control": "no-cache", "Content-Disposition": 'attachment; filename="ghiam-pc.py"'},
    )


@router.post("/v1/pc/ticket")
def pc_ticket(request: Request, authorization: str | None = Header(default=None)) -> dict[str, str]:
    _auth(authorization)
    if not _page_token():
        raise HTTPException(status_code=404, detail="Chưa có mã trang.")
    path = f"/v1/pc/package/{make_ticket(time.time(), PC_TICKET, PC_TICKET_SECONDS)}"
    return {"url": path, "link": f"{_public_base(request)}{path}"}


@router.get("/v1/pc/package/{ticket}")
def pc_package(ticket: str, request: Request) -> Response:
    if not ticket_ok(ticket, time.time(), PC_TICKET):
        raise HTTPException(status_code=404, detail="Liên kết tải đã hết hạn. Bấm tải lại.")
    token = _page_token()
    if not token:
        raise HTTPException(status_code=404, detail="Chưa có mã trang.")
    return Response(
        content=launcher_bytes(_public_base(request), token),
        media_type="application/octet-stream",
        headers={"Content-Disposition": 'attachment; filename="ghiam-pc.bat"', "Cache-Control": "no-cache"},
    )


@router.get("/v1/pc/launcher.bat")
def pc_launcher(request: Request, authorization: str | None = Header(default=None)) -> Response:
    """File mở PC với đúng mã PC đang dùng. PC chép file này vào Startup khi trang bật tự chạy."""
    token = _pc_token(_pc_auth(authorization))
    if not token:
        raise HTTPException(status_code=404, detail="Chưa có mã trang.")
    return Response(
        content=launcher_bytes(_public_base(request), token),
        media_type="application/octet-stream",
        headers={"Content-Disposition": 'attachment; filename="ghiam-pc.bat"', "Cache-Control": "no-cache"},
    )


@router.get("/v1/pc/join/{code}")
def pc_join(code: str, request: Request) -> Response:
    """Link mời không hết hạn. Thu hồi mã mời thì link này và các PC dùng nó cùng ngừng."""
    init_db(settings.video_db_path)
    if len(code) > 64 or not invite_open(settings.video_db_path, code):
        raise HTTPException(status_code=404, detail="Mã mời không còn dùng được. Xin mã mời mới.")
    return Response(
        content=launcher_bytes(_public_base(request), _invite_token(code)),
        media_type="application/octet-stream",
        headers={"Content-Disposition": 'attachment; filename="ghiam-pc.bat"', "Cache-Control": "no-cache"},
    )


@router.post("/v1/pc/status")
def pc_status(body: PcStatusBody, authorization: str | None = Header(default=None)) -> dict[str, object]:
    """PC báo đang cài, đang đọc thử, đang chờ RAM hay ổ đĩa. Trả về điều trang đặt cho PC đó."""
    invite = _pc_auth(authorization)
    init_db(settings.video_db_path)
    return pc_checkin(
        settings.video_db_path,
        body.name,
        state=body.state,
        message=body.message,
        version=body.version,
        invite=invite,
    )


@router.post("/v1/pc/claim")
def pc_claim(body: PcClaimBody, authorization: str | None = Header(default=None)) -> dict[str, object]:
    invite = _pc_auth(authorization)
    init_db(settings.video_db_path)
    control = pc_checkin(settings.video_db_path, body.name, version=body.version, invite=invite)
    if control["wait"]:
        return {"video": None, **control}
    job = claim_pc(settings.video_db_path, body.name)
    if job is not None:
        print(f"PC nhận video {job['id']}.", flush=True)
    elif not pc_holding(settings.video_db_path, body.name):
        pc_checkin(settings.video_db_path, body.name, state="idle", invite=invite)
    return {"video": job, **control}


@router.post("/v1/pc/wait")
async def pc_wait(body: PcWaitBody, authorization: str | None = Header(default=None)) -> dict[str, object]:
    """PC nghỉ tại đây khi chưa có video. Có video, hoặc trang đổi lệnh, thì trả lời ngay.

    Không nhận video trong lúc chờ, để nhiều PC cùng nghỉ vẫn chỉ một máy nhận được video.
    """
    invite = _pc_auth(authorization)
    init_db(settings.video_db_path)
    seconds = min(25.0, max(0.0, float(body.seconds)))
    await run_in_threadpool(
        pc_checkin,
        settings.video_db_path,
        body.name,
        version=body.version,
        invite=invite,
    )
    started = await run_in_threadpool(pc_gate, settings.video_db_path, body.name)
    deadline = time.monotonic() + seconds
    while True:
        gate = await run_in_threadpool(pc_gate, settings.video_db_path, body.name)
        ready = gate["wait"] == "" and await run_in_threadpool(
            pc_queue_ready, settings.video_db_path, body.name
        )
        changed = gate["wait"] != started["wait"]
        if ready or changed or time.monotonic() >= deadline:
            if (
                not ready
                and gate["wait"] == ""
                and not await run_in_threadpool(pc_holding, settings.video_db_path, body.name)
            ):
                await run_in_threadpool(pc_mark_idle, settings.video_db_path, body.name)
            return {"ready": ready, **gate}
        await asyncio.sleep(0.25)


@router.post("/v1/pc/videos/{video_id}/heartbeat")
def pc_heartbeat(video_id: int, body: PcLeaseBody, authorization: str | None = Header(default=None)) -> dict[str, bool]:
    _pc_auth(authorization)
    if not touch_pc(settings.video_db_path, video_id, body.lease, body.stage, body.done, body.total):
        raise HTTPException(status_code=409, detail="Video không còn dành cho PC này.")
    return {"ok": True}


@router.post("/v1/pc/heartbeats")
def pc_heartbeats(body: PcBeatsBody, authorization: str | None = Header(default=None)) -> dict[str, object]:
    """Một nhịp cho mọi video đang chờ trên PC, thay vì một yêu cầu cho từng video."""
    _pc_auth(authorization)
    lost = touch_pc_many(
        settings.video_db_path,
        [(item.id, item.lease, item.stage, item.done, item.total) for item in body.items],
    )
    return {"ok": True, "lost": lost}


@router.get("/v1/pc/videos/{video_id}/file")
def pc_file(
    video_id: int,
    x_ghiam_lease: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> FileResponse:
    """Phiếu đọc nằm trong header, không nằm trên đường dẫn, để log không giữ phiếu."""
    _pc_auth(authorization)
    lease = (x_ghiam_lease or "").strip()
    path = pc_video_path(settings.video_db_path, video_id, lease, settings.video_dir)
    if path is None:
        raise HTTPException(status_code=409, detail="Video không còn dành cho PC này.")
    return FileResponse(path, media_type="video/mp4", filename=f"{video_id}.mp4")


@router.post("/v1/pc/videos/{video_id}/release")
def pc_release(video_id: int, body: PcReleaseBody, authorization: str | None = Header(default=None)) -> dict[str, bool]:
    _pc_auth(authorization)
    if body.reason == "disk":
        reason = "disk"
    elif body.reason == "return":
        reason = "return"
    else:
        reason = "fail"
    return {"ok": release_pc(settings.video_db_path, video_id, body.lease, reason, body.error)}


@router.post("/v1/pc/videos/{video_id}/result")
def pc_result(video_id: int, body: PcResultBody, authorization: str | None = Header(default=None)) -> dict[str, object]:
    _pc_auth(authorization)
    init_db(settings.video_db_path)
    try:
        table = table_from_payload({"rows": body.rows, "review": body.review, "unopened": body.unopened})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    saved = finish(settings.video_db_path, video_id, table, lease=body.lease, sights=body.sights)
    if not saved:
        raise HTTPException(status_code=409, detail="Video không còn dành cho PC này.")
    record_pc_result(settings.video_db_path, video_id, body.download_s, body.read_s)
    print(
        f"PC xong video {video_id}: {len(table.rows)} hàng đủ, {len(table.review)} cần xem, {len(table.unopened)} chưa mở hồ sơ.",
        flush=True,
    )
    return {"ok": True, "rows": len(table.rows), "review": len(table.review), "unopened": len(table.unopened)}


def _invite_view(item: dict[str, object], base: str) -> dict[str, object]:
    view = dict(item)
    view["link"] = "" if item.get("revoked_at") else f"{base}/v1/pc/join/{item['code']}"
    return view


@router.get("/v1/pcs")
def pcs(request: Request, authorization: str | None = Header(default=None)) -> dict[str, object]:
    _auth(authorization)
    init_db(settings.video_db_path)
    base = _public_base(request)
    return {
        "items": list_pcs(settings.video_db_path),
        "invites": [_invite_view(item, base) for item in list_invites(settings.video_db_path)],
    }


@router.post("/v1/pcs/update")
def pcs_update(body: PcUpdateBody, authorization: str | None = Header(default=None)) -> dict[str, bool]:
    _auth(authorization)
    init_db(settings.video_db_path)
    try:
        changed = update_pc(
            settings.video_db_path,
            body.name,
            paused=body.paused,
            schedule=body.schedule,
            autostart=body.autostart,
            enable=body.enable,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Giờ đọc ghi dạng 22:00-06:00, nhiều khoảng cách nhau bằng dấu phẩy.") from exc
    if not changed:
        raise HTTPException(status_code=404, detail="Không có PC này.")
    return {"ok": True}


@router.post("/v1/pcs/forget")
def pcs_forget(body: PcNameBody, authorization: str | None = Header(default=None)) -> dict[str, bool]:
    _auth(authorization)
    init_db(settings.video_db_path)
    if not forget_pc(settings.video_db_path, body.name):
        raise HTTPException(status_code=409, detail="PC đang nối hoặc đang đọc. Đóng cửa sổ trên PC đó rồi bỏ.")
    return {"ok": True}


@router.post("/v1/pc/invites")
def pc_invite_create(body: InviteBody, request: Request, authorization: str | None = Header(default=None)) -> dict[str, object]:
    _auth(authorization)
    init_db(settings.video_db_path)
    if not _page_token():
        raise HTTPException(status_code=404, detail="Chưa có mã trang.")
    return _invite_view(create_invite(settings.video_db_path, body.label), _public_base(request))


@router.post("/v1/pc/invites/{invite_id}/revoke")
def pc_invite_revoke(invite_id: int, authorization: str | None = Header(default=None)) -> dict[str, bool]:
    _auth(authorization)
    init_db(settings.video_db_path)
    if not revoke_invite(settings.video_db_path, invite_id):
        raise HTTPException(status_code=404, detail="Mã mời không có hoặc đã thu hồi.")
    return {"ok": True}
