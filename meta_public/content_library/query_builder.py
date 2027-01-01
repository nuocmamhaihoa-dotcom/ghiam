from __future__ import annotations

import re
from dataclasses import dataclass

# Content Library chỉ nhận từ đơn. Các ký tự này mang nghĩa toán tử.
_RESERVED = set("&|-() ")


@dataclass(frozen=True)
class FacebookPostSearch:
    """Tham số truy vấn bài Facebook trong Content Library API."""

    q: str
    since: int | None = None
    until: int | None = None
    fields: str = "id,text,creation_time,lang,statistics"

    def validate(self) -> None:
        if not self.q or not self.q.strip():
            raise ValueError("Truy vấn q không được rỗng")
        if self.since is not None and self.until is not None and self.since > self.until:
            raise ValueError("since phải <= until")
        if '"' in self.q or "'" in self.q:
            raise ValueError(
                "Content Library không hỗ trợ cụm từ trong ngoặc kép. "
                "Tách thành từ đơn, ví dụ: ha & noi"
            )


def split_words(term: str) -> list[str]:
    words = []
    for raw in re.split(r"\s+", term.strip()):
        cleaned = "".join(ch for ch in raw if ch not in _RESERVED)
        if cleaned:
            words.append(cleaned)
    return words


def and_query(*terms: str) -> str:
    words: list[str] = []
    for term in terms:
        words.extend(split_words(term))
    return " & ".join(words)


def or_query(*terms: str) -> str:
    groups = []
    for term in terms:
        words = split_words(term)
        if not words:
            continue
        groups.append(words[0] if len(words) == 1 else "(" + " & ".join(words) + ")")
    return " | ".join(groups)


def not_query(include: str, exclude: str) -> str:
    left = and_query(include)
    banned = split_words(exclude)
    if not banned:
        return left
    return f"({left}) - " + " - ".join(banned)


def build_params(search: FacebookPostSearch) -> dict[str, str | int]:
    search.validate()
    params: dict[str, str | int] = {"q": search.q.strip(), "fields": search.fields}
    if search.since is not None:
        params["since"] = search.since
    if search.until is not None:
        params["until"] = search.until
    return params
