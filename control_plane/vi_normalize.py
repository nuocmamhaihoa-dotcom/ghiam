"""Chuẩn hóa tiếng Việt trước khi đọc, khớp clip, và chép lời."""

from __future__ import annotations

import re
from typing import Any

from control_plane.call_close import fold
from control_plane.customers import collapse

_DIGITS = {
    "0": "không",
    "1": "một",
    "2": "hai",
    "3": "ba",
    "4": "bốn",
    "5": "năm",
    "6": "sáu",
    "7": "bảy",
    "8": "tám",
    "9": "chín",
}
_UNITS = ("", "nghìn", "triệu", "tỷ")
_FILLERS = {"da", "vang", "a", "nhe", "nhe", "thi", "la", "em", "anh", "chi", "minh"}
_ADDR = (
    (re.compile(r"\bQ\.?\s*(\d+)\b", re.I), r"quận \1"),
    (re.compile(r"\bP\.?\s*(\d+)\b", re.I), r"phường \1"),
    (re.compile(r"\bTP\.?\s*", re.I), "thành phố "),
    (re.compile(r"\bTX\.?\s*", re.I), "thị xã "),
    (re.compile(r"\bTT\.?\s*", re.I), "thị trấn "),
    (re.compile(r"\bĐ\.?\s+", re.I), "đường "),
    (re.compile(r"\bH\.?\s+", re.I), "huyện "),
)
_NUM = re.compile(r"\d+(?:[.,]\d+)?")
_MONEY = re.compile(r"(\d{1,3}(?:[.\s]\d{3})+|\d+)\s*(?:đ|d|vnd|vnđ|đồng)?", re.I)


def _read_triple(n: int, *, full: bool) -> str:
    tram, chuc, donvi = n // 100, (n // 10) % 10, n % 10
    parts: list[str] = []
    if tram:
        parts.append(_DIGITS[str(tram)] + " trăm")
    elif full and (chuc or donvi):
        parts.append("không trăm")
    if chuc > 1:
        parts.append(_DIGITS[str(chuc)] + " mươi")
        if donvi == 1:
            parts.append("mốt")
        elif donvi == 4:
            parts.append("tư")
        elif donvi == 5:
            parts.append("lăm")
        elif donvi:
            parts.append(_DIGITS[str(donvi)])
    elif chuc == 1:
        parts.append("mười")
        if donvi == 5:
            parts.append("lăm")
        elif donvi:
            parts.append(_DIGITS[str(donvi)])
    elif donvi:
        if tram or full:
            parts.append("lẻ")
        parts.append(_DIGITS[str(donvi)])
    return " ".join(parts)


def read_number_vi(value: int | str) -> str:
    raw = re.sub(r"[^\d]", "", str(value))
    if not raw:
        return ""
    number = int(raw)
    if number == 0:
        return "không"
    groups: list[int] = []
    while number:
        groups.append(number % 1000)
        number //= 1000
    words: list[str] = []
    for index in range(len(groups) - 1, -1, -1):
        triple = groups[index]
        if triple == 0:
            continue
        full = index < len(groups) - 1
        chunk = _read_triple(triple, full=full)
        unit = _UNITS[index] if index < len(_UNITS) else ""
        words.append((chunk + (" " + unit if unit else "")).strip())
    return " ".join(words)


def expand_address(text: str) -> str:
    out = text or ""
    for pattern, repl in _ADDR:
        out = pattern.sub(repl, out)
    return collapse(out)


def normalize_for_speech(text: str, lexicon: dict[str, str] | None = None) -> str:
    out = expand_address(collapse(text))
    if lexicon:
        for src, dst in lexicon.items():
            if src:
                out = re.sub(re.escape(src), dst, out, flags=re.I)

    def money(match: re.Match[str]) -> str:
        digits = re.sub(r"[^\d]", "", match.group(1))
        spoken = read_number_vi(digits)
        tail = match.group(0)[len(match.group(1)) :].strip().lower()
        if tail in {"đ", "d", "vnd", "vnđ", "đồng"} or "giá" in fold(out):
            return (spoken + " đồng").strip()
        return spoken

    out = _MONEY.sub(money, out)
    out = _NUM.sub(lambda m: read_number_vi(m.group(0).replace(",", "").replace(".", "")), out)
    return collapse(out)


def normalize_for_match(text: str) -> str:
    spoken = normalize_for_speech(text)
    folded = fold(spoken)
    tokens = [tok for tok in folded.split() if tok and tok not in _FILLERS]
    return " ".join(tokens)


def apply_lexicon(text: str, lexicon: dict[str, str] | None) -> str:
    out = collapse(text)
    if not lexicon:
        return out
    for src, dst in lexicon.items():
        if src and dst:
            out = re.sub(re.escape(src), dst, out, flags=re.I)
    return collapse(out)


def load_lexicon(payload: Any) -> dict[str, str]:
    if isinstance(payload, dict):
        return {collapse(str(k)): collapse(str(v)) for k, v in payload.items() if collapse(str(k)) and collapse(str(v))}
    return {}


def wer(reference: str, hypothesis: str) -> float:
    ref = fold(reference).split()
    hyp = fold(hypothesis).split()
    if not ref:
        return 0.0 if not hyp else 1.0
    rows = len(ref) + 1
    cols = len(hyp) + 1
    dist = [[0] * cols for _ in range(rows)]
    for i in range(rows):
        dist[i][0] = i
    for j in range(cols):
        dist[0][j] = j
    for i in range(1, rows):
        for j in range(1, cols):
            cost = 0 if ref[i - 1] == hyp[j - 1] else 1
            dist[i][j] = min(dist[i - 1][j] + 1, dist[i][j - 1] + 1, dist[i - 1][j - 1] + cost)
    return round(dist[-1][-1] / len(ref), 3)


def split_speak_chunks(text: str, *, max_chars: int = 90) -> list[str]:
    cleaned = collapse(text)
    if not cleaned:
        return []
    parts = re.split(r"(?<=[\.\!\?;:])\s+", cleaned)
    chunks: list[str] = []
    for part in parts:
        piece = collapse(part)
        if not piece:
            continue
        if len(piece) <= max_chars:
            chunks.append(piece)
            continue
        buf = ""
        for word in piece.split():
            trial = (buf + " " + word).strip()
            if len(trial) > max_chars and buf:
                chunks.append(buf)
                buf = word
            else:
                buf = trial
        if buf:
            chunks.append(buf)
    return chunks
