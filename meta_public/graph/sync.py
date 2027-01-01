from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meta_public.graph.client import MetaGraphClient
from meta_public.storage.models import MetaPage, MetaPagePost, MetaSyncRun
from meta_public.settings import MetaGraphSettings

logger = logging.getLogger(__name__)


def _parse_fb_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            return parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None


def _post_message(row: dict) -> str | None:
    return row.get("message") or row.get("story")


async def upsert_page(session: AsyncSession, page_id: str, meta: dict | None = None) -> MetaPage:
    result = await session.execute(select(MetaPage).where(MetaPage.page_id == page_id))
    page = result.scalar_one_or_none()
    if page is None:
        page = MetaPage(page_id=page_id)
        session.add(page)
    if meta:
        page.name = meta.get("name") or page.name
        page.username = meta.get("username") or page.username
    return page


async def sync_page_posts(
    session: AsyncSession,
    settings: MetaGraphSettings,
    page_id: str,
    *,
    resume_cursor: str | None = None,
) -> MetaSyncRun:
    run = MetaSyncRun(page_id=page_id, status="running")
    session.add(run)
    await session.flush()

    count = 0
    try:
        async with MetaGraphClient(settings) as client:
            meta = await client.get_page(page_id)
            page_row = await upsert_page(session, page_id, meta)

            async for item in client.iter_published_posts(page_id, after=resume_cursor):
                graph_id = str(item.get("id") or "")
                if not graph_id:
                    continue
                existing = await session.execute(
                    select(MetaPagePost).where(MetaPagePost.graph_post_id == graph_id)
                )
                row = existing.scalar_one_or_none()
                if row is None:
                    row = MetaPagePost(graph_post_id=graph_id, page_id=page_id, raw_json="{}")
                    session.add(row)
                row.message = _post_message(item)
                row.permalink_url = item.get("permalink_url")
                row.created_time = _parse_fb_time(item.get("created_time"))
                row.raw_json = json.dumps(item, ensure_ascii=False)
                count += 1

            page_row.last_sync_at = datetime.now(timezone.utc)
            page_row.last_error = None
            run.posts_fetched = count
            run.status = "ok"
            run.finished_at = datetime.now(timezone.utc)
    except Exception as exc:  # noqa: BLE001 — ghi log sync
        logger.exception("Sync failed for page %s", page_id)
        page_row = await upsert_page(session, page_id)
        page_row.last_error = str(exc)
        run.status = "error"
        run.detail = str(exc)
        run.finished_at = datetime.now(timezone.utc)
        raise

    return run