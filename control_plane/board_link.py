"""Link bảng khách: số điện thoại, ID TikTok và tên. Khóa bằng mật khẩu, không dùng mã trang."""

from __future__ import annotations

import hashlib
import hmac
import os
import time

from fastapi import HTTPException
from fastapi.responses import Response

from control_plane.settings import settings
from control_plane.video_store import ResultFilter, result_page

BOARD_COOKIE = "bang_khach"
BOARD_SECONDS = 7 * 24 * 3600
_LOGIN_ERROR = "Mật khẩu không đúng."
_LOCKED = "Cần đăng nhập."


def board_password() -> str:
    """Mật khẩu link bảng khách. Mặc định 123456 khi chưa đặt biến môi trường."""
    chosen = os.environ.get("BOARD_PASSWORD", "123456")
    return chosen or "123456"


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


def customer_page(db_path, query: str, limit: int, before: int) -> dict[str, object]:
    """Các dòng đang hiện, chỉ ba cột khách. Mỗi @id một lần, theo quy tắc bảng kết quả."""
    page = result_page(
        db_path,
        "",
        limit,
        before,
        filters=ResultFilter(query=query),
    )
    raw = page["items"]
    items: list[dict[str, str]] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            items.append(
                {
                    "phone": str(item.get("phone") or ""),
                    "username": str(item.get("username") or ""),
                    "name": str(item.get("name") or ""),
                }
            )
    return {"items": items, "total": page["total"], "before": page["before"]}
