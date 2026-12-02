from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table
from sqlalchemy import func, select

from fb_poller.cleaner import (
    CleanReport,
    apply_blocked_reason,
    apply_plan,
    category_catalog,
    format_bytes,
    purge_quarantine,
    quarantine_dir_for,
    report_dict,
    restore_quarantine,
    run_clean,
    summarize_categories,
)
from fb_poller.pc_maintenance import (
    StartupEntry,
    SystemReport,
    VacuumResult,
    apply_system,
    inspect_system,
    list_startup,
    load_rule_file,
    startup_payload,
    system_payload,
    vacuum_databases,
    vacuum_payload,
)
from fb_poller.config import ROOT, get_settings
from fb_poller.journal import list_local, remember, remember_quietly
from fb_poller.orchestrator.runner import run_poller
from fb_poller.storage.db import init_db, session_scope
from fb_poller.storage.models import Comment, PollRun, Post, PostStatus, Tier
from fb_poller.storage.repo import PostRepo
from fb_poller.obs.metrics import Metrics
from fb_poller.workers.job_hot import poll_post
from fb_poller.workers.browser_pool import BrowserPool
from fb_poller.workers.proxy_manager import ProxyManager, import_proxy_files
from fb_poller.workers.types import PostJob

app = typer.Typer(add_completion=False, no_args_is_help=True)
console = Console()


@app.command("init-db")
def init_db_cmd() -> None:
    """Create database tables."""
    settings = get_settings()
    remember_quietly(summary="Tạo schema database", kind="cli", source="cli")

    async def _run() -> None:
        await init_db(settings)
        console.print(f"[green]DB ready[/green] {settings.database_url}")

    asyncio.run(_run())


@app.command("import-urls")
def import_urls(
    file: Path = typer.Argument(..., exists=True, readable=True, help="Text file, one Facebook post URL per line"),
) -> None:
    """Import post URLs into the database."""
    settings = get_settings()
    urls = [ln.strip() for ln in file.read_text(encoding="utf-8").splitlines()]
    remember_quietly(summary=f"Import URL từ {file} ({len(urls)} dòng)", kind="cli", source="cli")

    async def _run() -> None:
        await init_db(settings)
        async with session_scope() as session:
            inserted, skipped = await PostRepo(session, settings).upsert_urls(urls)
        console.print(f"inserted={inserted} skipped={skipped} total_lines={len(urls)}")

    asyncio.run(_run())


@app.command("import-proxies")
def import_proxies_cmd() -> None:
    """Import proxies from data/proxies_static.txt and data/proxies_4g.txt."""
    settings = get_settings()
    remember_quietly(summary="Import proxy từ file static/4g", kind="cli", source="cli")

    async def _run() -> None:
        await init_db(settings)
        result = await import_proxy_files(settings)
        console.print(result)

    asyncio.run(_run())


@app.command("rebalance-hot")
def rebalance_hot(
    hot_size: Optional[int] = typer.Option(None, help="Override HOT_SIZE"),
) -> None:
    """Force hot tier to HOT_SIZE posts."""
    settings = get_settings()
    if hot_size is not None:
        settings.hot_size = hot_size
    remember_quietly(summary=f"Rebalance hot size={settings.hot_size}", kind="cli", source="cli")

    async def _run() -> None:
        await init_db(settings)
        async with session_scope() as session:
            stats = await PostRepo(session, settings).rebalance_hot()
            counts = await PostRepo(session, settings).count_by_tier()
        console.print({"rebalance": stats, "tiers": counts})

    asyncio.run(_run())


@app.command("set-tier")
def set_tier(
    post_id: int,
    tier: str = typer.Argument(..., help="hot|warm|cold"),
) -> None:
    if tier not in {t.value for t in Tier}:
        raise typer.BadParameter("tier must be hot|warm|cold")
    settings = get_settings()
    remember_quietly(summary=f"Gán post {post_id} sang {tier}", kind="cli", source="cli")

    async def _run() -> None:
        await init_db(settings)
        async with session_scope() as session:
            await PostRepo(session, settings).set_tier(post_id, tier)
        console.print(f"post {post_id} -> {tier}")

    asyncio.run(_run())


@app.command("status")
def status_cmd() -> None:
    """Show counts and recent poll runs."""
    settings = get_settings()

    async def _run() -> None:
        await init_db(settings)
        async with session_scope() as session:
            tiers = await PostRepo(session, settings).count_by_tier()
            posts = await session.scalar(select(func.count()).select_from(Post))
            comments = await session.scalar(select(func.count()).select_from(Comment))
            hidden = await session.scalar(
                select(func.count()).select_from(Post).where(Post.status == PostStatus.guest_hidden.value)
            )
            runs = (
                await session.execute(select(PollRun).order_by(PollRun.id.desc()).limit(10))
            ).scalars().all()

        table = Table(title="fb-poller")
        table.add_column("key")
        table.add_column("value")
        table.add_row("posts", str(posts))
        table.add_row("comments", str(comments))
        table.add_row("guest_hidden", str(hidden))
        table.add_row("tiers", str(tiers))
        table.add_row("hot_interval_sec", str(settings.hot_interval_sec))
        table.add_row("workers", str(settings.workers))
        console.print(table)

        if runs:
            rt = Table(title="last poll_runs")
            rt.add_column("id")
            rt.add_column("post")
            rt.add_column("tier")
            rt.add_column("ms")
            rt.add_column("new")
            rt.add_column("err")
            for r in runs:
                rt.add_row(
                    str(r.id),
                    str(r.post_id),
                    r.tier,
                    str(r.latency_ms or "-"),
                    str(r.inserted_new),
                    r.error_code or "",
                )
            console.print(rt)

    asyncio.run(_run())


@app.command("probe")
def probe_cmd(
    limit: int = typer.Option(10, help="How many posts to probe"),
    workers: int = typer.Option(1, help="Browser workers for probe"),
) -> None:
    """Probe guest visibility for the first N active posts."""
    settings = get_settings()
    settings.workers = workers
    remember_quietly(summary=f"Probe {limit} bài với {workers} worker", kind="cli", source="cli")

    async def _run() -> None:
        await init_db(settings)
        async with session_scope() as session:
            posts = list(
                (
                    await session.scalars(
                        select(Post)
                        .where(Post.status == PostStatus.active.value)
                        .order_by(Post.id.asc())
                        .limit(limit)
                    )
                ).all()
            )
        if not posts:
            console.print("[yellow]No posts. import-urls first.[/yellow]")
            return

        proxy_manager = ProxyManager(settings)
        await proxy_manager.load_for_worker(workers)
        proxies = [proxy_manager.for_slot(i) for i in range(workers)]
        pool = BrowserPool(settings)
        await pool.start(proxies, workers)
        try:
            for idx, post in enumerate(posts):
                worker = pool.workers[idx % workers]
                job = PostJob(id=post.id, url=post.url, tier=post.tier)
                outcome = await poll_post(
                    settings=settings,
                    pool=pool,
                    worker=worker,
                    job=job,
                    proxy_manager=proxy_manager,
                )
                console.print(outcome)
        finally:
            await pool.close()

    asyncio.run(_run())


@app.command("doctor")
def doctor_cmd() -> None:
    """Check PC resources and local PA1 configuration."""
    from fb_poller.obs.doctor import run_doctor

    run_doctor()


@app.command("clean")
def clean_cmd(
    apply: bool = typer.Option(False, "--apply", help="Dọn thật. Mặc định chỉ xem trước."),
    yes: bool = typer.Option(False, "--yes", help="Không hỏi lại khi đã có --apply."),
    when_low: bool = typer.Option(False, "--when-low", help="Chỉ dọn khi ổ ở mức thấp hoặc nguy kịch."),
    only: str = typer.Option("", "--only", help="Chỉ các nhóm, cách nhau bởi dấu phẩy. --list-rules để xem."),
    skip: str = typer.Option("", "--skip", help="Bỏ các nhóm, cách nhau bởi dấu phẩy."),
    exclude: Optional[list[str]] = typer.Option(None, "--exclude", help="Thêm loại trừ. Có thể lặp. Không gỡ bảo vệ có sẵn."),
    min_temp_hours: int = typer.Option(24, min=1, help="Chỉ xoá file tạm cũ hơn số giờ này."),
    log_keep_days: int = typer.Option(7, min=1, help="Giữ log poller mới hơn số ngày này."),
    cache_min_hours: int = typer.Option(1, min=0, help="Chỉ xoá cache trình duyệt cũ hơn số giờ này."),
    top: int = typer.Option(8, min=0, max=100, help="Số file lớn nhất cần in."),
    quarantine: bool = typer.Option(True, "--quarantine/--no-quarantine", help="Chuyển vào kho cách ly thay vì xoá hẳn."),
    retention_days: int = typer.Option(3, min=1, help="Giữ bản cách ly từng này ngày, rồi mới xoá hẳn."),
    vacuum: bool = typer.Option(False, "--vacuum", help="Thu nhỏ SQLite trong data/ và control_data/ khi không bị khoá."),
    system: bool = typer.Option(False, "--system", help="Xoá gói apt đã tải và gọi journalctl --vacuum-size. Không dùng sudo."),
    startup: bool = typer.Option(False, "--startup", help="Liệt kê mọi mục tự chạy. Lệnh không tắt mục nào."),
    list_rules: bool = typer.Option(False, "--list-rules", help="In các nhóm và mức tuổi tối thiểu, rồi thoát."),
    restore: bool = typer.Option(False, "--restore", help="Trả file trong kho cách ly về chỗ cũ. Không dọn thêm."),
    purge: bool = typer.Option(False, "--purge-quarantine", help="Xoá bản cách ly đã quá hạn."),
    json_out: bool = typer.Option(False, "--json", help="In JSON để script đọc."),
) -> None:
    """Dọn file tạm, cache trình duyệt và log cũ để PC chạy ổn định."""
    if list_rules:
        _print_rules()
        return
    if restore and apply:
        console.print("[yellow]Chọn một việc: --restore hoặc --apply.[/yellow]")
        raise typer.Exit(code=2)
    quarantine_dir = quarantine_dir_for(ROOT)
    if restore:
        restored = restore_quarantine(quarantine_dir, project_root=ROOT)
        _print_restore(restored.restored, restored.bytes_restored, restored.errors, json_out=json_out)
        return
    if purge and not apply:
        removed, freed = purge_quarantine(
            quarantine_dir,
            project_root=ROOT,
            now=datetime.now(timezone.utc),
            retention_days=retention_days,
        )
        _print_purge(removed, freed, json_out=json_out)
        return

    rules = load_rule_file(ROOT / "data" / "clean-rules.json")
    if not json_out:
        console.print("Đang quét rác an toàn (chưa xoá)...")
    try:
        report = run_clean(
            project_root=ROOT,
            min_temp_hours=min_temp_hours,
            log_keep_days=log_keep_days,
            cache_min_hours=cache_min_hours,
            when_low=False,
            only=_groups(only),
            skip=_groups(skip),
            extra_excludes=tuple(exclude or ()) + rules.excludes,
            disabled_categories=set(rules.disabled),
            min_age_hours=rules.ages(),
            top=top,
            quarantine=quarantine,
            retention_days=retention_days,
        )
    except ValueError as exc:
        console.print(f"[yellow]{exc}[/yellow]")
        raise typer.Exit(code=2) from exc
    report.plan.warnings.extend(rules.warnings)
    report.skipped_reason = apply_blocked_reason(when_low=when_low, disk=report.disk)
    startup_rows = list_startup(Path.home(), platform=os.name, include_system=True)
    vacuum_rows: list[VacuumResult] | None = None
    system_report: SystemReport | None = None
    if vacuum:
        free = None if report.disk is None else report.disk.free
        vacuum_rows = vacuum_databases(ROOT, apply=False, free_bytes=free)
    if system:
        system_report = inspect_system()

    will_change = bool(report.plan.items) or vacuum or system
    if apply and report.skipped_reason is None and will_change:
        if not yes and not _confirm_clean(
            report,
            quarantine=quarantine,
            retention_days=retention_days,
            vacuum=vacuum,
            system=system,
        ):
            raise typer.Exit(code=2)
        level = None if report.disk is None else report.disk.level
        report.applied = apply_plan(
            report.plan,
            quarantine_dir=quarantine_dir if quarantine else None,
            project_root=ROOT,
            disk_level=level,
            retention_days=retention_days,
        )
        if vacuum:
            free_after = None if report.disk is None else report.disk.free
            vacuum_rows = vacuum_databases(ROOT, apply=True, free_bytes=free_after)
        if system and system_report is not None:
            system_report = apply_system(system_report, apt_archives=Path("/var/cache/apt/archives"))
        applied = report.applied
        remember_quietly(
            summary=(
                f"Dọn rác: xoá {applied.deleted_files}, cách ly {applied.quarantined_files}, "
                f"cắt {applied.trimmed_files} log, giải phóng {format_bytes(applied.bytes_freed)}"
            ),
            kind="cli",
            source="cli",
        )
    if json_out:
        payload = report_dict(report)
        payload["startup"] = startup_payload(startup_rows)
        payload["vacuum"] = None if vacuum_rows is None else vacuum_payload(vacuum_rows)
        payload["system"] = None if system_report is None else system_payload(system_report)
        console.print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    _print_clean(
        report,
        requested_apply=apply,
        startup_rows=startup_rows,
        show_startup=startup,
        vacuum_rows=vacuum_rows,
        system_report=system_report,
        quarantine=quarantine,
        retention_days=retention_days,
    )


@app.command("kpi")
def kpi_cmd(
    tail: int = typer.Option(500, help="Last N metric rows to analyze"),
) -> None:
    """Summarize PA1 KPI from metrics JSONL (gate before Hot @ 30s)."""
    settings = get_settings()
    path = settings.data_dir / "metrics" / f"{settings.worker_id}.jsonl"
    if not path.exists():
        console.print(f"[yellow]No metrics file yet:[/yellow] {path}")
        raise typer.Exit(1)

    lines = path.read_text(encoding="utf-8").splitlines()[-tail:]
    m = Metrics(window=tail)
    for line in lines:
        try:
            row = __import__("json").loads(line)
        except Exception:
            continue
        m.record(
            ok=bool(row.get("ok")),
            latency_ms=int(row.get("latency_ms") or 0),
            fetched=int(row.get("fetched") or 0),
            inserted=int(row.get("inserted") or 0),
            error_code=row.get("error_code"),
            post_id=int(row.get("post_id") or 0),
            tier=str(row.get("tier") or ""),
            worker_slot=int(row.get("worker_slot") or 0),
        )
    snap = m.snapshot()
    table = Table(title="PA1 KPI")
    table.add_column("key")
    table.add_column("value")
    for k, v in snap.items():
        table.add_row(k, str(v))
    console.print(table)
    if snap.get("ready_for_30s"):
        console.print("[green]Gate OK — can try HOT_INTERVAL_SEC=30[/green]")
    else:
        console.print("[yellow]Gate NOT ready — keep HOT_INTERVAL_SEC=45[/yellow]")


@app.command("run")
def run_cmd(
    workers: Optional[int] = typer.Option(None, help="Override WORKERS"),
    hot_interval: Optional[int] = typer.Option(None, help="Override HOT_INTERVAL_SEC"),
) -> None:
    """Start scheduler + browser workers (PA1)."""
    settings = get_settings()
    if workers is not None:
        settings.workers = workers
    if hot_interval is not None:
        settings.hot_interval_sec = hot_interval
    remember_quietly(
        summary=f"Bật poller {settings.workers} worker, hot {settings.hot_interval_sec}s",
        kind="cli",
        source="cli",
    )
    console.print(
        f"Starting PA1 poller workers={settings.workers} "
        f"hot_interval={settings.hot_interval_sec}s hot_size={settings.hot_size}"
    )
    try:
        asyncio.run(run_poller(settings))
    except KeyboardInterrupt:
        console.print("[yellow]stopped[/yellow]")


@app.command("sync-push")
def sync_push_cmd(
    control_url: str = typer.Option(..., "--control-url", envvar="CONTROL_URL", help="LAN server base URL"),
    machine_id: str = typer.Option("local", "--machine-id", envvar="MACHINE_ID"),
    token: str = typer.Option("", "--token", envvar="CONTROL_TOKEN"),
    limit: int = typer.Option(2000, help="Max comments to push per call"),
) -> None:
    """Push local comments to the high-bandwidth LAN PC server."""
    from fb_poller.cli.sync_push import push_comments

    settings = get_settings()
    remember_quietly(summary=f"Đẩy comment lên {control_url}", kind="cli", source="cli")

    async def _run() -> None:
        result = await push_comments(
            settings=settings,
            control_url=control_url,
            machine_id=machine_id,
            token=token,
            limit=limit,
        )
        console.print(result)

    asyncio.run(_run())


@app.command("note")
def note_cmd(
    text: str = typer.Argument(..., help="What you just did, in your own words"),
) -> None:
    """Remember one action so you can look it up later."""
    entry = remember(summary=text, kind="note", source="cli")
    if entry.get("pushed"):
        console.print(f"[green]Đã ghi[/green] {entry['at']} — {entry['summary']} (có trên hub)")
        return
    if os.environ.get("CONTROL_URL", "").strip():
        console.print(
            f"[green]Đã ghi trên máy này[/green] {entry['at']} — {entry['summary']}\n"
            "[yellow]Hub chưa nhận. Kiểm tra CONTROL_URL và CONTROL_TOKEN.[/yellow]"
        )
        return
    console.print(
        f"[green]Đã ghi trên máy này[/green] {entry['at']} — {entry['summary']}\n"
        "Xem lại: fb-poller actions"
    )


@app.command("actions")
def actions_cmd(
    q: str = typer.Option("", "--q", help="Filter by keyword"),
    limit: int = typer.Option(30, help="How many recent actions to show"),
) -> None:
    """Show actions you recorded on this machine."""
    rows = list_local(q=q, limit=limit)
    if not rows:
        console.print("[yellow]Chưa có thao tác nào được ghi.[/yellow]")
        console.print("Ghi tay: fb-poller note \"đã import URL và rebalance hot\"")
        return
    table = Table(title="Nhật ký thao tác")
    table.add_column("Thời gian")
    table.add_column("Loại")
    table.add_column("Thao tác")
    for row in rows:
        table.add_row(str(row.get("at") or ""), str(row.get("kind") or ""), str(row.get("summary") or ""))
    console.print(table)


def _groups(raw: str) -> set[str] | None:
    parts = {part.strip().casefold() for part in raw.split(",") if part.strip()}
    return parts or None


def _confirm_clean(
    report: CleanReport,
    *,
    quarantine: bool,
    retention_days: int,
    vacuum: bool,
    system: bool,
) -> bool:
    if not sys.stdin.isatty():
        console.print("[yellow]Chưa dọn.[/yellow] Thêm --yes khi chạy không có người trực.")
        return False
    bits: list[str] = []
    if report.plan.items:
        bits.append(f"{len(report.plan.items)} file rác, khoảng {format_bytes(report.plan.reclaimable_bytes())}")
    if vacuum:
        bits.append("thu nhỏ SQLite nếu file không bị khoá")
    if system:
        bits.append("xoá gói .deb đã tải và thu journal nếu có quyền")
    detail = "; ".join(bits)
    level = None if report.disk is None else report.disk.level
    if quarantine and level == "critical":
        where = f"Ổ đang nguy kịch: file tạo lại được bị xoá hẳn, log được cách ly {retention_days} ngày"
    elif quarantine:
        where = f"File xoá được chuyển vào data/clean-quarantine, giữ {retention_days} ngày"
    else:
        where = "Xoá hẳn, không giữ bản để hoàn tác"
    return typer.confirm(f"{where}. Tiếp tục ({detail})?")


def _print_rules() -> None:
    table = Table(title="Nhóm được dọn")
    table.add_column("Nhóm")
    table.add_column("Tối thiểu")
    table.add_column("Việc nhóm này làm")
    for key, description, floor in category_catalog():
        table.add_row(key, f"{floor} giờ", description)
    console.print(table)
    console.print("Luật data/clean-rules.json chỉ được tắt nhóm, tăng tuổi, hoặc thêm loại trừ.")
    console.print('Ví dụ: {"disable": ["thumbnails"], "min_age_hours": {"temp": 48}, "exclude": ["old.tmp"]}')


def _print_restore(restored: int, size: int, errors: list[str], *, json_out: bool) -> None:
    if json_out:
        console.print(json.dumps({"restored": restored, "bytes": size, "errors": errors}, ensure_ascii=False))
        return
    console.print(f"Đã trả {restored} file ({format_bytes(size)}).")
    for err in errors[:10]:
        console.print(f"[yellow]{err}[/yellow]")


def _print_purge(removed: int, freed: int, *, json_out: bool) -> None:
    if json_out:
        console.print(json.dumps({"purged": removed, "bytes": freed}, ensure_ascii=False))
        return
    console.print(f"Đã xoá {removed} bản cách ly quá hạn, giải phóng {format_bytes(freed)}.")


def _print_clean(
    report: CleanReport,
    *,
    requested_apply: bool,
    startup_rows: list[StartupEntry],
    show_startup: bool,
    vacuum_rows: list[VacuumResult] | None,
    system_report: SystemReport | None,
    quarantine: bool,
    retention_days: int,
) -> None:
    rows = summarize_categories(report.plan)
    if rows:
        table = Table(title="Rác có thể dọn")
        table.add_column("Nhóm")
        table.add_column("File", justify="right")
        table.add_column("Dung lượng", justify="right")
        table.add_column("Mô tả")
        for row in rows:
            table.add_row(row.category, str(row.files), format_bytes(row.bytes), row.description)
        console.print(table)
        console.print(
            f"Tổng: {len(report.plan.items)} file, khoảng {format_bytes(report.plan.reclaimable_bytes())}"
        )
    else:
        console.print("[green]Không thấy rác đủ cũ để dọn.[/green]")
    if report.largest:
        largest = Table(title="File lớn nhất trong vùng được quét")
        largest.add_column("Dung lượng", justify="right")
        largest.add_column("Việc")
        largest.add_column("Đường dẫn")
        for item in report.largest:
            largest.add_row(format_bytes(item.size), item.disposition, str(item.path))
        console.print(largest)
    disk = report.disk
    if disk is not None:
        console.print(f"Ổ đĩa trống: {format_bytes(disk.free)} ({disk.free_ratio * 100:.0f}%) — mức {disk.level}")
    console.print(report.advice)
    if report.skipped_reason:
        console.print(f"[yellow]{report.skipped_reason}[/yellow]")
    _print_startup(startup_rows, show_all=show_startup)
    if vacuum_rows is not None:
        _print_vacuum(vacuum_rows)
    if system_report is not None:
        _print_system(system_report)
    for note in report.plan.warnings[:8]:
        console.print(f"[yellow]{note}[/yellow]")
    if len(report.plan.warnings) > 8:
        console.print(f"[yellow]... và {len(report.plan.warnings) - 8} cảnh báo khác[/yellow]")
    console.print("Giữ nguyên: cookie, mật khẩu, database, .env, URL/proxy, mã nguồn, bộ cài Playwright.")
    if quarantine:
        console.print(f"Kho hoàn tác: data/clean-quarantine, giữ {retention_days} ngày. Trả lại: fb-poller clean --restore")
    applied = report.applied
    if applied is None:
        if report.plan.items and not requested_apply and report.skipped_reason is None:
            console.print("Chưa xoá gì. Dọn khi ổ đầy: [bold]fb-poller clean --when-low --apply --yes[/bold]")
        return
    console.print(
        f"[green]Xoá hẳn {applied.deleted_files} file, cách ly {applied.quarantined_files}, "
        f"cắt {applied.trimmed_files} log, gỡ {applied.removed_dirs} thư mục rỗng, "
        f"xoá {applied.purged_files} bản cách ly quá hạn, giải phóng {format_bytes(applied.bytes_freed)}.[/green]"
    )
    if applied.bytes_quarantined:
        console.print(
            f"Cách ly {format_bytes(applied.bytes_quarantined)}. Chỗ này trả lại sau {retention_days} ngày "
            "hoặc khi chạy --purge-quarantine."
        )
    for line in (applied.skipped_locked + applied.skipped_space)[:8]:
        console.print(f"[yellow]{line}[/yellow]")
    for err in applied.errors[:8]:
        console.print(f"[yellow]{err}[/yellow]")


def _print_startup(rows: list[StartupEntry], *, show_all: bool) -> None:
    poller = [row for row in rows if row.keeps_poller]
    if poller:
        console.print("Mục tự chạy đang giữ poller — lệnh này không tắt:")
        for row in poller:
            console.print(f"  {row.source}: {row.name} — {row.command}")
    elif show_all:
        console.print("Không thấy mục tự chạy nào gắn với fb-poller.")
    if not show_all:
        if rows and not poller:
            console.print(f"Có {len(rows)} mục tự chạy. Xem hết: fb-poller clean --startup. Không tắt mục nào.")
        return
    if not rows:
        console.print("Không thấy mục tự chạy trong hồ sơ user.")
        return
    table = Table(title="Mục tự chạy (chỉ đọc)")
    table.add_column("Nguồn")
    table.add_column("Bật")
    table.add_column("Tên")
    table.add_column("Lệnh")
    for row in rows:
        table.add_row(row.source, "có" if row.enabled else "không", row.name, row.command)
    console.print(table)


def _print_vacuum(rows: list[VacuumResult]) -> None:
    if not rows:
        console.print("Không có SQLite trong data/ hoặc control_data/.")
        return
    table = Table(title="SQLite")
    table.add_column("Trạng thái")
    table.add_column("Trống", justify="right")
    table.add_column("File")
    for row in rows:
        table.add_row(row.status, format_bytes(row.bytes_reclaimable), f"{row.path.name}: {row.detail}")
    console.print(table)


def _print_system(report: SystemReport) -> None:
    deb_bytes = sum(item.size for item in report.debs)
    console.print(
        f"Apt: {len(report.debs)} gói đã tải ({format_bytes(deb_bytes)}), "
        f"đã xoá {report.deleted_debs} ({format_bytes(report.bytes_freed)})."
    )
    console.print(f"Journal: {format_bytes(report.journal_bytes)} — {report.journal_status}. {report.journal_detail}")
    for name, size in report.other:
        console.print(f"{name}: {format_bytes(size)} (chỉ báo)")
    for note in report.notes:
        console.print(f"[yellow]{note}[/yellow]")


if __name__ == "__main__":
    app()
