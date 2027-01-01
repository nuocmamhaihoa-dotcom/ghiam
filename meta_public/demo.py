from __future__ import annotations

import json
from datetime import datetime, timezone
from importlib.resources import files

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meta_public.graph.sync import parse_fb_time
from meta_public.storage.models import MetaPage, MetaPageComment, MetaPagePost


def load_demo_payload() -> dict:
    raw = files("meta_public.fixtures").joinpath("demo_graph.json").read_text(encoding="utf-8")
    return json.loads(raw)


async def seed_demo(session: AsyncSession) -> dict[str, int]:
    payload = load_demo_payload()
    pages = posts = comments = 0

    for item in payload.get("pages") or []:
        page_id = str(item["page_id"])
        row = await session.scalar(select(MetaPage).where(MetaPage.page_id == page_id))
        if row is None:
            row = MetaPage(page_id=page_id)
            session.add(row)
        row.graph_id = item.get("graph_id")
        row.username = item.get("username")
        row.name = item.get("name")
        row.link = item.get("link")
        row.fan_count = item.get("fan_count")
        row.last_error = None
        pages += 1

    for item in payload.get("posts") or []:
        graph_id = str(item["graph_post_id"])
        row = await session.scalar(select(MetaPagePost).where(MetaPagePost.graph_post_id == graph_id))
        if row is None:
            row = MetaPagePost(graph_post_id=graph_id, page_id=str(item["page_id"]), raw_json="{}")
            session.add(row)
        row.page_id = str(item["page_id"])
        row.message = item.get("message")
        row.story = item.get("story")
        row.permalink_url = item.get("permalink_url")
        row.full_picture = item.get("full_picture")
        row.status_type = item.get("status_type")
        row.comment_count = item.get("comment_count")
        row.reaction_count = item.get("reaction_count")
        row.share_count = item.get("share_count")
        row.created_time = parse_fb_time(item.get("created_time"))
        row.raw_json = json.dumps(item, ensure_ascii=False)
        posts += 1

    for item in payload.get("comments") or []:
        key = str(item["comment_key"])
        row = await session.scalar(select(MetaPageComment).where(MetaPageComment.comment_key == key))
        if row is None:
            row = MetaPageComment(
                comment_key=key,
                graph_post_id=str(item["graph_post_id"]),
                page_id=str(item["page_id"]),
                raw_json="{}",
            )
            session.add(row)
        row.parent_key = item.get("parent_key")
        row.message = item.get("message")
        row.like_count = item.get("like_count")
        row.comment_count = item.get("comment_count")
        row.created_time = parse_fb_time(item.get("created_time"))
        row.raw_json = json.dumps(item, ensure_ascii=False)
        comments += 1

    await session.flush()
    return {
        "pages": pages,
        "posts": posts,
        "comments": comments,
        "seeded_at": datetime.now(timezone.utc).isoformat(),
    }
