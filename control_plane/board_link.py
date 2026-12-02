"""Link bảng khách: số điện thoại, ID TikTok và tên. Khóa bằng mật khẩu, không dùng mã trang."""

from __future__ import annotations

import hashlib
import hmac
import os
import time

from fastapi import HTTPException, Request
from fastapi.responses import Response

from control_plane.settings import settings
from control_plane.phone_vn import normalize_vn
from control_plane.video_store import ResultFilter, connect, iter_results, username_key

BOARD_COOKIE = "bang_khach"
BOARD_SECONDS = 7 * 24 * 3600
_LOGIN_ERROR = "Mật khẩu không đúng."
_NEED_PASSWORD = "Bảng khách cần BOARD_PASSWORD."
_LOCKED = "Cần đăng nhập."


def board_password() -> str:
    """Mật khẩu link bảng khách. Không có mật khẩu mặc định."""
    return os.environ.get("BOARD_PASSWORD", "").strip()


def board_password_is_default() -> bool:
    chosen = board_password()
    return not chosen or chosen == "123456"


def password_ok(given: str) -> bool:
    expected = board_password()
    if not expected or not given:
        return False
    return hmac.compare_digest(
        hashlib.sha256(expected.encode()).digest(),
        hashlib.sha256(str(given).encode()).digest(),
    )


def client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    host = forwarded or (request.client.host if request.client else "")
    return host or "unknown"


def _secret() -> bytes:
    """Cookie gắn với mã máy chủ và mật khẩu hiện tại. Đổi mật khẩu thì cookie cũ hết hiệu lực."""
    token = settings.token or ""
    password = board_password()
    if not token or not password:
        return b""
    return hashlib.sha256(f"bang-khach:{token}:{password}".encode()).digest()


def cookie_value(now: float | None = None) -> str:
    secret = _secret()
    if not secret:
        raise HTTPException(status_code=401, detail="Chưa đặt CONTROL_TOKEN.")
    expiry = int(now if now is not None else time.time()) + BOARD_SECONDS
    body = str(expiry).encode()
    signature = hmac.new(secret, body, hashlib.sha256).hexdigest()
    return f"{expiry}.{signature}"


def cookie_ok(value: str | None, now: float | None = None) -> bool:
    secret = _secret()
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
    moment = now if now is not None else time.time()
    return expiry >= int(moment)


def apply_cookie(response: Response, request: Request | None = None, now: float | None = None) -> None:
    https = False
    if request is not None:
        proto = request.headers.get("x-forwarded-proto") or request.url.scheme
        https = proto == "https"
    response.set_cookie(
        BOARD_COOKIE,
        cookie_value(now),
        max_age=BOARD_SECONDS,
        httponly=True,
        samesite="lax",
        secure=https,
        path="/",
    )


def clear_cookie(response: Response) -> None:
    response.delete_cookie(BOARD_COOKIE, path="/")


def require_board(value: str | None) -> None:
    if not cookie_ok(value):
        raise HTTPException(status_code=401, detail=_LOCKED)


def reject_password() -> None:
    if not board_password():
        raise HTTPException(status_code=401, detail=_NEED_PASSWORD)
    raise HTTPException(status_code=401, detail=_LOGIN_ERROR)


_BOARD_TTL = 5.0
_BOARD_CACHE: dict[tuple[str, str, str], tuple[float, list[dict[str, str]]]] = {}


def _board_revision(db_path) -> str:
    with connect(db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(MAX(id), 0) AS id, COALESCE(MAX(updated_at), '') AS updated FROM results"
        ).fetchone()
    return f"{int(row['n'])}|{int(row['id'])}|{row['updated']}"


def _board_rows(db_path, query: str) -> list[dict[str, str]]:
    """Mỗi số một lần. Cùng @id mà khác số thì giữ cả hai và đánh dấu."""
    seen_phones: set[str] = set()
    user_phones: dict[str, set[str]] = {}
    kept: list[dict[str, str]] = []
    for item in iter_results(db_path, ResultFilter(query=query)):
        phone = str(item.get("phone") or "")
        username = str(item.get("username") or "")
        user_key = username_key(username)
        digits = normalize_vn(phone) or "".join(ch for ch in phone if ch.isdigit())
        if digits and digits in seen_phones:
            continue
        row = {"phone": phone, "username": username, "name": str(item.get("name") or ""), "_user": user_key, "_digits": digits}
        kept.append(row)
        if digits:
            seen_phones.add(digits)
            if user_key:
                user_phones.setdefault(user_key, set()).add(digits)
    visible: list[dict[str, str]] = []
    for row in kept:
        user_key = str(row.pop("_user") or "")
        digits = str(row.pop("_digits") or "")
        if user_key and not digits and user_phones.get(user_key):
            continue
        if user_key and len(user_phones.get(user_key, ())) > 1:
            row["note"] = "@id này gắn với nhiều số"
        visible.append(row)
    visible.reverse()
    return visible


def customer_page(db_path, query: str, offset: int = 0, limit: int = 500) -> dict[str, object]:
    """Mỗi số một lần. Cụm sau cắt từ danh sách vừa gom, không đọc lại cả bảng trong vài giây."""
    page_size = max(1, min(int(limit), 500))
    start = max(0, int(offset))
    revision = _board_revision(db_path)
    key = (str(db_path), query, revision)
    now = time.monotonic()
    cached = _BOARD_CACHE.get(key)
    if cached is not None and now - cached[0] < _BOARD_TTL:
        kept = cached[1]
    else:
        kept = _board_rows(db_path, query)
        if len(_BOARD_CACHE) > 8:
            _BOARD_CACHE.clear()
        _BOARD_CACHE[key] = (now, kept)
    page = kept[start : start + page_size]
    next_offset = start + len(page)
    done = next_offset >= len(kept)
    return {
        "items": page,
        "total": len(kept),
        "before": 0 if done else next_offset,
        "complete": done,
    }
