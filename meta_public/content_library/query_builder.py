from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class FacebookPostSearch:
    """Tham số tương đương GET search/facebook_posts trong Content Library API."""

    q: str
    since: int | None = None
    until: int | None = None

    def validate(self) -> None:
        if not self.q or not self.q.strip():
            raise ValueError("Truy vấn q không được rỗng")
        if self.since is not None and self.until is not None and self.since > self.until:
            raise ValueError("since phải <= until")


def escape_term(term: str) -> str:
    """Escape cụm bắt buộc có khoảng trắng."""
    term = term.strip()
    if re.search(r"\s", term) and not (term.startswith('"') and term.endswith('"')):
        return f'"{term}"'
    return term


def and_query(*terms: str) -> str:
    parts = [escape_term(t) for t in terms if t.strip()]
    return " & ".join(parts)


def or_query(*terms: str) -> str:
    parts = [escape_term(t) for t in terms if t.strip()]
    return " | ".join(parts)


def build_params(search: FacebookPostSearch) -> dict[str, str | int]:
    search.validate()
    params: dict[str, str | int] = {"q": search.q}
    if search.since is not None:
        params["since"] = search.since
    if search.until is not None:
        params["until"] = search.until
    return params