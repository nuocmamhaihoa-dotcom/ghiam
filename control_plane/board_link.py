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
from control_plane.video_store import ResultFilter, iter_results, username_key

BOARD_COOKIE = "bang_khach"
BOARD_SECONDS = 7 * 24 * 3600
_LOGIN_ERROR = "Mật khẩu không đúng."
_NEED_PASSWORD = "Bảng khách cần BOARD_PASSWORD."
_LOCKED = "Cần đăng nhập."
_TOO_MANY = "Thử lại sau vài phút."
_WINDOW_SECONDS = 600
_MAX_TRIES = 8
_TRIES: dict[str, list[float]] = {}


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


def too_many_tries(key: str, now: float | None = None) -> bool:
    moment = time.time() if now is None else now
    recent = [item for item in _TRIES.get(key, []) if moment - item < _WINDOW_SECONDS]
    _TRIES[key] = recent[-_MAX_TRIES:]
    return len(recent) >= _MAX_TRIES


def note_failure(key: str, now: float | None = None) -> None:
    moment = time.time() if now is None else now
    recent = [item for item in _TRIES.get(key, []) if moment - item < _WINDOW_SECONDS]
    recent.append(moment)
    _TRIES[key] = recent[-_MAX_TRIES:]


def clear_tries(key: str) -> None:
    _TRIES.pop(key, None)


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


def customer_page(db_path, query: str, offset: int = 0, limit: int = 500) -> dict[str, object]:
    """Mỗi @id và mỗi số một lần. Trang trả từng cụm, dòng mới ở trên, đủ khi ghép hết các cụm."""
    page_size = max(1, min(int(limit), 500))
    start = max(0, int(offset))
    seen_users: set[str] = set()
    seen_phones: set[str] = set()
    kept: list[dict[str, str]] = []
    for item in iter_results(db_path, ResultFilter(query=query)):
        phone = str(item.get("phone") or "")
        username = str(item.get("username") or "")
        user_key = username_key(username)
        digits = normalize_vn(phone) or "".join(ch for ch in phone if ch.isdigit())
        if user_key and user_key in seen_users:
            continue
        if digits and digits in seen_phones:
            continue
        if user_key:
            seen_users.add(user_key)
        if digits:
            seen_phones.add(digits)
        kept.append(
            {
                "phone": phone,
                "username": username,
                "name": str(item.get("name") or ""),
            }
        )
    kept.reverse()
    page = kept[start : start + page_size]
    next_offset = start + len(page)
    done = next_offset >= len(kept)
    return {
        "items": page,
        "total": len(kept),
        "before": 0 if done else next_offset,
        "complete": done,
    }
