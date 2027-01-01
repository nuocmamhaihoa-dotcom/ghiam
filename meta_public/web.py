from __future__ import annotations

import csv
import io
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from fb_poller.config import get_settings
from fb_poller.storage.db import init_db, session_scope
from meta_public.content_library.analyze import summarize_posts
from meta_public.content_library.eligibility import EligibilityAnswer, evaluate
from meta_public.content_library.jobs import create_plan
from meta_public.content_library.mock_data import search_mock_posts
from meta_public.demo import seed_demo
from meta_public.envfile import upsert_env
from meta_public.graph.doctor import diagnose
from meta_public.graph.sync import find_page, sync_error, sync_page_posts, sync_post_comments
from meta_public.page_store import add_pages, delete_page
from meta_public.queries import iso, list_posts, page_keys
from meta_public.runtime import automation_state, set_automation_enabled, start_automation, stop_automation, sync_cycle
from meta_public.settings import get_graph_settings
from meta_public.storage.models import (
    ContentLibraryJob,
    MetaPage,
    MetaPageComment,
    MetaPagePost,
    MetaSyncRun,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
ASSET_TYPES = {
    "app.css": "text/css; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await start_automation()
    try:
        yield
    finally:
        await stop_automation()


app = FastAPI(
    title="Đọc Page",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


class PagesIn(BaseModel):
    text: str = Field(min_length=1)


class TokenIn(BaseModel):
    access_token: str = ""
    app_id: str = ""
    app_secret: str = ""


class PlanIn(BaseModel):
    q: str
    since: int | None = None
    until: int | None = None


class EligibilityIn(BaseModel):
    academic_or_nonprofit: bool
    public_interest_research: bool
    can_use_sre: bool
    will_not_export_raw: bool
    sanctioned_jurisdiction: bool = False


class RecordIn(BaseModel):
    matched: int = Field(ge=0)
    notes: str = ""


class AutomationIn(BaseModel):
    enabled: bool | None = None
    interval_sec: int | None = Field(default=None, ge=60, le=86400)


class MockIn(BaseModel):
    q: str = "ha noi"


def _check_token(x_meta_token: str | None) -> None:
    expected = get_graph_settings().ui_token.strip()
    if expected and (x_meta_token or "").strip() != expected:
        raise HTTPException(status_code=401, detail="Thiếu hoặc sai META_GRAPH_UI_TOKEN")


def _job_payload(row: ContentLibraryJob) -> dict[str, Any]:
    return {
        "id": row.id,
        "query": row.query,
        "since": row.since_unix,
        "until": row.until_unix,
        "status": row.status,
        "result_count": row.result_count,
        "notebook_path": row.notebook_path,
        "notes": row.notes,
        "created_at": iso(row.created_at),
    }


@app.get("/", response_class=HTMLResponse)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/assets/{name}")
async def assets(name: str) -> Response:
    media = ASSET_TYPES.get(name)
    if not media:
        raise HTTPException(status_code=404, detail="Không thấy tài nguyên")
    return FileResponse(STATIC_DIR / name, media_type=media)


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
        jobs = await session.scalar(select(func.count()).select_from(ContentLibraryJob))
        last_run = await session.scalar(select(MetaSyncRun).order_by(MetaSyncRun.id.desc()).limit(1))
    return {
        "token_configured": bool(graph.resolved_token),
        "app_id_configured": bool(graph.app_id.strip()),
        "api_version": graph.api_version,
        "pages": pages or 0,
        "posts": posts or 0,
        "comments": comments or 0,
        "cl_jobs": jobs or 0,
        "automation": automation_state(),
        "last_sync": None
        if last_run is None
        else {
            "page_id": last_run.page_id,
            "status": last_run.status,
            "posts_fetched": last_run.posts_fetched,
            "comments_fetched": getattr(last_run, "comments_fetched", 0),
            "finished_at": iso(last_run.finished_at),
            "detail": last_run.detail,
        },
    }


@app.get("/api/pages")
async def pages(x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    async with session_scope() as session:
        rows = (await session.execute(select(MetaPage).order_by(MetaPage.name, MetaPage.page_id))).scalars().all()
        data = []
        for page in rows:
            keys = page_keys(page)
            post_count = await session.scalar(
                select(func.count()).select_from(MetaPagePost).where(MetaPagePost.page_id.in_(keys))
            )
            comment_count = await session.scalar(
                select(func.count()).select_from(MetaPageComment).where(MetaPageComment.page_id.in_(keys))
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
                    "comment_count": comment_count or 0,
                    "last_sync_at": iso(page.last_sync_at),
                    "last_error": page.last_error,
                }
            )
    return {"data": data}


@app.post("/api/pages")
async def create_pages(body: PagesIn, x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    graph = get_graph_settings()
    async with session_scope() as session:
        result = await add_pages(session, body.text)
    synced = []
    if graph.resolved_token:
        for ref in result["inserted"]:
            async with session_scope() as session:
                run = await sync_page_posts(session, graph, ref)
                err = sync_error(run)
                synced.append(
                    {
                        "page_id": ref,
                        "status": run.status,
                        "posts_fetched": run.posts_fetched,
                        "error": str(err) if err else None,
                    }
                )
    return {**result, "synced": synced, "token_configured": bool(graph.resolved_token)}


@app.delete("/api/pages/{page_ref}")
async def remove_page(page_ref: str, x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    async with session_scope() as session:
        deleted = await delete_page(session, page_ref)
    if not deleted:
        raise HTTPException(status_code=404, detail="Không thấy Page")
    return {"ok": True, "page_id": page_ref}


@app.post("/api/pages/{page_ref}/sync")
async def sync_one(page_ref: str, x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    graph = get_graph_settings()
    if not graph.resolved_token:
        raise HTTPException(status_code=400, detail="Chưa cấu hình token Graph API")
    async with session_scope() as session:
        if await find_page(session, page_ref) is None:
            raise HTTPException(status_code=404, detail="Không thấy Page")
        run = await sync_page_posts(session, graph, page_ref, full=True)
        err = sync_error(run)
    if err:
        raise HTTPException(status_code=502, detail=str(err))
    return {
        "page_id": page_ref,
        "status": run.status,
        "posts_fetched": run.posts_fetched,
        "comments_fetched": run.comments_fetched,
    }


@app.get("/api/posts")
async def posts(
    page_id: str | None = None,
    q: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = Query(default=30, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    x_meta_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _check_token(x_meta_token)
    async with session_scope() as session:
        return await list_posts(
            session,
            page_id=page_id,
            q=q,
            since=since,
            until=until,
            limit=limit,
            offset=offset,
        )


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
        page = await session.scalar(
            select(MetaPage).where(or_(MetaPage.page_id == post.page_id, MetaPage.graph_id == post.page_id))
        )
    return {
        "id": post.graph_post_id,
        "page_id": post.page_id,
        "page_name": (page.name if page and page.name else post.page_id),
        "message": post.message or post.story or "",
        "permalink_url": post.permalink_url,
        "full_picture": post.full_picture,
        "created_time": iso(post.created_time),
        "comment_count": post.comment_count,
        "reaction_count": post.reaction_count,
        "share_count": post.share_count,
        "comments": [
            {
                "id": c.comment_key,
                "parent_id": c.parent_key,
                "message": c.message or "",
                "created_time": iso(c.created_time),
                "like_count": c.like_count,
            }
            for c in comments
        ],
    }


@app.post("/api/posts/{post_id}/comments/sync")
async def sync_comments(post_id: str, x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    graph = get_graph_settings()
    if not graph.resolved_token:
        raise HTTPException(status_code=400, detail="Chưa cấu hình token Graph API")
    from meta_public.graph.client import MetaGraphClient

    async with session_scope() as session:
        post = await session.scalar(select(MetaPagePost).where(MetaPagePost.graph_post_id == post_id))
        if post is None:
            raise HTTPException(status_code=404, detail="Không thấy bài viết")
        async with MetaGraphClient(graph) as client:
            count = await sync_post_comments(session, client, post)
    return {"post_id": post_id, "comments_fetched": count}


@app.post("/api/sync")
async def sync_all(x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    graph = get_graph_settings()
    if not graph.resolved_token:
        raise HTTPException(status_code=400, detail="Chưa cấu hình token Graph API")
    result = await sync_cycle(reason="manual")
    if not result["pages"]:
        raise HTTPException(status_code=400, detail="Chưa có Page thật để đồng bộ")
    return {"data": result["pages"]}


@app.post("/api/demo")
async def load_demo(x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    async with session_scope() as session:
        stats = await seed_demo(session)
    return stats


@app.get("/api/sync-runs")
async def sync_runs(
    limit: int = Query(default=20, ge=1, le=100),
    x_meta_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _check_token(x_meta_token)
    async with session_scope() as session:
        rows = (
            await session.execute(select(MetaSyncRun).order_by(MetaSyncRun.id.desc()).limit(limit))
        ).scalars().all()
    return {
        "data": [
            {
                "id": row.id,
                "page_id": row.page_id,
                "status": row.status,
                "posts_fetched": row.posts_fetched,
                "comments_fetched": getattr(row, "comments_fetched", 0),
                "detail": row.detail,
                "started_at": iso(row.started_at),
                "finished_at": iso(row.finished_at),
            }
            for row in rows
        ]
    }


@app.get("/api/export.csv")
async def export_csv(
    page_id: str | None = None,
    q: str | None = None,
    x_meta_token: str | None = Header(default=None),
) -> PlainTextResponse:
    _check_token(x_meta_token)
    async with session_scope() as session:
        payload = await list_posts(session, page_id=page_id, q=q, limit=200, offset=0)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["page_name", "post_id", "created_time", "message", "permalink_url", "comments", "reactions", "shares"])
    for row in payload["data"]:
        writer.writerow(
            [
                row["page_name"],
                row["id"],
                row["created_time"] or "",
                row["message"],
                row["permalink_url"] or "",
                row["comment_count"] if row["comment_count"] is not None else "",
                row["reaction_count"] if row["reaction_count"] is not None else "",
                row["share_count"] if row["share_count"] is not None else "",
            ]
        )
    return PlainTextResponse(
        buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=page-posts.csv"},
    )


@app.post("/api/settings/token")
async def save_token(body: TokenIn, x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    updates: dict[str, str] = {}
    if body.access_token.strip():
        updates["META_GRAPH_ACCESS_TOKEN"] = body.access_token.strip()
    if body.app_id.strip():
        updates["META_GRAPH_APP_ID"] = body.app_id.strip()
    if body.app_secret.strip():
        updates["META_GRAPH_APP_SECRET"] = body.app_secret.strip()
    if not updates:
        raise HTTPException(status_code=400, detail="Nhập token hoặc App ID/App Secret")
    upsert_env(updates)
    graph = get_graph_settings()
    synced = None
    if graph.resolved_token:
        synced = await sync_cycle(reason="token_saved")
    return {
        "token_configured": bool(graph.resolved_token),
        "app_id_configured": bool(graph.app_id.strip()),
        "synced": synced,
    }


@app.get("/api/automation")
async def get_automation(x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    return automation_state()


@app.post("/api/automation")
async def set_automation(body: AutomationIn, x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    updates: dict[str, str] = {}
    if body.enabled is not None:
        set_automation_enabled(body.enabled)
        updates["META_GRAPH_AUTO_SYNC"] = "true" if body.enabled else "false"
    if body.interval_sec is not None:
        updates["META_GRAPH_SYNC_INTERVAL_SEC"] = str(body.interval_sec)
    if updates:
        upsert_env(updates)
    if body.enabled:
        await sync_cycle(reason="enabled")
    return automation_state()


@app.post("/api/automation/sync")
async def automation_sync_now(x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    return await sync_cycle(reason="manual")


@app.get("/api/doctor")
async def doctor(
    page: str | None = None,
    x_meta_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _check_token(x_meta_token)
    return await diagnose(get_graph_settings(), page)


@app.get("/api/cl/jobs")
async def cl_jobs(x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    async with session_scope() as session:
        rows = (
            await session.execute(select(ContentLibraryJob).order_by(ContentLibraryJob.id.desc()).limit(50))
        ).scalars().all()
    return {"data": [_job_payload(row) for row in rows]}


@app.post("/api/cl/plan")
async def cl_plan(body: PlanIn, x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    try:
        async with session_scope() as session:
            job = await create_plan(session, q=body.q, since=body.since, until=body.until)
            payload = _job_payload(job)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return payload


@app.get("/api/cl/jobs/{job_id}/notebook")
async def cl_notebook(job_id: int, x_meta_token: str | None = Header(default=None)) -> FileResponse:
    _check_token(x_meta_token)
    async with session_scope() as session:
        job = await session.get(ContentLibraryJob, job_id)
        if job is None or not job.notebook_path:
            raise HTTPException(status_code=404, detail="Không thấy notebook")
        path = Path(job.notebook_path)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File notebook không còn trên máy")
    return FileResponse(path, filename=path.name, media_type="text/x-python")


@app.post("/api/cl/jobs/{job_id}/record")
async def cl_record(job_id: int, body: RecordIn, x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    async with session_scope() as session:
        job = await session.get(ContentLibraryJob, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Không thấy job")
        job.status = "summarized"
        job.result_count = body.matched
        if body.notes.strip():
            job.notes = body.notes.strip()
        payload = _job_payload(job)
    return payload


@app.post("/api/cl/eligibility")
async def cl_eligibility(body: EligibilityIn, x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    return evaluate(
        EligibilityAnswer(
            academic_or_nonprofit=body.academic_or_nonprofit,
            public_interest_research=body.public_interest_research,
            can_use_sre=body.can_use_sre,
            will_not_export_raw=body.will_not_export_raw,
            sanctioned_jurisdiction=body.sanctioned_jurisdiction,
        )
    )


@app.post("/api/cl/mock")
async def cl_mock(body: MockIn, x_meta_token: str | None = Header(default=None)) -> dict[str, Any]:
    _check_token(x_meta_token)
    summary = summarize_posts(search_mock_posts(body.q))
    return {"q": body.q, "mode": "mock", **summary}
