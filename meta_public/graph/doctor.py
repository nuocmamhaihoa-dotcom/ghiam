from __future__ import annotations

from typing import Any

import httpx

from meta_public.graph.client import MetaGraphClient
from meta_public.graph.rate_limit import GraphAPIError
from meta_public.settings import MetaGraphSettings


async def diagnose(settings: MetaGraphSettings, page_ref: str | None = None) -> dict[str, Any]:
    report: dict[str, Any] = {
        "api_version": settings.api_version,
        "token_configured": bool(settings.resolved_token),
        "token_kind": (
            "access_token"
            if settings.access_token.strip()
            else "app_token"
            if settings.app_token
            else "missing"
        ),
        "checks": [],
    }
    if not settings.resolved_token:
        report["ok"] = False
        report["checks"].append(
            {
                "name": "token",
                "ok": False,
                "detail": "Thiếu META_GRAPH_ACCESS_TOKEN hoặc APP_ID/APP_SECRET",
            }
        )
        return report

    async with MetaGraphClient(settings) as client:
        try:
            debug = await client.debug_token()
            data = debug.get("data") if isinstance(debug, dict) else None
            valid = bool(isinstance(data, dict) and data.get("is_valid"))
            scopes = []
            if isinstance(data, dict):
                scopes = list(data.get("scopes") or [])
            report["checks"].append(
                {
                    "name": "debug_token",
                    "ok": valid,
                    "detail": {
                        "is_valid": valid,
                        "type": data.get("type") if isinstance(data, dict) else None,
                        "app_id": data.get("app_id") if isinstance(data, dict) else None,
                        "expires_at": data.get("expires_at") if isinstance(data, dict) else None,
                        "scopes": scopes,
                    },
                }
            )
        except (GraphAPIError, httpx.HTTPError) as exc:
            report["checks"].append({"name": "debug_token", "ok": False, "detail": str(exc)})

        if page_ref:
            try:
                page = await client.get_page(page_ref)
                report["checks"].append(
                    {
                        "name": "read_page",
                        "ok": True,
                        "detail": {
                            "id": page.get("id"),
                            "name": page.get("name"),
                            "username": page.get("username"),
                        },
                    }
                )
                posts = []
                async for item in client.iter_published_posts(str(page.get("id") or page_ref), max_items=1):
                    posts.append(
                        {
                            "id": item.get("id"),
                            "created_time": item.get("created_time"),
                            "has_text": bool(item.get("message") or item.get("story")),
                        }
                    )
                report["checks"].append(
                    {
                        "name": "read_posts",
                        "ok": True,
                        "detail": {"sample_count": len(posts), "sample": posts},
                    }
                )
            except GraphAPIError as exc:
                report["checks"].append({"name": "read_page", "ok": False, "detail": exc.user_message()})

    report["ok"] = all(bool(item.get("ok")) for item in report["checks"]) if report["checks"] else False
    return report
