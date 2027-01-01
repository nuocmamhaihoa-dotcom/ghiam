from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx
import typer
from rich.console import Console
from rich.table import Table
from sqlalchemy import func, select

from fb_poller.cleaner import (
    ApplyResult,
    CleanReport,
    _apply_by_volume,
    apply_plan,
    bound_retention_days,
    category_catalog,
    disk_status,
    format_bytes,
    list_quarantine,
    purge_quarantine,
    quarantine_dir_for,
    report_dict,
    restore_quarantine,
    run_clean,
)
from fb_poller.pc_maintenance import (
    RuleOverrides,
    StartupEntry,
    SystemReport,
    VacuumResult,
    apply_system,
    inspect_system,
    list_startup,
    load_rule_file,
    parse_crontab,
    read_user_crontab,
    redact_command,
    startup_payload,
    system_payload,
    vacuum_databases,
    vacuum_payload,
)
from fb_poller.config import ROOT, get_settings
from fb_poller.desk import apply_update_zip, comments_csv, list_comments_sync, newer_version, set_paused_sync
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
from meta_public.cli import app as meta_app

app = typer.Typer(add_completion=False, no_args_is_help=True)
app.add_typer(meta_app, name="meta")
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


@app.command("pause")
def pause_cmd(post_id: int) -> None:
    """Ngừng quét một bài. Comment đã lưu vẫn còn."""
    if not set_paused_sync(ROOT, post_id, True):
        raise typer.Exit(code=1)
    console.print(f"post {post_id} đã tạm dừng")


@app.command("resume")
def resume_cmd(post_id: int) -> None:
    """Cho một bài đã tạm dừng vào lại vòng quét."""
    if not set_paused_sync(ROOT, post_id, False):
        raise typer.Exit(code=1)
    console.print(f"post {post_id} quét lại")


@app.command("export")
def export_cmd(
    post_id: int,
    kind: str = typer.Option("json", "--format", help="json hoặc csv"),
) -> None:
    """In comment của một bài ra JSON hoặc CSV."""
    rows = list_comments_sync(ROOT, post_id)
    if kind == "csv":
        console.print(comments_csv(rows))
        return
    if kind != "json":
        raise typer.BadParameter("format là json hoặc csv")
    console.print(json.dumps(rows, ensure_ascii=False, indent=2))


@app.command("self-update")
def self_update_cmd(
    manifest_url: str = typer.Option("", "--manifest", envvar="UPDATE_MANIFEST_URL"),
    apply: bool = typer.Option(False, "--apply", help="Tải và giải nén mã mới"),
) -> None:
    """So phiên bản với manifest. --apply mới ghi đè mã, không đụng data hay .env."""
    current = (ROOT / "VERSION").read_text(encoding="utf-8").strip() if (ROOT / "VERSION").is_file() else "0"
    if not manifest_url:
        console.print(f"Phiên bản hiện tại {current}. Chưa có UPDATE_MANIFEST_URL.")
        return
    response = httpx.get(manifest_url, timeout=10.0)
    response.raise_for_status()
    payload = response.json()
    remote = str((payload.get("poller") or {}).get("version") or "")
    if not newer_version(remote, current):
        console.print(f"Đang ở {current}, manifest là {remote or 'trống'}. Không cập nhật.")
        return
    console.print(f"Có bản {remote}, máy đang {current}.")
    if not apply:
        return
    package = str((payload.get("agent") or {}).get("package_url") or "")
    if not package.startswith(("https://", "http://")):
        raise typer.BadParameter("manifest không có địa chỉ gói")
    blob = httpx.get(package, timeout=60.0)
    blob.raise_for_status()
    archive = ROOT / "data" / "update.zip"
    archive.write_bytes(blob.content)
    copied = apply_update_zip(archive, ROOT)
    archive.unlink(missing_ok=True)
    console.print(f"Đã giải nén {copied} file. Khởi động lại poller để dùng bản mới.")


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
                if worker.proxy is not None and proxy_manager.resting(worker.proxy.id):
                    console.print(f"proxy {worker.proxy.id} đang nghỉ, bỏ qua post {post.id}")
                    continue
                await pool.enter(worker.slot)
                dead = False
                try:
                    await pool.ensure_page(worker)
                    outcome = await poll_post(
                        settings=settings,
                        pool=pool,
                        worker=worker,
                        job=job,
                    )
                    dead = outcome.browser_dead or not pool.connected()
                    if outcome.ok and worker.proxy is not None:
                        proxy_manager.note_success(worker.proxy.id)
                    elif outcome.blocked and worker.proxy is not None:
                        proxy_manager.note_failure(worker.proxy.id)
                    console.print(outcome)
                finally:
                    await pool.finish_job(worker, dead=dead)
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
    min_temp_hours: int = typer.Option(24, min=24, help="Chỉ xoá file tạm cũ hơn số giờ này."),
    log_keep_days: int = typer.Option(7, min=7, help="Giữ log poller mới hơn số ngày này."),
    cache_min_hours: int = typer.Option(1, min=1, help="Chỉ xoá cache trình duyệt cũ hơn số giờ này."),
    top: int = typer.Option(8, min=0, max=100, help="Số file lớn nhất cần in."),
    quarantine: bool = typer.Option(True, "--quarantine/--no-quarantine", help="Chuyển vào kho cách ly thay vì xoá hẳn."),
    retention_days: int = typer.Option(3, min=3, max=3650, help="Giữ bản cách ly từng này ngày, rồi mới xoá hẳn."),
    journal_size_mb: int = typer.Option(200, min=50, max=10240, help="Giữ journal tối đa từng này MB khi có --system."),
    vacuum: bool = typer.Option(False, "--vacuum", help="Thu nhỏ SQLite trong data/ và control_data/ khi không bị khoá."),
    system: bool = typer.Option(False, "--system", help="Xoá gói apt đã tải và gọi journalctl --vacuum-size. Không dùng sudo."),
    startup: bool = typer.Option(False, "--startup", help="Liệt kê mọi mục tự chạy. Lệnh không tắt mục nào."),
    list_rules: bool = typer.Option(False, "--list-rules", help="In các nhóm, luật đang lưu, rồi thoát."),
    list_quarantine_flag: bool = typer.Option(False, "--list-quarantine", help="Liệt kê kho cách ly, không dọn."),
    restore: bool = typer.Option(False, "--restore", help="Trả file trong kho cách ly về chỗ cũ. Không dọn thêm."),
    restore_id: Optional[list[str]] = typer.Option(None, "--restore-id", help="Chỉ trả một bản. Có thể lặp."),
    purge: bool = typer.Option(False, "--purge-quarantine", help="Xoá bản cách ly đã quá hạn."),
    json_out: bool = typer.Option(False, "--json", help="In JSON để script đọc."),
) -> None:
    """Dọn file tạm, cache trình duyệt và log cũ để PC chạy ổn định."""
    rules = load_rule_file(ROOT / "data" / "clean-rules.json")
    effective_retention = bound_retention_days(retention_days)
    if rules.retention_days is not None:
        effective_retention = bound_retention_days(max(retention_days, rules.retention_days))
    if list_rules:
        _print_rules(rules, retention_days=effective_retention)
        return
    quarantine_dir = quarantine_dir_for(ROOT)
    if list_quarantine_flag:
        _print_quarantine_list(quarantine_dir, retention_days=effective_retention, json_out=json_out)
        return
    if (restore or restore_id) and (apply or purge):
        console.print("[yellow]Chọn một việc: --restore, --apply, hoặc --purge-quarantine.[/yellow]")
        raise typer.Exit(code=2)
    if restore or restore_id:
        if not yes and not _confirm_restore(bool(restore_id)):
            raise typer.Exit(code=2)
        restored = restore_quarantine(
            quarantine_dir,
            project_root=ROOT,
            ids=None if not restore_id else set(restore_id),
        )
        _print_restore(restored.restored, restored.bytes_restored, restored.errors, json_out=json_out)
        return
    if purge and not apply:
        removed, freed = purge_quarantine(
            quarantine_dir,
            project_root=ROOT,
            now=datetime.now(timezone.utc),
            retention_days=effective_retention,
        )
        _print_purge(removed, freed, json_out=json_out)
        return

    if not json_out:
        console.print("Đang quét rác an toàn (chưa xoá)...")
    try:
        report = run_clean(
            project_root=ROOT,
            min_temp_hours=min_temp_hours,
            log_keep_days=log_keep_days,
            cache_min_hours=cache_min_hours,
            when_low=when_low,
            only=_groups(only),
            skip=_groups(skip),
            extra_excludes=tuple(exclude or ()) + rules.excludes,
            disabled_categories=set(rules.disabled),
            min_age_hours=rules.ages(),
            top=top,
            quarantine=quarantine,
            retention_days=effective_retention,
        )
    except ValueError as exc:
        console.print(f"[yellow]{exc}[/yellow]")
        raise typer.Exit(code=2) from exc
    report.plan.warnings.extend(rules.warnings)
    startup_rows = list_startup(Path.home(), platform=os.name, include_system=True)
    if startup and os.name != "nt":
        startup_rows.extend(parse_crontab(read_user_crontab()))
    vacuum_rows: list[VacuumResult] | None = None
    system_report: SystemReport | None = None
    if vacuum:
        free = None if report.disk is None else report.disk.free
        vacuum_rows = vacuum_databases(ROOT, apply=False, free_bytes=free)
    if system:
        system_report = inspect_system()

    disk_ready = _volume_ready(ROOT, when_low=when_low)
    will_change = bool(report.plan.items) or ((vacuum or system) and disk_ready)
    file_change = apply and report.skipped_reason is None and will_change
    purge_only = apply and quarantine and not file_change and _quarantine_has_expired(
        quarantine_dir,
        retention_days=effective_retention,
    )
    if file_change or purge_only:
        if not yes and not _confirm_clean(
            report,
            quarantine=quarantine,
            retention_days=effective_retention,
            vacuum=vacuum and file_change,
            system=system and file_change,
            purge_only=purge_only,
        ):
            raise typer.Exit(code=2)
        if file_change:
            level = None if report.disk is None else report.disk.level
            if when_low:
                report.applied = _apply_by_volume(
                    report.plan,
                    quarantine_dir=quarantine_dir if quarantine else None,
                    project_root=ROOT,
                    retention_days=effective_retention,
                    now=None,
                )
            else:
                report.applied = apply_plan(
                    report.plan,
                    quarantine_dir=quarantine_dir if quarantine else None,
                    project_root=ROOT,
                    disk_level=level,
                    retention_days=effective_retention,
                )
        else:
            removed, freed = purge_quarantine(
                quarantine_dir,
                project_root=ROOT,
                now=datetime.now(timezone.utc),
                retention_days=effective_retention,
            )
            report.applied = ApplyResult(purged_files=removed, bytes_purged=freed, bytes_freed=freed)
        if file_change and vacuum and disk_ready:
            free_after = _fresh_free(ROOT)
            vacuum_rows = vacuum_databases(ROOT, apply=True, free_bytes=free_after)
        if file_change and system and system_report is not None and disk_ready:
            system_report = apply_system(
                system_report,
                apt_archives=Path("/var/cache/apt/archives"),
                journal_limit_bytes=journal_size_mb * 1024 * 1024,
            )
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
        retention_days=effective_retention,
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


def _confirm_restore(single: bool) -> bool:
    if not sys.stdin.isatty():
        console.print("[yellow]Chưa trả file.[/yellow] Thêm --yes khi chạy không có người trực.")
        return False
    scope = "một bản" if single else "mọi bản trong kho"
    return typer.confirm(f"Trả {scope} từ kho cách ly về chỗ cũ. Tiếp tục?")


def _quarantine_has_expired(quarantine_dir: Path, *, retention_days: int) -> bool:
    now = datetime.now(timezone.utc)
    for record in list_quarantine(quarantine_dir, project_root=ROOT):
        if (now - record.quarantined_at).days >= retention_days:
            return True
    return False


def _fresh_free(path: Path) -> int | None:
    try:
        probe = path if path.exists() else path.parent
        return disk_status(probe).free
    except OSError:
        return None


def _confirm_clean(
    report: CleanReport,
    *,
    quarantine: bool,
    retention_days: int,
    vacuum: bool,
    system: bool,
    purge_only: bool = False,
) -> bool:
    if not sys.stdin.isatty():
        console.print("[yellow]Chưa dọn.[/yellow] Thêm --yes khi chạy không có người trực.")
        return False
    if purge_only:
        return typer.confirm(f"Xoá bản cách ly đã quá {retention_days} ngày. Tiếp tục?")
    bits: list[str] = []
    if report.plan.items:
        bits.append(f"{len(report.plan.items)} file rác, khoảng {format_bytes(report.plan.reclaimable_bytes())}")
    if vacuum:
        bits.append("thu nhỏ SQLite nếu file không bị khoá")
    if system:
        bits.append("xoá gói đã tải và thu journal nếu có quyền")
    detail = "; ".join(bits)
    level = None if report.disk is None else report.disk.level
    if quarantine and level == "critical":
        where = f"Ổ đang nguy kịch: file tạo lại được bị xoá hẳn, log và thùng rác được cách ly {retention_days} ngày"
    elif quarantine:
        where = f"File xoá được chuyển vào data/clean-quarantine, giữ {retention_days} ngày"
    else:
        where = "Xoá hẳn, không giữ bản để hoàn tác"
    return typer.confirm(f"{where}. Tiếp tục ({detail})?")


def _volume_ready(path: Path, *, when_low: bool) -> bool:
    if not when_low:
        return True
    try:
        probe = path if path.exists() else path.parent
        level = disk_status(probe).level
    except OSError:
        return False
    return level == "low" or level == "critical"


def _print_rules(rules: RuleOverrides, *, retention_days: int) -> None:
    table = Table(title="Nhóm được dọn")
    table.add_column("Nhóm")
    table.add_column("Tối thiểu")
    table.add_column("Luật đang lưu")
    table.add_column("Việc nhóm này làm")
    ages = rules.ages()
    for key, description, floor in category_catalog():
        if key in rules.disabled:
            state = "tắt"
        elif key in ages:
            state = f"tối thiểu {ages[key]} giờ"
        else:
            state = "bật"
        table.add_row(key, f"{floor} giờ", state, description)
    console.print(table)
    console.print(f"Giữ kho cách ly {retention_days} ngày. Luật chỉ được tăng số này, không được rút ngắn dưới 3.")
    if rules.excludes:
        console.print("Loại trừ thêm: " + ", ".join(rules.excludes))
    for note in rules.warnings:
        console.print(f"[yellow]{note}[/yellow]")
    console.print("Luật data/clean-rules.json chỉ được tắt nhóm, tăng tuổi, thêm loại trừ, hoặc tăng số ngày giữ kho.")
    console.print(
        'Ví dụ: {"disable": ["thumbnails"], "min_age_hours": {"temp": 48}, "exclude": ["old.tmp"], "retention_days": 7}'
    )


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


def _print_quarantine_list(quarantine_dir: Path, *, retention_days: int, json_out: bool) -> None:
    records = list_quarantine(quarantine_dir, project_root=ROOT)
    now = datetime.now(timezone.utc)
    rows = []
    for record in records:
        age_days = (now - record.quarantined_at).days
        left = retention_days - age_days
        rows.append(
            {
                "id": record.id,
                "path": str(record.original),
                "bytes": record.size,
                "category": record.category,
                "days_left": left,
            }
        )
    if json_out:
        console.print(json.dumps({"quarantine": rows}, ensure_ascii=False, indent=2))
        return
    if not rows:
        console.print("Kho cách ly trống.")
        return
    table = Table(title="Kho cách ly")
    table.add_column("Còn")
    table.add_column("Dung lượng", justify="right")
    table.add_column("Nhóm")
    table.add_column("Mã")
    table.add_column("Chỗ cũ")
    for row in rows:
        left = int(row["days_left"])
        remain = "quá hạn" if left <= 0 else f"{left} ngày"
        table.add_row(remain, format_bytes(int(row["bytes"])), str(row["category"]), str(row["id"]), str(row["path"]))
    console.print(table)
    console.print("Trả một bản: fb-poller clean --restore-id <mã>")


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
    if report.categories:
        table = Table(title="Nhóm")
        table.add_column("Nhóm")
        table.add_column("Trạng thái")
        table.add_column("File", justify="right")
        table.add_column("Dung lượng", justify="right")
        for row in report.categories:
            state = row.reason if row.enabled else row.reason
            table.add_row(row.category, state, str(row.files), format_bytes(row.bytes))
        console.print(table)
    if report.plan.items:
        console.print(
            f"Sẽ dọn {len(report.plan.items)} file, khoảng {format_bytes(report.plan.reclaimable_bytes())}"
        )
    elif report.skipped_reason is None:
        console.print("[green]Không thấy rác đủ cũ để dọn.[/green]")
    if report.plan.excluded_files:
        console.print(f"Giữ {report.plan.excluded_files} file vì danh sách loại trừ.")
    if report.largest:
        largest = Table(title="File lớn nhất trong vùng được quét")
        largest.add_column("Dung lượng", justify="right")
        largest.add_column("Tuổi", justify="right")
        largest.add_column("Việc")
        largest.add_column("Đường dẫn")
        for item in report.largest:
            age = "" if item.age_days is None else f"{item.age_days} ngày"
            largest.add_row(format_bytes(item.size), age, item.disposition, str(item.path))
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
    for note in report.plan.warnings[:30]:
        console.print(f"[yellow]{note}[/yellow]")
    if len(report.plan.warnings) > 30:
        console.print(f"[yellow]... và {len(report.plan.warnings) - 30} cảnh báo khác[/yellow]")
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
    _print_skip_bucket("Bị khoá, không tính là đã giải phóng", applied.skipped_locked)
    _print_skip_bucket("Không đủ chỗ để cách ly", applied.skipped_space)
    _print_skip_bucket("Nằm trong danh sách loại trừ", applied.skipped_excluded)
    _print_skip_bucket("Được bảo vệ", applied.skipped_protected)
    for err in applied.errors[:8]:
        console.print(f"[yellow]{err}[/yellow]")


def _print_skip_bucket(title: str, lines: list[str]) -> None:
    if not lines:
        return
    console.print(f"[yellow]{title}: {len(lines)}[/yellow]")
    for line in lines[:8]:
        console.print(f"[yellow]{line}[/yellow]")


def _print_startup(rows: list[StartupEntry], *, show_all: bool) -> None:
    poller = [row for row in rows if row.keeps_poller]
    if poller:
        console.print("Mục tự chạy đang giữ poller — lệnh này không tắt:")
        for row in poller:
            console.print(f"  {row.source}: {row.name} — {redact_command(row.command)}")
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
        table.add_row(row.source, "có" if row.enabled else "không", row.name, redact_command(row.command))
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
        f"đã xoá {report.deleted_debs} deb, {report.deleted_rpms} rpm, "
        f"{report.deleted_pacman} pacman, {report.deleted_snaps} snap "
        f"({format_bytes(report.bytes_freed)} kể cả journal thu được)."
    )
    console.print(f"Journal user: {report.user_journal_status}. {report.user_journal_detail}")
    console.print(f"Journal hệ thống: {format_bytes(report.journal_bytes)} — {report.journal_status}. {report.journal_detail}")
    for name, size in report.other:
        console.print(f"{name}: {format_bytes(size)} (chỉ báo)")
    for note in report.notes:
        console.print(f"[yellow]{note}[/yellow]")


if __name__ == "__main__":
    app()
