from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any, Iterable


def _day(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def _stat(row: dict[str, Any], key: str) -> int:
    stats = row.get("statistics")
    if isinstance(stats, dict) and stats.get(key) is not None:
        try:
            return int(stats[key])
        except (TypeError, ValueError):
            return 0
    flat = row.get(f"statistics.{key}")
    if flat is None:
        return 0
    try:
        return int(flat)
    except (TypeError, ValueError):
        return 0


def summarize_posts(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Chỉ trả về số liệu tổng hợp. Không giữ nội dung từng bài."""
    by_day: Counter[str] = Counter()
    by_lang: Counter[str] = Counter()
    matched = 0
    with_text = 0
    reactions = 0
    comments = 0
    shares = 0

    for row in rows:
        if not isinstance(row, dict):
            continue
        matched += 1
        text = str(row.get("text") or "").strip()
        if text:
            with_text += 1
        day = _day(row.get("creation_time") or row.get("created_time"))
        if day:
            by_day[day] += 1
        lang = str(row.get("lang") or "unknown")
        by_lang[lang] += 1
        reactions += _stat(row, "reaction_count")
        comments += _stat(row, "comment_count")
        shares += _stat(row, "share_count")

    return {
        "matched": matched,
        "with_text": with_text,
        "reactions": reactions,
        "comments": comments,
        "shares": shares,
        "by_day": dict(sorted(by_day.items())),
        "by_lang": dict(by_lang.most_common()),
    }
