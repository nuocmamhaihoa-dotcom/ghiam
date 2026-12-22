"""ITN tiếng Việt: lời nói thành số, điện thoại, ngày; chuẩn hóa viết tắt."""

from __future__ import annotations

import re
from typing import Any

from control_plane.call_close import fold
from control_plane.customers import collapse
from control_plane.vi_normalize import expand_address

_WORD_DIGIT = {
    "khong": "0",
    "mot": "1",
    "hai": "2",
    "ba": "3",
    "bon": "4",
    "tu": "4",
    "nam": "5",
    "lam": "5",
    "sau": "6",
    "bay": "7",
    "tam": "8",
    "chin": "9",
}
_UNITS = {"muoi": 10, "tram": 100, "nghin": 1000, "ngan": 1000, "trieu": 1_000_000, "ty": 1_000_000_000}
_PHONE_WORDS = tuple(_WORD_DIGIT.keys()) + ("muoi",)
_DATE = re.compile(
    r"ngay\s+([a-z0-9\s]+?)\s+thang\s+([a-z0-9\s]+?)(?:\s+nam\s+([a-z0-9\s]+))?",
    re.I,
)


def _tokens(text: str) -> list[str]:
    return [tok for tok in fold(text).split() if tok]


def parse_vi_number_words(text: str) -> int | None:
    tokens = _tokens(text)
    if not tokens:
        return None
    total = 0
    current = 0
    seen = False
    for tok in tokens:
        if tok in _WORD_DIGIT:
            current += int(_WORD_DIGIT[tok])
            seen = True
            continue
        if tok == "le":
            seen = True
            continue
        if tok == "mot" or tok == "mốt":
            current += 1
            seen = True
            continue
        if tok in _UNITS:
            unit = _UNITS[tok]
            if unit >= 1000:
                total += (current or 1) * unit
                current = 0
            else:
                current = (current or 1) * unit if tok != "muoi" else (current or 1) * 10
                if tok == "muoi" and current == 10:
                    pass
            seen = True
            continue
        if tok.isdigit():
            current += int(tok)
            seen = True
            continue
        return None
    if not seen:
        return None
    return total + current


def spoken_digits(text: str) -> str:
    digits: list[str] = []
    for tok in _tokens(text):
        if tok in _WORD_DIGIT:
            digits.append(_WORD_DIGIT[tok])
        elif tok.isdigit() and len(tok) == 1:
            digits.append(tok)
        elif digits:
            break
    return "".join(digits)


def inverse_text_normalize(text: str) -> dict[str, Any]:
    raw = collapse(text)
    folded = fold(raw)
    money = None
    phone = ""
    date = ""
    # Tiền: "... nghìn/triệu đồng"
    money_match = re.search(
        r"((?:khong|mot|hai|ba|bon|nam|sau|bay|tam|chin|muoi|tram|nghin|ngan|trieu|ty|le|tu|lam|\s)+)\s*(?:dong|d)\b",
        folded,
    )
    if money_match:
        money = parse_vi_number_words(money_match.group(1))
    digits = spoken_digits(folded)
    if len(digits) >= 9:
        phone = digits[:11]
    date_match = _DATE.search(folded)
    if date_match:
        day = parse_vi_number_words(date_match.group(1))
        month = parse_vi_number_words(date_match.group(2))
        year = parse_vi_number_words(date_match.group(3) or "") if date_match.group(3) else None
        if day and month:
            date = f"{int(day):02d}/{int(month):02d}" + (f"/{int(year)}" if year else "")
    qty = None
    qty_match = re.search(r"\b((?:mot|hai|ba|bon|nam|sau|bay|tam|chin|muoi|\d)+)\s+(?:chai|thung|lit|hop|goi)\b", folded)
    if qty_match:
        qty = parse_vi_number_words(qty_match.group(1))
        if qty is None and qty_match.group(1).isdigit():
            qty = int(qty_match.group(1))
    normalized = expand_address(raw)
    if money is not None:
        normalized = re.sub(r"\d[\d.\s]*", str(money), normalized, count=1) if re.search(r"\d", normalized) else f"{normalized} {money}".strip()
    return {
        "text": raw,
        "normalized": collapse(normalized),
        "money": money,
        "phone": phone,
        "date": date,
        "quantity": qty,
    }


def apply_hotwords(text: str, hotwords: list[str] | dict[str, str] | None) -> str:
    out = collapse(text)
    if not hotwords:
        return out
    mapping: dict[str, str] = {}
    if isinstance(hotwords, dict):
        mapping = {collapse(str(k)): collapse(str(v)) for k, v in hotwords.items() if collapse(str(k))}
    else:
        mapping = {collapse(item): collapse(item) for item in hotwords if collapse(item)}
    folded_out = fold(out)
    for src, dst in mapping.items():
        key = fold(src)
        if key and key in folded_out:
            out = re.sub(re.escape(src), dst or src, out, flags=re.I)
            continue
        # Gần đúng: thay cụm lệch 1 ký tự trên từ khóa dài.
        if len(key) >= 5:
            for token in out.split():
                if abs(len(fold(token)) - len(key)) <= 1 and fold(token)[:3] == key[:3]:
                    out = out.replace(token, dst or src)
    return collapse(out)


_HALLUCINATION = (
    "cam on cac ban da xem",
    "hay subscribe",
    "dang ky kenh",
    "thanks for watching",
    "phu de boi",
    "amara.org",
)


def hallucination_guard(text: str, *, speech_ratio: float = 1.0, duration: float = 0.0) -> dict[str, Any]:
    folded = fold(text)
    flags: list[str] = []
    if any(marker in folded for marker in _HALLUCINATION):
        flags.append("mau_youtube")
    words = folded.split()
    if len(words) >= 12:
        uniq = len(set(words)) / len(words)
        if uniq < 0.35:
            flags.append("lap_tu")
    if speech_ratio < 0.08 and len(words) >= 8:
        flags.append("im_lang_ma_co_chu")
    if duration and duration < 1.2 and len(words) >= 10:
        flags.append("qua_ngan")
    cleaned = "" if flags else collapse(text)
    return {"ok": not flags, "flags": flags, "text": cleaned or collapse(text), "drop": bool(flags)}
