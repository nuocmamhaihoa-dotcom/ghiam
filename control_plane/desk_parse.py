"""Phân tích dán bảng: SĐT, tên, sản phẩm, giá."""

from __future__ import annotations

import re

from control_plane.customers import clean_phone, collapse, extract_phone

_SPLIT_TAB = re.compile(r"\t+")
_SPLIT_COMMA = re.compile(r",\s*")


def _price_text(raw: str) -> str:
    text = collapse(raw)
    if not text:
        return ""
    digits = re.sub(r"[^\d]", "", text)
    if digits:
        return f"{int(digits):,}".replace(",", ".")
    return text


def parse_desk_line(line: str) -> tuple[str, str, str, str] | None:
    raw = line.strip()
    if not raw or raw.startswith("#"):
        return None
    parts: list[str]
    if "\t" in raw:
        parts = [collapse(p) for p in _SPLIT_TAB.split(raw) if collapse(p)]
    elif "," in raw and raw.count(",") >= 2:
        parts = [collapse(p) for p in _SPLIT_COMMA.split(raw)]
    else:
        parts = [collapse(p) for p in raw.split() if collapse(p)]
    if len(parts) < 4:
        return None
    if len(parts) > 4:
        phone = parts[0]
        name = parts[1]
        price = _price_text(parts[-1])
        product = " ".join(parts[2:-1])
    else:
        phone, name, product, price = parts[0], parts[1], parts[2], _price_text(parts[3])
    normalized = extract_phone(phone) or clean_phone(phone)
    if not normalized:
        return None
    return normalized, name, product, price


def parse_desk_paste(text: str) -> list[tuple[str, str, str, str]]:
    rows: list[tuple[str, str, str, str]] = []
    for line in (text or "").splitlines():
        row = parse_desk_line(line)
        if row:
            rows.append(row)
    return rows