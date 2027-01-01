from __future__ import annotations

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from meta_public.graph.pages import read_page_refs
from meta_public.graph.sync import find_page
from meta_public.queries import page_keys
from meta_public.storage.models import MetaPage, MetaPageComment, MetaPagePost


async def add_pages(session: AsyncSession, text: str) -> dict[str, list[str]]:
    refs = read_page_refs(text)
    inserted: list[str] = []
    skipped: list[str] = []
    for ref in refs:
        if await find_page(session, ref) is None:
            session.add(MetaPage(page_id=ref))
            inserted.append(ref)
        else:
            skipped.append(ref)
    await session.flush()
    return {"inserted": inserted, "skipped": skipped, "refs": refs}


async def delete_page(session: AsyncSession, page_ref: str) -> bool:
    page = await session.scalar(
        select(MetaPage).where(or_(MetaPage.page_id == page_ref, MetaPage.graph_id == page_ref))
    )
    if page is None:
        return False
    keys = page_keys(page)
    post_ids = (
        await session.execute(select(MetaPagePost.graph_post_id).where(MetaPagePost.page_id.in_(keys)))
    ).scalars().all()
    if post_ids:
        await session.execute(delete(MetaPageComment).where(MetaPageComment.graph_post_id.in_(post_ids)))
        await session.execute(delete(MetaPagePost).where(MetaPagePost.graph_post_id.in_(post_ids)))
    await session.delete(page)
    return True
