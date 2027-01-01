from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from meta_public.storage.models import MetaPage, MetaPageComment, MetaPagePost


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def page_keys(page: MetaPage) -> set[str]:
    keys = {page.page_id}
    if page.graph_id:
        keys.add(page.graph_id)
    return keys


async def page_name_map(session: AsyncSession) -> dict[str, str]:
    rows = (await session.execute(select(MetaPage))).scalars().all()
    mapping: dict[str, str] = {}
    for page in rows:
        label = page.name or page.username or page.page_id
        for key in page_keys(page):
            mapping[key] = label
    return mapping


def parse_day(value: str | None, *, end: bool = False) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    if len(text) == 10:
        text = text + ("T23:59:59+00:00" if end else "T00:00:00+00:00")
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


async def resolve_page_keys(session: AsyncSession, page_id: str | None) -> set[str] | None:
    if not page_id:
        return None
    page = await session.scalar(
        select(MetaPage).where(or_(MetaPage.page_id == page_id, MetaPage.graph_id == page_id))
    )
    return page_keys(page) if page else {page_id}


def apply_post_filters(
    stmt: Select[Any],
    *,
    keys: set[str] | None,
    q: str | None,
    since: datetime | None,
    until: datetime | None,
    comment_post_ids: Select[Any] | None,
) -> Select[Any]:
    if keys:
        stmt = stmt.where(MetaPagePost.page_id.in_(keys))
    if since:
        stmt = stmt.where(MetaPagePost.created_time >= since)
    if until:
        stmt = stmt.where(MetaPagePost.created_time <= until)
    if q:
        like = f"%{q.strip()}%"
        clauses = [MetaPagePost.message.ilike(like), MetaPagePost.story.ilike(like)]
        if comment_post_ids is not None:
            clauses.append(MetaPagePost.graph_post_id.in_(comment_post_ids))
        stmt = stmt.where(or_(*clauses))
    return stmt


async def list_posts(
    session: AsyncSession,
    *,
    page_id: str | None = None,
    q: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    keys = await resolve_page_keys(session, page_id)
    since_dt = parse_day(since)
    until_dt = parse_day(until, end=True)
    comment_ids = None
    if q and q.strip():
        comment_ids = select(MetaPageComment.graph_post_id).where(
            MetaPageComment.message.ilike(f"%{q.strip()}%")
        )
    base = apply_post_filters(
        select(MetaPagePost),
        keys=keys,
        q=q,
        since=since_dt,
        until=until_dt,
        comment_post_ids=comment_ids,
    )
    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    rows = (
        await session.execute(
            base.order_by(MetaPagePost.created_time.desc()).offset(offset).limit(limit)
        )
    ).scalars().all()
    names = await page_name_map(session)
    return {
        "total": total or 0,
        "offset": offset,
        "limit": limit,
        "data": [
            {
                "id": row.graph_post_id,
                "page_id": row.page_id,
                "page_name": names.get(row.page_id) or row.page_id,
                "message": row.message or row.story or "",
                "permalink_url": row.permalink_url,
                "full_picture": row.full_picture,
                "created_time": iso(row.created_time),
                "comment_count": row.comment_count,
                "reaction_count": row.reaction_count,
                "share_count": row.share_count,
                "status_type": row.status_type,
            }
            for row in rows
        ],
    }
