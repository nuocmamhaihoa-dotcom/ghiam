from __future__ import annotations

from typing import Any, AsyncIterator

import httpx

from meta_public.graph import rate_limit
from meta_public.graph.fields import PAGE_METADATA_FIELDS, PAGE_POST_FIELDS
from meta_public.settings import MetaGraphSettings


class MetaGraphClient:
    """Client Graph API cho Page công khai (cần PPCA hoặc token Page sở hữu)."""

    def __init__(self, settings: MetaGraphSettings | None = None) -> None:
        self.settings = settings or MetaGraphSettings()
        self._client = httpx.AsyncClient(timeout=self.settings.request_timeout_sec)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> MetaGraphClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def get_page(self, page_id: str) -> dict[str, Any]:
        return await rate_limit.graph_get(
            self._client,
            self.settings,
            page_id,
            params={"fields": PAGE_METADATA_FIELDS},
        )

    async def iter_published_posts(
        self,
        page_id: str,
        *,
        limit: int | None = None,
        after: str | None = None,
        fields: str = PAGE_POST_FIELDS,
    ) -> AsyncIterator[dict[str, Any]]:
        page_size = min(limit or self.settings.default_post_limit, 100)
        params: dict[str, Any] = {"fields": fields, "limit": page_size}
        if after:
            params["after"] = after

        path = f"{page_id}/published_posts"
        next_url: str | None = None
        fetched = 0
        max_total = self.settings.max_posts_per_page_per_run

        while True:
            if next_url:
                resp = await self._client.get(
                    next_url, timeout=self.settings.request_timeout_sec
                )
                data = resp.json()
                if resp.status_code >= 400 or "error" in data:
                    raise rate_limit._parse_graph_error(
                        data if isinstance(data, dict) else {"error": data}
                    )
            else:
                data = await rate_limit.graph_get(self._client, self.settings, path, params=params)

            for item in data.get("data") or []:
                yield item
                fetched += 1
                if fetched >= max_total:
                    return

            paging = data.get("paging") or {}
            next_url = paging.get("next")
            if not next_url:
                break