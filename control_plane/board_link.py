"""Link bảng khách: số điện thoại, ID TikTok và tên. Khóa bằng mật khẩu, không dùng mã trang."""

from __future__ import annotations

import hashlib
import hmac
import os
import time

from fastapi import HTTPException
from fastapi.responses import Response

from control_plane.settings import settings
from control_plane.phone_vn import normalize_vn
from control_plane.video_store import ResultFilter, iter_results, username_key

BOARD_COOKIE = "bang_khach"
BOARD_SECONDS = 7 * 24 * 3600
_LOGIN_ERROR = "Mật khẩu không đúng."
_LOCKED = "Cần đăng nhập."
_DEFAULT_BOARD_PASSWORD = "123456"


def board_password() -> str:
    """Mật khẩu link bảng khách. Mặc định 123456 khi chưa đặt biến môi trường."""
    chosen = os.environ.get("BOARD_PASSWORD", "").strip()
    if chosen:
        return chosen
    enforce = os.environ.get("CONTROL_ENFORCE_SECRETS", "").strip().lower()
    if enforce in {"1", "true", "yes", "on"}:
        raise RuntimeError(
            "Bảng khách cần BOARD_PASSWORD khi CONTROL_ENFORCE_SECRETS bật."
        )
    return _DEFAULT_BOARD_PASSWORD


def board_password_is_default() -> bool:
    chosen = os.environ.get("BOARD_PASSWORD", "").strip()
    return not chosen or chosen == _DEFAULT_BOARD_PASSWORD


def password_ok(given: str) -> bool:
    expected = hashlib.sha256(board_password().encode()).digest()
    actual = hashlib.sha256(str(given).encode()).digest()
    return hmac.compare_digest(expected, actual)


def _secret() -> bytes:
    material = (settings.token or "bang").encode()
    return hashlib.sha256(b"bang-khach:" + material).digest()


def cookie_value(now: float | None = None) -> str:
    expiry = int(now if now is not None else time.time()) + BOARD_SECONDS
    body = str(expiry).encode()
    signature = hmac.new(_secret(), body, hashlib.sha256).hexdigest()
    return f"{expiry}.{signature}"


def cookie_ok(value: str | None, now: float | None = None) -> bool:
    if not value or "." not in value:
        return False
    expiry_text, signature = value.split(".", 1)
    try:
        expiry = int(expiry_text)
    except ValueError:
        return False
    expected = hmac.new(_secret(), expiry_text.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return False
    moment = now if now is not None else time.time()
    return expiry >= int(moment)


def apply_cookie(response: Response, now: float | None = None) -> None:
    response.set_cookie(
        BOARD_COOKIE,
        cookie_value(now),
        max_age=BOARD_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
    )


def clear_cookie(response: Response) -> None:
    response.delete_cookie(BOARD_COOKIE, path="/")


def require_board(value: str | None) -> None:
    if not cookie_ok(value):
        raise HTTPException(status_code=401, detail=_LOCKED)


def reject_password() -> None:
    raise HTTPException(status_code=401, detail=_LOGIN_ERROR)


def customer_page(db_path, query: str) -> dict[str, object]:
    """Mọi dòng đang hiện, không chia trang. Mỗi @id và mỗi số một lần, dòng mới ở trên."""
    seen_users: set[str] = set()
    seen_phones: set[str] = set()
    items: list[dict[str, str]] = []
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
        items.append(
            {
                "phone": phone,
                "username": username,
                "name": str(item.get("name") or ""),
            }
        )
    items.reverse()
    return {"items": items, "total": len(items), "before": 0, "complete": True}
