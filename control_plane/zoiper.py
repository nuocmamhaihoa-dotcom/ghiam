"""Cầu nối Zoiper: tạo liên kết gọi và đọc sự kiện cuộc gọi."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from control_plane.customers import clean_phone, collapse

SCHEMES = ("zoiper", "tel", "callto", "sip")
_SAFE_DIAL = re.compile(r"[^0-9+*#]")


def dial_number(phone: str, prefix: str = "") -> str:
    cleaned = clean_phone(phone)
    if not cleaned:
        return ""
    digits = _SAFE_DIAL.sub("", cleaned)
    head = collapse(prefix)
    if not head:
        return digits
    if head == "+84" and digits.startswith("0"):
        return "+84" + digits[1:]
    if digits.startswith(head):
        return digits
    return head + digits


def build_dial_uris(
    phone: str,
    *,
    scheme: str = "zoiper",
    prefix: str = "",
    sip_domain: str = "",
) -> dict[str, Any]:
    number = dial_number(phone, prefix)
    if not number:
        raise ValueError("Số điện thoại không hợp lệ.")
    chosen = scheme if scheme in SCHEMES else "zoiper"
    domain = collapse(sip_domain).lstrip("@")
    uris = {
        "zoiper": "zoiper:" + quote(number, safe="+*#"),
        "tel": "tel:" + quote(number, safe="+*#"),
        "callto": "callto:" + quote(number, safe="+*#"),
        "sip": "sip:" + quote(number, safe="+*#") + (("@" + domain) if domain else ""),
    }
    primary = uris[chosen]
    if chosen == "sip" and not domain:
        primary = uris["zoiper"]
        chosen = "zoiper"
    return {
        "phone": clean_phone(phone),
        "dial": number,
        "scheme": chosen,
        "primary": primary,
        "uris": uris,
    }


def normalize_event_state(value: str) -> str:
    folded = collapse(value).lower()
    mapping = {
        "ringing": "ringing",
        "answered": "answered",
        "answer": "answered",
        "hangup": "hangup",
        "hungup": "hangup",
        "rejected": "rejected",
        "busy": "busy",
        "missed": "missed",
    }
    return mapping.get(folded, folded or "unknown")
