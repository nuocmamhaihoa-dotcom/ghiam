from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse


_PAGE_HOSTS = {"facebook.com", "www.facebook.com", "m.facebook.com", "web.facebook.com"}


def normalize_page_ref(raw: str) -> str:
    """Nhận Page ID, username, hoặc URL Page → khóa dùng cho Graph API."""
    value = (raw or "").strip()
    if not value or value.startswith("#"):
        return ""
    if "://" not in value and not value.startswith("facebook.com"):
        return value.strip("/")

    url = value if "://" in value else f"https://{value}"
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host not in _PAGE_HOSTS and not host.endswith(".facebook.com"):
        return value

    query = parse_qs(parsed.query)
    if parsed.path.rstrip("/").endswith("profile.php") and query.get("id"):
        return query["id"][0]

    parts = [p for p in parsed.path.split("/") if p]
    if not parts:
        return value
    if parts[0] in {"pages", "pg"} and len(parts) >= 2:
        # /pages/Name/123456
        if parts[-1].isdigit():
            return parts[-1]
        return parts[1]
    if parts[0] in {"people"} and len(parts) >= 2 and parts[-1].isdigit():
        return parts[-1]
    candidate = parts[0]
    if candidate.lower() in {"watch", "reel", "share", "groups", "events", "photo", "permalink.php"}:
        return value
    return candidate


def read_page_refs(text: str) -> list[str]:
    refs: list[str] = []
    seen: set[str] = set()
    for line in text.splitlines():
        ref = normalize_page_ref(line)
        if not ref or ref in seen:
            continue
        seen.add(ref)
        refs.append(ref)
    return refs


_SAFE_REF = re.compile(r"^[A-Za-z0-9.]+$")


def looks_like_page_ref(value: str) -> bool:
    return bool(value) and bool(_SAFE_REF.match(value) or value.isdigit())
