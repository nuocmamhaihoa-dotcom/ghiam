from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select

from fb_poller.config import get_settings
from fb_poller.storage.db import init_db, session_scope
from meta_public.demo import seed_demo
from meta_public.graph.pages import read_page_refs
from meta_public.graph.sync import sync_error, sync_page_posts
from meta_public.page_store import add_pages
from meta_public.settings import get_graph_settings
from meta_public.storage.models import MetaPage, MetaPagePost

logger = logging.getLogger(__name__)

_task: asyncio.Task[None] | None = None
_lock = asyncio.Lock()
_state: dict[str, Any] = {
    "enabled": True,
    "interval_sec": 900,
    "running": False,
    "last_started_at": None,
    "last_finished_at": None,
    "last_error": None,
    "last_result": [],
    "bootstrap": {},
}


def automation_state() -> dict[str, Any]:
    graph = get_graph_settings()
    return {
        **_state,
        "enabled": bool(graph.auto_sync and _state.get("enabled", True)),
        "interval_sec": int(graph.sync_interval_sec or 900),
        "refresh_sec": int(graph.ui_refresh_sec or 20),
        "token_configured": bool(graph.resolved_token),
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_demo_page(page_id: str) -> bool:
    return page_id.startswith("demo-") or page_id.startswith("demo.")


async def bootstrap() -> dict[str, Any]:
    """Chuẩn bị DB, nạp Page từ file, và dữ liệu mẫu nếu chưa có gì để đọc."""
    await init_db(get_settings())
    graph = get_graph_settings()
    imported = 0
    seeded = False

    pages_file = graph.pages_file
    if pages_file.is_file():
        refs = read_page_refs(pages_file.read_text(encoding="utf-8"))
        if refs:
            async with session_scope() as session:
                result = await add_pages(session, "\n".join(refs))
                imported = len(result["inserted"])

    async with session_scope() as session:
        page_count = await session.scalar(select(func.count()).select_from(MetaPage)) or 0
        post_count = await session.scalar(select(func.count()).select_from(MetaPagePost)) or 0
        if graph.auto_demo and not graph.resolved_token and post_count == 0:
            await seed_demo(session)
            seeded = True
            page_count = await session.scalar(select(func.count()).select_from(MetaPage)) or 0
            post_count = await session.scalar(select(func.count()).select_from(MetaPagePost)) or 0

    summary = {
        "imported_pages": imported,
        "seeded_demo": seeded,
        "pages": page_count,
        "posts": post_count,
        "token_configured": bool(graph.resolved_token),
    }
    _state["bootstrap"] = summary
    return summary


async def sync_cycle(*, reason: str = "auto") -> dict[str, Any]:
    graph = get_graph_settings()
    if not graph.resolved_token:
        result = {"reason": reason, "skipped": "missing_token", "pages": []}
        _state["last_result"] = []
        _state["last_error"] = None
        _state["last_finished_at"] = _now()
        return result

    async with _lock:
        _state["running"] = True
        _state["last_started_at"] = _now()
        _state["last_error"] = None
        pages_out: list[dict[str, Any]] = []
        try:
            async with session_scope() as session:
                page_ids = [row[0] for row in (await session.execute(select(MetaPage.page_id))).all()]
            for page_id in page_ids:
                if is_demo_page(page_id):
                    continue
                async with session_scope() as session:
                    run = await sync_page_posts(session, graph, page_id)
                    err = sync_error(run)
                pages_out.append(
                    {
                        "page_id": page_id,
                        "status": run.status,
                        "posts_fetched": run.posts_fetched,
                        "comments_fetched": run.comments_fetched,
                        "error": str(err) if err else None,
                    }
                )
            _state["last_result"] = pages_out
            failed = [row for row in pages_out if row.get("error")]
            if failed:
                _state["last_error"] = f"{len(failed)} Page lỗi"
        except Exception as exc:  # noqa: BLE001
            logger.exception("Auto sync failed")
            _state["last_error"] = str(exc)
        finally:
            _state["running"] = False
            _state["last_finished_at"] = _now()
        return {"reason": reason, "skipped": None, "pages": pages_out}


async def _loop() -> None:
    # Đồng bộ ngay khi khởi động nếu đã có token, rồi lặp theo chu kỳ.
    await sync_cycle(reason="startup")
    while True:
        interval = max(60, int(get_graph_settings().sync_interval_sec or 900))
        _state["interval_sec"] = interval
        await asyncio.sleep(interval)
        if get_graph_settings().auto_sync and _state.get("enabled", True):
            await sync_cycle(reason="interval")


async def start_automation() -> None:
    global _task
    await bootstrap()
    graph = get_graph_settings()
    _state["enabled"] = bool(graph.auto_sync)
    _state["interval_sec"] = int(graph.sync_interval_sec or 900)
    if graph.auto_sync and (_task is None or _task.done()):
        _task = asyncio.create_task(_loop())


async def stop_automation() -> None:
    global _task
    if _task is not None:
        _task.cancel()
        try:
            await _task
        except asyncio.CancelledError:
            pass
        _task = None
    _state["running"] = False


def set_automation_enabled(enabled: bool) -> None:
    _state["enabled"] = enabled
