from __future__ import annotations

from typing import Any, AsyncIterator

import httpx

from meta_public.graph import rate_limit
from meta_public.graph.fields import (
    PAGE_COMMENT_FIELDS,
    PAGE_METADATA_FIELDS,
    PAGE_POST_FIELDS,
    PAGE_SEARCH_FIELDS,
)
from meta_public.settings import MetaGraphSettings


class MetaGraphClient:
    """Client Graph API cho Page công khai (PPCA) hoặc Page bạn quản lý."""

    def __init__(
        self,
        settings: MetaGraphSettings | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings or MetaGraphSettings()
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=self.settings.request_timeout_sec)

    async def aclose(self) -> None:
        if self._owns_client:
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

    async def search_pages(self, query: str, *, limit: int = 10) -> list[dict[str, Any]]:
        data = await rate_limit.graph_get(
            self._client,
            self.settings,
            "pages/search",
            params={"q": query, "fields": PAGE_SEARCH_FIELDS, "limit": min(limit, 25)},
        )
        rows = data.get("data") or []
        return [row for row in rows if isinstance(row, dict)]

    async def debug_token(self) -> dict[str, Any]:
        token = self.settings.resolved_token
        inspector = self.settings.app_token or token
        if not token:
            raise rate_limit.GraphAPIError("Chưa có token để kiểm tra")
        # debug_token cần app token hoặc chính token đang kiểm tra
        previous = self.settings.access_token
        try:
            self.settings.access_token = inspector
            return await rate_limit.graph_get(
                self._client,
                self.settings,
                "debug_token",
                params={"input_token": token},
            )
        finally:
            self.settings.access_token = previous

    async def _paginate(
        self,
        path: str,
        params: dict[str, Any],
        *,
        max_items: int,
    ) -> AsyncIterator[dict[str, Any]]:
        next_url: str | None = None
        fetched = 0
        first = True
        while True:
            if first:
                data = await rate_limit.graph_get(self._client, self.settings, path, params=params)
                first = False
            else:
                assert next_url
                data = await rate_limit.graph_request(self._client, self.settings, url=next_url)

            for item in data.get("data") or []:
                if isinstance(item, dict):
                    yield item
                    fetched += 1
                    if fetched >= max_items:
                        return

            paging = data.get("paging") or {}
            next_url = paging.get("next")
            if not next_url:
                break

    async def iter_published_posts(
        self,
        page_id: str,
        *,
        limit: int | None = None,
        max_items: int | None = None,
        fields: str = PAGE_POST_FIELDS,
    ) -> AsyncIterator[dict[str, Any]]:
        page_size = min(limit or self.settings.default_post_limit, 100)
        cap = max_items or self.settings.max_posts_per_page_per_run
        async for item in self._paginate(
            f"{page_id}/published_posts",
            {"fields": fields, "limit": page_size},
            max_items=cap,
        ):
            yield item

    async def iter_comments(
        self,
        post_id: str,
        *,
        max_items: int | None = None,
        since: int | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        params: dict[str, Any] = {
            "fields": PAGE_COMMENT_FIELDS,
            "limit": 100,
            "filter": "stream",
            "order": "reverse_chronological",
        }
        if since is not None:
            params["since"] = since
        cap = max_items or self.settings.max_comments_per_post
        async for item in self._paginate(f"{post_id}/comments", params, max_items=cap):
            yield item
