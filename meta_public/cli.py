from __future__ import annotations

import asyncio
import json
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table
from sqlalchemy import select

from fb_poller.config import get_settings
from fb_poller.storage.db import init_db, session_scope
from meta_public.content_library.query_builder import FacebookPostSearch, build_params
from meta_public.graph.export_pa1 import export_permalinks
from meta_public.graph.sync import sync_page_posts
from meta_public.settings import get_content_library_settings, get_graph_settings
from meta_public.storage.models import ContentLibraryJob, MetaPage, MetaPagePost

app = typer.Typer(help="Meta Graph API (Hướng 2) và Content Library (Hướng 3)")
console = Console()


@app.command("init-db")
def meta_init_db() -> None:
    """Tạo bảng meta_pages, meta_page_posts, meta_cl_jobs."""

    async def _run() -> None:
        settings = get_settings()
        await init_db(settings)
        console.print("[green]Meta tables ready[/green] (shared DB với fb-poller)")

    asyncio.run(_run())


@app.command("import-pages")
def import_pages(
    file: Path = typer.Argument(
        ...,
        exists=True,
        readable=True,
        help="Một Page ID hoặc username mỗi dòng",
    ),
) -> None:
    graph = get_graph_settings()

    async def _run() -> None:
        settings = get_settings()
        await init_db(settings)
        lines = [ln.strip() for ln in file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        async with session_scope() as session:
            for page_id in lines:
                row = await session.execute(select(MetaPage).where(MetaPage.page_id == page_id))
                if row.scalar_one_or_none() is None:
                    session.add(MetaPage(page_id=page_id))
        console.print(f"[green]Đã import {len(lines)} page[/green] từ {file}")

    asyncio.run(_run())
    if not graph.access_token:
        console.print(
            "[yellow]Chưa có META_GRAPH_ACCESS_TOKEN — sync sẽ thất bại cho đến khi cấu hình token.[/yellow]"
        )


@app.command("sync-page")
def sync_page_cmd(
    page_id: str = typer.Argument(..., help="Page ID hoặc username"),
) -> None:
    """Đồng bộ published_posts của một Page (PPCA / token hợp lệ)."""

    async def _run() -> None:
        settings = get_settings()
        graph = get_graph_settings()
        await init_db(settings)
        async with session_scope() as session:
            run = await sync_page_posts(session, graph, page_id)
        console.print(f"sync status={run.status} posts_fetched={run.posts_fetched}")

    asyncio.run(_run())


@app.command("sync-all")
def sync_all_cmd() -> None:
    """Đồng bộ lần lượt mọi Page trong DB."""

    async def _run() -> None:
        settings = get_settings()
        graph = get_graph_settings()
        await init_db(settings)
        async with session_scope() as session:
            result = await session.execute(select(MetaPage.page_id))
            page_ids = [row[0] for row in result.all()]
        for pid in page_ids:
            try:
                async with session_scope() as session:
                    run = await sync_page_posts(session, graph, pid)
                console.print(f"[green]{pid}[/green] → {run.posts_fetched} posts")
            except Exception as exc:  # noqa: BLE001
                console.print(f"[red]{pid}[/red] → {exc}")

    asyncio.run(_run())


@app.command("list-posts")
def list_posts(
    page_id: str | None = typer.Option(None, help="Lọc theo Page"),
    limit: int = typer.Option(20, help="Số dòng"),
) -> None:
    async def _run() -> None:
        settings = get_settings()
        await init_db(settings)
        async with session_scope() as session:
            stmt = select(MetaPagePost).order_by(MetaPagePost.created_time.desc()).limit(limit)
            if page_id:
                stmt = stmt.where(MetaPagePost.page_id == page_id)
            rows = (await session.execute(stmt)).scalars().all()

        table = Table(title="Meta Page Posts (Graph API)")
        table.add_column("Page")
        table.add_column("Post ID")
        table.add_column("Created")
        table.add_column("Message preview")
        for row in rows:
            preview = (row.message or "")[:80].replace("\n", " ")
            table.add_row(row.page_id, row.graph_post_id, str(row.created_time or ""), preview)
        console.print(table)

    asyncio.run(_run())


@app.command("export-pa1-urls")
def export_pa1_urls(
    out: Path = typer.Option(
        ...,
        "--out",
        help="File một URL mỗi dòng (đưa vào fb-poller import-urls)",
    ),
    page_id: str | None = typer.Option(None, help="Lọc một Page"),
    limit: int = typer.Option(200, help="Số URL tối đa"),
) -> None:
    """Đẩy permalink từ Graph sang pipeline PA1 comment."""

    async def _run() -> None:
        settings = get_settings()
        await init_db(settings)
        async with session_scope() as session:
            n = await export_permalinks(session, page_id=page_id, limit=limit, out_path=out)
        console.print(f"[green]Đã ghi {n} URL[/green] → {out}")
        console.print("Tiếp theo: fb-poller import-urls " + str(out))

    asyncio.run(_run())


@app.command("cl-plan")
def cl_plan(
    q: str = typer.Option(..., help="Biểu thức search Content Library (AND/OR)"),
    since: int | None = typer.Option(None, help="Unix timestamp bắt đầu"),
    until: int | None = typer.Option(None, help="Unix timestamp kết thúc"),
    save: bool = typer.Option(True, help="Ghi job vào DB"),
) -> None:
    """Lập kế hoạch truy vấn Hướng 3 (chạy thật trên SRE)."""
    search = FacebookPostSearch(q=q, since=since, until=until)
    params = build_params(search)
    console.print("[bold]Params cho SRE client:[/bold]")
    console.print(json.dumps(params, ensure_ascii=False, indent=2))

    cl = get_content_library_settings()
    plan_path = cl.export_dir / "last_query_plan.json"
    plan_path.write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8")
    console.print(f"Đã ghi {plan_path}")

    if save:

        async def _run() -> None:
            settings = get_settings()
            await init_db(settings)
            async with session_scope() as session:
                session.add(
                    ContentLibraryJob(
                        query=q,
                        since_unix=since,
                        until_unix=until,
                        status="planned",
                        notes=str(plan_path),
                    )
                )

        asyncio.run(_run())
        console.print("[green]Đã lưu ContentLibraryJob (planned)[/green]")