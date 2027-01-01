"""Export permalink Graph → danh sách URL cho PA1 import-urls."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from meta_public.storage.models import MetaPage, MetaPagePost


async def export_permalinks(
    session: AsyncSession,
    *,
    page_id: str | None = None,
    limit: int = 200,
    out_path: Path,
) -> int:
    stmt = (
        select(MetaPagePost.permalink_url)
        .where(MetaPagePost.permalink_url.is_not(None))
        .order_by(MetaPagePost.created_time.desc())
        .limit(limit)
    )
    if page_id:
        page = await session.scalar(
            select(MetaPage).where(or_(MetaPage.page_id == page_id, MetaPage.graph_id == page_id))
        )
        keys = {page_id}
        if page:
            keys.add(page.page_id)
            if page.graph_id:
                keys.add(page.graph_id)
        stmt = stmt.where(MetaPagePost.page_id.in_(keys))

    rows = (await session.execute(stmt)).scalars().all()
    urls = [u for u in rows if u]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(urls) + ("\n" if urls else ""), encoding="utf-8")
    return len(urls)
