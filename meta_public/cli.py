from __future__ import annotations

import asyncio
import json
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table
from sqlalchemy import or_, select

from fb_poller.config import get_settings
from fb_poller.storage.db import init_db, session_scope
from meta_public.content_library.analyze import summarize_posts
from meta_public.content_library.eligibility import EligibilityAnswer, evaluate
from meta_public.content_library.mock_data import search_mock_posts
from meta_public.content_library.notebook import write_notebook
from meta_public.content_library.query_builder import FacebookPostSearch, build_params
from meta_public.demo import seed_demo
from meta_public.graph.client import MetaGraphClient
from meta_public.graph.doctor import diagnose
from meta_public.graph.export_pa1 import export_permalinks
from meta_public.graph.pages import read_page_refs
from meta_public.graph.rate_limit import GraphAPIError
from meta_public.graph.sync import find_page, sync_error, sync_page_posts, sync_post_comments
from meta_public.settings import get_content_library_settings, get_graph_settings
from meta_public.storage.models import ContentLibraryJob, MetaPage, MetaPageComment, MetaPagePost

app = typer.Typer(help="Đọc bài Page công khai qua Graph API và lập truy vấn Content Library")
console = Console()


def _run(coro):  # noqa: ANN001
    return asyncio.run(coro)


@app.command("init-db")
def meta_init_db() -> None:
    """Tạo bảng Page, bài viết, comment và job Content Library."""

    async def _inner() -> None:
        await init_db(get_settings())
        console.print("[green]Đã tạo schema Meta[/green]")

    _run(_inner())


@app.command("doctor")
def doctor_cmd(
    page: str | None = typer.Option(None, help="Page ID hoặc username để thử đọc"),
) -> None:
    """Kiểm tra token và quyền đọc Page."""

    async def _inner() -> None:
        report = await diagnose(get_graph_settings(), page)
        console.print_json(json.dumps(report, ensure_ascii=False, default=str))
        if not report.get("ok"):
            raise typer.Exit(code=1)

    _run(_inner())


@app.command("import-pages")
def import_pages(
    file: Path = typer.Argument(..., exists=True, readable=True, help="Page ID, username hoặc URL, mỗi dòng một Page"),
) -> None:
    graph = get_graph_settings()

    async def _inner() -> None:
        await init_db(get_settings())
        refs = read_page_refs(file.read_text(encoding="utf-8"))
        inserted = 0
        async with session_scope() as session:
            for page_id in refs:
                if await find_page(session, page_id) is None:
                    session.add(MetaPage(page_id=page_id))
                    inserted += 1
        console.print(f"[green]Import {inserted} Page mới[/green] / {len(refs)} dòng hợp lệ từ {file}")

    _run(_inner())
    if not graph.resolved_token:
        console.print("[yellow]Chưa có token Graph. Có thể chạy `fb-poller meta demo` để xem giao diện bằng dữ liệu mẫu.[/yellow]")


@app.command("search-pages")
def search_pages_cmd(
    query: str = typer.Argument(..., help="Từ khóa tìm Page"),
    limit: int = typer.Option(10, help="Số kết quả"),
) -> None:
    """Tìm Page công khai. Cần PPCA hoặc PPMA."""

    async def _inner() -> None:
        async with MetaGraphClient(get_graph_settings()) as client:
            rows = await client.search_pages(query, limit=limit)
        table = Table(title="Kết quả tìm Page")
        table.add_column("ID")
        table.add_column("Tên")
        table.add_column("Link")
        for row in rows:
            table.add_row(str(row.get("id") or ""), str(row.get("name") or ""), str(row.get("link") or ""))
        console.print(table)

    try:
        _run(_inner())
    except GraphAPIError as exc:
        console.print(f"[red]{exc.user_message()}[/red]")
        raise typer.Exit(code=1) from exc


@app.command("sync-page")
def sync_page_cmd(
    page_id: str = typer.Argument(..., help="Page ID, username hoặc URL"),
    full: bool = typer.Option(False, help="Lấy lại tối đa số bài cho phép, không chỉ phần mới"),
    comments: bool = typer.Option(True, help="Đồng bộ comment công khai"),
) -> None:
    """Đồng bộ bài viết và comment của một Page."""

    async def _inner() -> None:
        await init_db(get_settings())
        async with session_scope() as session:
            run = await sync_page_posts(
                session,
                get_graph_settings(),
                page_id,
                full=full,
                with_comments=comments,
            )
            err = sync_error(run)
        if err:
            message = err.user_message() if isinstance(err, GraphAPIError) else str(err)
            console.print(f"[red]sync lỗi[/red] {message}")
            raise typer.Exit(code=1)
        console.print(
            f"[green]sync ok[/green] posts={run.posts_fetched} comments={run.comments_fetched}"
        )

    _run(_inner())


@app.command("sync-all")
def sync_all_cmd(
    full: bool = typer.Option(False, help="Full sync cho mọi Page"),
    comments: bool = typer.Option(True, help="Đồng bộ comment công khai"),
) -> None:
    """Đồng bộ lần lượt mọi Page đã import."""

    async def _inner() -> None:
        await init_db(get_settings())
        async with session_scope() as session:
            page_ids = [row[0] for row in (await session.execute(select(MetaPage.page_id))).all()]
        if not page_ids:
            console.print("[yellow]Chưa có Page. Chạy import-pages trước.[/yellow]")
            raise typer.Exit(code=1)
        failed = 0
        for pid in page_ids:
            async with session_scope() as session:
                run = await sync_page_posts(session, get_graph_settings(), pid, full=full, with_comments=comments)
                err = sync_error(run)
            if err:
                failed += 1
                message = err.user_message() if isinstance(err, GraphAPIError) else str(err)
                console.print(f"[red]{pid}[/red] {message}")
            else:
                console.print(f"[green]{pid}[/green] posts={run.posts_fetched} comments={run.comments_fetched}")
        if failed:
            raise typer.Exit(code=1)

    _run(_inner())


@app.command("sync-comments")
def sync_comments_cmd(
    post_id: str = typer.Argument(..., help="Graph post id, dạng pageId_postId"),
) -> None:
    """Đồng bộ comment của một bài đã lưu."""

    async def _inner() -> None:
        await init_db(get_settings())
        async with session_scope() as session:
            post = await session.scalar(select(MetaPagePost).where(MetaPagePost.graph_post_id == post_id))
            if post is None:
                console.print("[red]Chưa có bài này trong DB. Sync Page trước.[/red]")
                raise typer.Exit(code=1)
            async with MetaGraphClient(get_graph_settings()) as client:
                count = await sync_post_comments(session, client, post)
        console.print(f"[green]Đã lưu {count} comment[/green]")

    try:
        _run(_inner())
    except GraphAPIError as exc:
        console.print(f"[red]{exc.user_message()}[/red]")
        raise typer.Exit(code=1) from exc


@app.command("list-posts")
def list_posts(
    page_id: str | None = typer.Option(None, help="Lọc theo Page"),
    q: str | None = typer.Option(None, help="Tìm trong nội dung"),
    limit: int = typer.Option(20, help="Số dòng"),
) -> None:
    async def _inner() -> None:
        await init_db(get_settings())
        async with session_scope() as session:
            stmt = select(MetaPagePost).order_by(MetaPagePost.created_time.desc()).limit(limit)
            if page_id:
                page = await find_page(session, page_id)
                keys = {page_id}
                if page:
                    keys.add(page.page_id)
                    if page.graph_id:
                        keys.add(page.graph_id)
                stmt = stmt.where(MetaPagePost.page_id.in_(keys))
            if q:
                like = f"%{q}%"
                stmt = stmt.where(or_(MetaPagePost.message.ilike(like), MetaPagePost.story.ilike(like)))
            rows = (await session.execute(stmt)).scalars().all()

        table = Table(title="Bài viết Page")
        table.add_column("Page")
        table.add_column("Thời gian")
        table.add_column("Nội dung")
        for row in rows:
            preview = (row.message or row.story or "")[:90].replace("\n", " ")
            table.add_row(row.page_id, str(row.created_time or ""), preview)
        console.print(table)

    _run(_inner())


@app.command("show-post")
def show_post(post_id: str = typer.Argument(..., help="Graph post id")) -> None:
    """In nội dung một bài và comment đã lưu."""

    async def _inner() -> None:
        await init_db(get_settings())
        async with session_scope() as session:
            post = await session.scalar(select(MetaPagePost).where(MetaPagePost.graph_post_id == post_id))
            if post is None:
                console.print("[red]Không thấy bài viết[/red]")
                raise typer.Exit(code=1)
            comments = (
                await session.execute(
                    select(MetaPageComment)
                    .where(MetaPageComment.graph_post_id == post_id)
                    .order_by(MetaPageComment.created_time.asc())
                )
            ).scalars().all()
        console.print(f"[bold]{post.graph_post_id}[/bold] {post.created_time or ''}")
        console.print(post.message or post.story or "")
        if post.permalink_url:
            console.print(post.permalink_url)
        console.print(f"\n{len(comments)} comment")
        for item in comments:
            prefix = "  ↳ " if item.parent_key else "- "
            console.print(f"{prefix}{item.message or ''}")

    _run(_inner())


@app.command("export-pa1-urls")
def export_pa1_urls(
    out: Path = typer.Option(..., "--out", help="File URL để fb-poller import-urls"),
    page_id: str | None = typer.Option(None, help="Lọc một Page"),
    limit: int = typer.Option(200, help="Số URL tối đa"),
) -> None:
    """Xuất permalink sang pipeline đọc comment PA1 nếu cần."""

    async def _inner() -> None:
        await init_db(get_settings())
        async with session_scope() as session:
            n = await export_permalinks(session, page_id=page_id, limit=limit, out_path=out)
        console.print(f"[green]Đã ghi {n} URL[/green] → {out}")

    _run(_inner())


@app.command("demo")
def demo_cmd() -> None:
    """Nạp dữ liệu mẫu để xem giao diện khi chưa có token Meta."""

    async def _inner() -> None:
        await init_db(get_settings())
        async with session_scope() as session:
            stats = await seed_demo(session)
        console.print(
            f"[green]Đã nạp dữ liệu mẫu[/green] pages={stats['pages']} posts={stats['posts']} comments={stats['comments']}"
        )
        console.print("Mở giao diện: fb-poller meta serve")

    _run(_inner())


@app.command("start")
def start_cmd(
    host: str | None = typer.Option(None, help="Mặc định META_GRAPH_UI_HOST hoặc 127.0.0.1"),
    port: int | None = typer.Option(None, help="Mặc định META_GRAPH_UI_PORT hoặc 8091"),
) -> None:
    """Tự chuẩn bị dữ liệu, bật giao diện và đồng bộ định kỳ nếu đã có token."""
    serve_cmd(host=host, port=port)


@app.command("serve")
def serve_cmd(
    host: str | None = typer.Option(None, help="Mặc định META_GRAPH_UI_HOST hoặc 127.0.0.1"),
    port: int | None = typer.Option(None, help="Mặc định META_GRAPH_UI_PORT hoặc 8091"),
) -> None:
    """Mở giao diện đọc bài và comment đã lưu."""
    import uvicorn

    graph = get_graph_settings()
    bind_host = host or graph.ui_host
    bind_port = port or graph.ui_port
    console.print(f"Giao diện: http://{bind_host}:{bind_port}")
    uvicorn.run("meta_public.web:app", host=bind_host, port=bind_port, log_level="info")


@app.command("watch")
def watch_cmd(
    interval_sec: int = typer.Option(900, help="Chu kỳ đồng bộ, mặc định 15 phút"),
) -> None:
    """Đồng bộ định kỳ mọi Page. Dừng bằng Ctrl+C."""

    async def _inner() -> None:
        await init_db(get_settings())
        while True:
            async with session_scope() as session:
                page_ids = [row[0] for row in (await session.execute(select(MetaPage.page_id))).all()]
            for pid in page_ids:
                async with session_scope() as session:
                    run = await sync_page_posts(session, get_graph_settings(), pid)
                    err = sync_error(run)
                if err:
                    console.print(f"[red]{pid}[/red] {err}")
                else:
                    console.print(f"[green]{pid}[/green] posts={run.posts_fetched} comments={run.comments_fetched}")
            await asyncio.sleep(max(60, interval_sec))

    try:
        _run(_inner())
    except KeyboardInterrupt:
        console.print("Đã dừng watch")


@app.command("cl-eligibility")
def cl_eligibility(
    academic: bool = typer.Option(..., help="Tổ chức học thuật hoặc phi lợi nhuận"),
    public_interest: bool = typer.Option(..., help="Nghiên cứu lợi ích công"),
    sre: bool = typer.Option(..., help="Có thể làm việc trong Meta SRE"),
    no_export: bool = typer.Option(..., help="Cam kết không xuất dữ liệu raw"),
    sanctioned: bool = typer.Option(False, help="Thuộc khu vực bị hạn chế"),
) -> None:
    """Kiểm tra điều kiện nộp đơn Content Library. Không thay thế xét duyệt của Meta."""
    result = evaluate(
        EligibilityAnswer(
            academic_or_nonprofit=academic,
            public_interest_research=public_interest,
            can_use_sre=sre,
            will_not_export_raw=no_export,
            sanctioned_jurisdiction=sanctioned,
        )
    )
    console.print_json(json.dumps(result, ensure_ascii=False))
    if not result["eligible_to_apply"]:
        raise typer.Exit(code=2)


@app.command("cl-plan")
def cl_plan(
    q: str = typer.Option(..., help="Biểu thức Content Library, từ đơn + toán tử & | -"),
    since: int | None = typer.Option(None, help="Unix timestamp bắt đầu"),
    until: int | None = typer.Option(None, help="Unix timestamp kết thúc"),
) -> None:
    """Lập truy vấn Hướng 3 và sinh notebook để chạy trong SRE."""
    search = FacebookPostSearch(q=q, since=since, until=until)
    params = build_params(search)
    cl = get_content_library_settings()
    stamp = params.get("since") or "all"
    notebook = cl.export_dir / f"cl_query_{stamp}.py"
    write_notebook(search, notebook, cl)
    plan_path = cl.export_dir / "last_query_plan.json"
    plan_path.write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8")
    console.print("[bold]Params Content Library[/bold]")
    console.print_json(json.dumps(params, ensure_ascii=False))
    console.print(f"Notebook SRE: {notebook}")

    async def _inner() -> None:
        await init_db(get_settings())
        async with session_scope() as session:
            session.add(
                ContentLibraryJob(
                    query=q,
                    since_unix=since,
                    until_unix=until,
                    status="planned",
                    notebook_path=str(notebook),
                    notes=str(plan_path),
                )
            )

    _run(_inner())
    console.print("[green]Đã lưu job planned[/green]. Chạy notebook trong SRE, rồi ghi kết quả tổng hợp bằng cl-record.")


@app.command("cl-mock")
def cl_mock(
    q: str = typer.Option("ha noi", help="Truy vấn thử trên dữ liệu giả"),
) -> None:
    """Chạy pipeline phân tích Hướng 3 trên dữ liệu giả, không gọi Meta."""
    rows = search_mock_posts(q)
    summary = summarize_posts(rows)
    console.print_json(json.dumps({"q": q, "mode": "mock", **summary}, ensure_ascii=False))


@app.command("cl-record")
def cl_record(
    job_id: int = typer.Argument(..., help="ID job trong meta_cl_jobs"),
    matched: int = typer.Option(..., help="Số bài khớp, chỉ số tổng hợp"),
    notes: str = typer.Option("", help="Ghi chú tổng hợp, không dán nội dung bài"),
) -> None:
    """Ghi kết quả tổng hợp sau khi chạy trong SRE."""

    async def _inner() -> None:
        await init_db(get_settings())
        async with session_scope() as session:
            job = await session.get(ContentLibraryJob, job_id)
            if job is None:
                console.print("[red]Không thấy job[/red]")
                raise typer.Exit(code=1)
            job.status = "summarized"
            job.result_count = matched
            if notes:
                job.notes = notes
        console.print(f"[green]Đã ghi tổng hợp cho job {job_id}[/green]")

    _run(_inner())


@app.command("cl-jobs")
def cl_jobs() -> None:
    async def _inner() -> None:
        await init_db(get_settings())
        async with session_scope() as session:
            rows = (
                await session.execute(select(ContentLibraryJob).order_by(ContentLibraryJob.id.desc()).limit(30))
            ).scalars().all()
        table = Table(title="Content Library jobs")
        table.add_column("ID")
        table.add_column("Query")
        table.add_column("Status")
        table.add_column("Matched")
        for row in rows:
            table.add_row(str(row.id), row.query, row.status, "" if row.result_count is None else str(row.result_count))
        console.print(table)

    _run(_inner())
