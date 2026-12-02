"""Soát độ chắc của dòng mới đọc, không đụng bộ đọc video.

Chỉ nhìn một mẫu dòng mới nhất. Không quét cả bảng kết quả, nên trang vẫn nhẹ
khi danh sách đã có hàng trăm nghìn dòng.
"""

from __future__ import annotations

import re
from pathlib import Path

from control_plane.video_store import connect, init_db, username_key

RECENT_GRADE_LIMIT = 200
_USER = re.compile(r"^@[A-Za-z0-9._]{2,24}$")
_WEAK_REASONS = ("Số không đủ 10 số", "@id lệch", "Tên không có chữ")


def phone_digits(phone: str) -> str:
    return "".join(ch for ch in str(phone or "") if ch.isdigit())


def phone_sure(phone: str) -> bool:
    """Số di động Việt Nam: 10 số bắt đầu bằng 0, hoặc 84 rồi 9 số."""
    digits = phone_digits(phone)
    if len(digits) == 11 and digits.startswith("84"):
        digits = "0" + digits[2:]
    return len(digits) == 10 and digits.startswith("0")


def username_sure(username: str) -> bool:
    text = "".join(str(username or "").split())
    return _USER.fullmatch(text) is not None


def name_sure(name: str) -> bool:
    text = " ".join(str(name or "").split())
    letters = sum(1 for ch in text if ch.isalpha())
    return letters >= 2


def grade_row(phone: str, name: str, username: str) -> tuple[str, str]:
    """sure khi đủ ba ô đúng dạng. weak khi một ô có nhưng lệch. thin khi thiếu ô."""
    phone_text = str(phone or "").strip()
    name_text = str(name or "").strip()
    user_text = str(username or "").strip()
    reasons: list[str] = []
    if phone_text and not phone_sure(phone_text):
        reasons.append("Số không đủ 10 số")
    elif not phone_text:
        reasons.append("Thiếu số")
    if user_text and not username_sure(user_text):
        reasons.append("@id lệch")
    elif not user_text:
        reasons.append("Thiếu @id")
    if name_text and not name_sure(name_text):
        reasons.append("Tên không có chữ")
    elif not name_text:
        reasons.append("Thiếu tên")
    if not reasons:
        return "sure", ""
    if any(reason in _WEAK_REASONS for reason in reasons):
        return "weak", ", ".join(reasons)
    return "thin", ", ".join(reasons)


def _advice(sample: int, sure: int, weak: int, thin: int, clashes: int) -> str:
    if sample <= 0:
        return "Chưa có dòng mới để soát."
    parts: list[str] = []
    if weak:
        parts.append(f"{weak} dòng mới đọc lệch. Soát các dòng này trước khi gửi khách.")
    if clashes:
        parts.append(f"{clashes} số gắn hơn một @id trong các dòng mới.")
    if not weak and thin > sure:
        parts.append("Nhiều dòng mới thiếu ô. Nên kiểm lại video đang đọc.")
    if not parts:
        parts.append(f"Trong {sample} dòng mới, {sure} dòng chắc.")
    return " ".join(parts)


def recent_grades(db_path: Path, limit: int = RECENT_GRADE_LIMIT) -> dict[str, object]:
    """Đếm dòng chắc, lệch và thiếu trên các dòng mới nhất."""
    size = max(1, min(int(limit), 500))
    init_db(db_path)
    with connect(db_path) as conn:
        found = conn.execute(
            """
            SELECT id, phone, name, username
            FROM results
            ORDER BY id DESC
            LIMIT ?
            """,
            (size,),
        ).fetchall()
    sure = 0
    weak = 0
    thin = 0
    weak_rows: list[dict[str, object]] = []
    by_phone: dict[str, set[str]] = {}
    for row in found:
        phone = str(row["phone"] or "")
        name = str(row["name"] or "")
        username = str(row["username"] or "")
        kind, reason = grade_row(phone, name, username)
        if kind == "sure":
            sure += 1
        elif kind == "weak":
            weak += 1
            if len(weak_rows) < 6:
                weak_rows.append(
                    {
                        "id": int(row["id"]),
                        "phone": phone,
                        "name": name,
                        "username": username,
                        "reason": reason,
                    }
                )
        else:
            thin += 1
        if phone_sure(phone) and username_sure(username):
            by_phone.setdefault(phone_digits(phone), set()).add(username_key(username))
    clashes = [
        {"phone": phone, "usernames": sorted(users)}
        for phone, users in by_phone.items()
        if len(users) > 1
    ]
    clashes.sort(key=lambda item: str(item["phone"]))
    sample = len(found)
    return {
        "sample": sample,
        "sure": sure,
        "weak": weak,
        "thin": thin,
        "weak_rows": weak_rows,
        "clashes": clashes[:6],
        "advice": _advice(sample, sure, weak, thin, len(clashes)),
    }
