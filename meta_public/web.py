from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import func, or_, select

from fb_poller.config import get_settings
from fb_poller.storage.db import init_db, session_scope
from meta_public.graph.sync import sync_error, sync_page_posts
from meta_public.settings import get_graph_settings
from meta_public.storage.models import ContentLibraryJob, MetaPage, MetaPageComment, MetaPagePost, MetaSyncRun

STATIC_DIR = Path(__file__).resolve().parent / "static"

@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db(get_settings())
    yield


app = FastAPI(
    title="Meta public reader",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


def _check_token(x_meta_token: str | None) -> None:
    expected = get_graph_settings().ui_token.strip()
    if expected and (x_meta_token or "").strip() != expected:
        raise HTTPException(status_code=401, detail="Thiếu hoặc sai META_GRAPH_UI_TOKEN")


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _page_keys(page: MetaPage) -> set[str]:
    keys = {page.page_id}
    if page.graph_id:
        keys.add(page.graph_id)
    return keys


@app.get("/", response_class=HTMLResponse)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/favicon.ico")
async def favicon() -> HTMLResponse:
    return HTMLResponse(status_code=204)


@app.get("/api/status")
async def status(x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    graph = get_graph_settings()
    async with session_scope() as session:
        pages = await session.scalar(select(func.count()).select_from(MetaPage))
        posts = await session.scalar(select(func.count()).select_from(MetaPagePost))
        comments = await session.scalar(select(func.count()).select_from(MetaPageComment))
        last_run = await session.scalar(select(MetaSyncRun).order_by(MetaSyncRun.id.desc()).limit(1))
    return {
        "token_configured": bool(graph.resolved_token),
        "api_version": graph.api_version,
        "pages": pages or 0,
        "posts": posts or 0,
        "comments": comments or 0,
        "last_sync": None
        if last_run is None
        else {
            "page_id": last_run.page_id,
            "status": last_run.status,
            "posts_fetched": last_run.posts_fetched,
            "comments_fetched": getattr(last_run, "comments_fetched", 0),
            "finished_at": _iso(last_run.finished_at),
            "detail": last_run.detail,
        },
    }


@app.get("/api/pages")
async def list_pages(x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    async with session_scope() as session:
        rows = (await session.execute(select(MetaPage).order_by(MetaPage.name, MetaPage.page_id))).scalars().all()
        data = []
        for page in rows:
            keys = _page_keys(page)
            post_count = await session.scalar(
                select(func.count()).select_from(MetaPagePost).where(MetaPagePost.page_id.in_(keys))
            )
            data.append(
                {
                    "page_id": page.page_id,
                    "graph_id": page.graph_id,
                    "name": page.name or page.username or page.page_id,
                    "username": page.username,
                    "link": page.link,
                    "fan_count": page.fan_count,
                    "post_count": post_count or 0,
                    "last_sync_at": _iso(page.last_sync_at),
                    "last_error": page.last_error,
                }
            )
    return {"data": data}


@app.get("/api/posts")
async def list_posts(
    page_id: str | None = None,
    q: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    x_meta_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _check_token(x_meta_token)
    async with session_scope() as session:
        stmt = select(MetaPagePost).order_by(MetaPagePost.created_time.desc()).limit(limit)
        if page_id:
            page = await session.scalar(
                select(MetaPage).where(or_(MetaPage.page_id == page_id, MetaPage.graph_id == page_id))
            )
            keys = _page_keys(page) if page else {page_id}
            stmt = stmt.where(MetaPagePost.page_id.in_(keys))
        if q:
            like = f"%{q.strip()}%"
            stmt = stmt.where(or_(MetaPagePost.message.ilike(like), MetaPagePost.story.ilike(like)))
        rows = (await session.execute(stmt)).scalars().all()
        data = [
            {
                "id": row.graph_post_id,
                "page_id": row.page_id,
                "message": row.message or row.story or "",
                "permalink_url": row.permalink_url,
                "created_time": _iso(row.created_time),
                "comment_count": row.comment_count,
                "reaction_count": row.reaction_count,
                "share_count": row.share_count,
                "status_type": row.status_type,
            }
            for row in rows
        ]
    return {"data": data}


@app.get("/api/posts/{post_id}")
async def get_post(post_id: str, x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    async with session_scope() as session:
        post = await session.scalar(select(MetaPagePost).where(MetaPagePost.graph_post_id == post_id))
        if post is None:
            raise HTTPException(status_code=404, detail="Không thấy bài viết")
        comments = (
            await session.execute(
                select(MetaPageComment)
                .where(MetaPageComment.graph_post_id == post_id)
                .order_by(MetaPageComment.created_time.asc())
            )
        ).scalars().all()
    return {
        "id": post.graph_post_id,
        "page_id": post.page_id,
        "message": post.message or post.story or "",
        "permalink_url": post.permalink_url,
        "created_time": _iso(post.created_time),
        "comment_count": post.comment_count,
        "reaction_count": post.reaction_count,
        "share_count": post.share_count,
        "comments": [
            {
                "id": c.comment_key,
                "parent_id": c.parent_key,
                "message": c.message or "",
                "created_time": _iso(c.created_time),
                "like_count": c.like_count,
            }
            for c in comments
        ],
    }


@app.post("/api/sync")
async def sync_all(x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    graph = get_graph_settings()
    if not graph.resolved_token:
        raise HTTPException(status_code=400, detail="Chưa cấu hình token Graph API")
    results = []
    async with session_scope() as session:
        page_ids = [row[0] for row in (await session.execute(select(MetaPage.page_id))).all()]
    for page_id in page_ids:
        async with session_scope() as session:
            run = await sync_page_posts(session, graph, page_id)
            err = sync_error(run)
            results.append(
                {
                    "page_id": page_id,
                    "status": run.status,
                    "posts_fetched": run.posts_fetched,
                    "comments_fetched": run.comments_fetched,
                    "error": str(err) if err else None,
                }
            )
    return {"data": results}


@app.get("/api/cl/jobs")
async def cl_jobs(x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    async with session_scope() as session:
        rows = (
            await session.execute(select(ContentLibraryJob).order_by(ContentLibraryJob.id.desc()).limit(50))
        ).scalars().all()
    return {
        "data": [
            {
                "id": row.id,
                "query": row.query,
                "status": row.status,
                "result_count": row.result_count,
                "notebook_path": row.notebook_path,
                "created_at": _iso(row.created_at),
            }
            for row in rows
        ]
    }
