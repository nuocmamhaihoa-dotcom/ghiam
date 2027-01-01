from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meta_public.graph.client import MetaGraphClient
from meta_public.settings import MetaGraphSettings
from meta_public.storage.models import MetaPage, MetaPageComment, MetaPagePost, MetaSyncRun

logger = logging.getLogger(__name__)


def parse_fb_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            return parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None


def post_text(row: dict[str, Any]) -> str | None:
    return row.get("message") or row.get("story")


def _summary_count(node: Any) -> int | None:
    if not isinstance(node, dict):
        return None
    summary = node.get("summary")
    if isinstance(summary, dict) and summary.get("total_count") is not None:
        try:
            return int(summary["total_count"])
        except (TypeError, ValueError):
            return None
    return None


def comment_key(post_id: str, item: dict[str, Any]) -> str:
    graph_id = str(item.get("id") or "").strip()
    if graph_id:
        return graph_id
    parent = ""
    parent_node = item.get("parent")
    if isinstance(parent_node, dict):
        parent = str(parent_node.get("id") or "")
    material = "|".join(
        [
            post_id,
            str(item.get("created_time") or ""),
            str(item.get("message") or ""),
            parent,
        ]
    )
    return "h:" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:40]


async def find_page(session: AsyncSession, page_ref: str) -> MetaPage | None:
    result = await session.execute(
        select(MetaPage).where((MetaPage.page_id == page_ref) | (MetaPage.graph_id == page_ref))
    )
    return result.scalar_one_or_none()


async def upsert_page(session: AsyncSession, page_ref: str, meta: dict[str, Any] | None = None) -> MetaPage:
    page = await find_page(session, page_ref)
    graph_id = str((meta or {}).get("id") or "") or None
    if page is None and graph_id:
        page = await find_page(session, graph_id)
    if page is None:
        page = MetaPage(page_id=page_ref)
        session.add(page)
        await session.flush()
    if meta:
        page.graph_id = graph_id or page.graph_id
        page.name = meta.get("name") or page.name
        page.username = meta.get("username") or page.username
        page.link = meta.get("link") or page.link
        fans = meta.get("fan_count")
        if fans is None:
            fans = meta.get("followers_count")
        if fans is not None:
            try:
                page.fan_count = int(fans)
            except (TypeError, ValueError):
                pass
    return page


async def _upsert_post(session: AsyncSession, page_key: str, item: dict[str, Any]) -> MetaPagePost | None:
    graph_id = str(item.get("id") or "")
    if not graph_id:
        return None
    existing = await session.execute(select(MetaPagePost).where(MetaPagePost.graph_post_id == graph_id))
    row = existing.scalar_one_or_none()
    if row is None:
        row = MetaPagePost(graph_post_id=graph_id, page_id=page_key, raw_json="{}")
        session.add(row)
    row.page_id = page_key
    row.message = item.get("message")
    row.story = item.get("story")
    row.permalink_url = item.get("permalink_url")
    row.full_picture = item.get("full_picture")
    row.status_type = item.get("status_type")
    row.created_time = parse_fb_time(item.get("created_time"))
    row.comment_count = _summary_count(item.get("comments"))
    row.reaction_count = _summary_count(item.get("reactions"))
    shares = item.get("shares")
    if isinstance(shares, dict) and shares.get("count") is not None:
        try:
            row.share_count = int(shares["count"])
        except (TypeError, ValueError):
            row.share_count = None
    row.raw_json = json.dumps(item, ensure_ascii=False)
    row.fetched_at = datetime.now(timezone.utc)
    return row


async def _upsert_comment(
    session: AsyncSession,
    *,
    page_key: str,
    post_id: str,
    item: dict[str, Any],
) -> None:
    key = comment_key(post_id, item)
    existing = await session.execute(select(MetaPageComment).where(MetaPageComment.comment_key == key))
    row = existing.scalar_one_or_none()
    if row is None:
        row = MetaPageComment(
            comment_key=key,
            graph_post_id=post_id,
            page_id=page_key,
            raw_json="{}",
        )
        session.add(row)
    parent = item.get("parent")
    row.graph_comment_id = str(item.get("id") or "") or None
    row.parent_key = str(parent.get("id")) if isinstance(parent, dict) and parent.get("id") else None
    row.message = item.get("message")
    row.like_count = item.get("like_count")
    row.comment_count = item.get("comment_count")
    row.created_time = parse_fb_time(item.get("created_time"))
    row.raw_json = json.dumps(item, ensure_ascii=False)
    row.fetched_at = datetime.now(timezone.utc)


async def sync_post_comments(
    session: AsyncSession,
    client: MetaGraphClient,
    post: MetaPagePost,
    *,
    max_comments: int | None = None,
) -> int:
    count = 0
    async for item in client.iter_comments(post.graph_post_id, max_items=max_comments):
        await _upsert_comment(
            session,
            page_key=post.page_id,
            post_id=post.graph_post_id,
            item=item,
        )
        count += 1
    post.comments_synced_at = datetime.now(timezone.utc)
    return count


async def sync_page_posts(
    session: AsyncSession,
    settings: MetaGraphSettings,
    page_ref: str,
    *,
    full: bool = False,
    with_comments: bool = True,
    client: MetaGraphClient | None = None,
) -> MetaSyncRun:
    run = MetaSyncRun(page_id=page_ref, status="running", posts_fetched=0, comments_fetched=0)
    session.add(run)
    await session.flush()

    owns_client = client is None
    graph = client or MetaGraphClient(settings)
    posts_count = 0
    comments_count = 0
    try:
        meta = await graph.get_page(page_ref)
        page_row = await upsert_page(session, page_ref, meta)
        page_key = page_row.graph_id or page_row.page_id
        lookup_id = page_row.graph_id or page_ref

        max_posts = settings.max_posts_per_page_per_run if full or page_row.last_sync_at is None else settings.incremental_post_limit
        newest: datetime | None = page_row.last_post_time
        synced_posts: list[MetaPagePost] = []

        async for item in graph.iter_published_posts(lookup_id, max_items=max_posts):
            row = await _upsert_post(session, page_key, item)
            if row is None:
                continue
            posts_count += 1
            synced_posts.append(row)
            if row.created_time and (newest is None or row.created_time > newest):
                newest = row.created_time

        if with_comments:
            # Ưu tiên bài mới và bài có comment.
            candidates = [
                post
                for post in synced_posts
                if (post.comment_count or 0) > 0 or post.comments_synced_at is None
            ]
            candidates.sort(key=lambda p: p.created_time or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
            for post in candidates[: settings.comment_posts_per_sync]:
                comments_count += await sync_post_comments(session, graph, post)

        page_row.last_post_time = newest
        page_row.last_sync_at = datetime.now(timezone.utc)
        page_row.last_error = None
        run.page_id = page_key
        run.posts_fetched = posts_count
        run.comments_fetched = comments_count
        run.status = "ok"
        run.finished_at = datetime.now(timezone.utc)
    except Exception as exc:  # noqa: BLE001 — ghi trạng thái rồi để caller xử lý
        logger.exception("Sync failed for page %s", page_ref)
        page_row = await upsert_page(session, page_ref)
        page_row.last_error = str(exc)
        run.status = "error"
        run.detail = str(exc)
        run.posts_fetched = posts_count
        run.comments_fetched = comments_count
        run.finished_at = datetime.now(timezone.utc)
        run._sync_error = exc  # type: ignore[attr-defined]
    finally:
        if owns_client:
            await graph.aclose()

    return run


def sync_error(run: MetaSyncRun) -> Exception | None:
    return getattr(run, "_sync_error", None)
