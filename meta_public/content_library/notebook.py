from __future__ import annotations

import json
from pathlib import Path

from meta_public.content_library.query_builder import FacebookPostSearch, build_params
from meta_public.settings import ContentLibrarySettings


NOTEBOOK_TEMPLATE = '''# Meta Content Library — chạy TRONG Secure Research Environment
# Không tải raw post ra khỏi cleanroom. Chỉ giữ bảng tổng hợp bên dưới.
# Tài liệu: https://developers.facebook.com/docs/content-library-and-api/

from metacontentlibraryapi import MetaContentLibraryAPIClient as client

client.set_default_version(client.LATEST_VERSION)

PARAMS = {params}

response = client.get(path="{path}", params=PARAMS)

rows = []
payload = response.json() if hasattr(response, "json") else response
# SDK có thể trả object phân trang hoặc dict.
if isinstance(payload, dict):
    rows.extend(payload.get("data") or [])
    next_page = getattr(response, "query_next_page", None)
    has_next = getattr(response, "has_next_page", None)
    while callable(has_next) and has_next() and callable(next_page):
        page = next_page()
        page_json = page.json() if hasattr(page, "json") else page
        if isinstance(page_json, dict):
            rows.extend(page_json.get("data") or [])
        if len(rows) >= {max_rows}:
            break

by_day = {{}}
by_lang = {{}}
with_text = 0
reactions = comments = shares = 0
for row in rows:
    text = (row.get("text") or "").strip()
    if text:
        with_text += 1
    created = str(row.get("creation_time") or "")[:10]
    if created:
        by_day[created] = by_day.get(created, 0) + 1
    lang = row.get("lang") or "unknown"
    by_lang[lang] = by_lang.get(lang, 0) + 1
    stats = row.get("statistics") or {{}}
    reactions += int(stats.get("reaction_count") or 0)
    comments += int(stats.get("comment_count") or 0)
    shares += int(stats.get("share_count") or 0)

summary = {{
    "q": PARAMS.get("q"),
    "matched": len(rows),
    "with_text": with_text,
    "reactions": reactions,
    "comments": comments,
    "shares": shares,
    "by_day": dict(sorted(by_day.items())),
    "by_lang": by_lang,
}}
print(summary)
# Chỉ lưu summary. Không ghi rows / text ra file mang ra ngoài SRE.
'''


def render_notebook(search: FacebookPostSearch, settings: ContentLibrarySettings | None = None) -> str:
    settings = settings or ContentLibrarySettings()
    params = build_params(search)
    return NOTEBOOK_TEMPLATE.format(
        params=json.dumps(params, ensure_ascii=False, indent=4),
        path=settings.search_path,
        max_rows=min(1000, settings.max_results_per_query),
    )


def write_notebook(
    search: FacebookPostSearch,
    dest: Path,
    settings: ContentLibrarySettings | None = None,
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(render_notebook(search, settings), encoding="utf-8")
    return dest
