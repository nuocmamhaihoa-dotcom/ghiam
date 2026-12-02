"""Kiểm tra tài nguyên PC và cấu hình PA1 trước khi quét."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from rich.console import Console
from rich.table import Table

from fb_poller.cleaner import disk_status, format_bytes, stability_advice
from fb_poller.config import ROOT, get_settings
from fb_poller.speed import read_worker_cap
from fb_poller.stability import last_browser_sample, ram_bytes, workers_for_memory

console = Console()


def cpu_count() -> int:
    return os.cpu_count() or 1


def ram_gb() -> float:
    try:
        mem = Path("/proc/meminfo").read_text(encoding="utf-8")
        for line in mem.splitlines():
            if line.startswith("MemTotal:"):
                kb = int(line.split()[1])
                return round(kb / 1024 / 1024, 1)
    except Exception:
        pass
    return -1.0


def count_nonempty_lines(path: Path) -> int:
    if not path.exists():
        return 0
    n = 0
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            n += 1
    return n


def run_doctor() -> None:
    settings = get_settings()
    cores = cpu_count()
    ram = ram_gb()
    suggested = max(1, min(14, cores * 7 // 10))
    total_bytes, available_bytes = ram_bytes()
    ram_fit = workers_for_memory(
        requested=settings.workers,
        total_bytes=total_bytes,
        available_bytes=available_bytes,
    )

    table = Table(title="PC Doctor — fb-poller PA1")
    table.add_column("Hạng mục")
    table.add_column("Giá trị")
    table.add_column("Gợi ý")

    table.add_row("CPU cores", str(cores), f"WORKERS≈{suggested}")
    table.add_row("RAM GiB", str(ram), "≥32GB khuyến nghị cho 10+ workers")
    table.add_row("WORKERS (.env)", str(settings.workers), f"CPU ≈ {suggested}, RAM cho phép {ram_fit}")
    table.add_row("HOT_SIZE", str(settings.hot_size), "100")
    table.add_row("HOT_INTERVAL_SEC", str(settings.hot_interval_sec), "45 trước, 30 sau KPI")
    table.add_row("HEADLESS", str(settings.headless), "true trên server/PC headless")
    chromium_ok = (ROOT / ".venv" / "bin" / "playwright").exists() or shutil.which("playwright") is not None
    table.add_row("Playwright", "ok" if chromium_ok else "missing", "playwright install chromium")

    posts = count_nonempty_lines(ROOT / "data" / "posts.txt")
    static = count_nonempty_lines(Path(settings.proxies_static_file))
    g4 = count_nonempty_lines(Path(settings.proxies_4g_file))
    table.add_row("posts.txt", str(posts), "≥1 URL permalink")
    table.add_row("proxies_static", str(static), f"≥ WORKERS ({settings.workers})")
    table.add_row("proxies_4g", str(g4), "tuỳ chọn")
    table.add_row("DB", settings.database_url, "SQLite 1 máy / Postgres khi 2 PC")
    disk_warn: str | None = None
    try:
        disk = disk_status(ROOT)
        if disk.level == "ok":
            hint = "đủ chỗ cho poller và trình duyệt"
        elif disk.level == "low":
            hint = "fb-poller clean --when-low --apply --yes"
            disk_warn = stability_advice(disk, 0)
        elif disk.level == "critical":
            hint = "nguy kịch — fb-poller clean --when-low --apply --yes"
            disk_warn = stability_advice(disk, 0)
        else:
            hint = "xem fb-poller clean"
        table.add_row(
            "Ổ đĩa trống",
            f"{format_bytes(disk.free)} ({disk.free_ratio * 100:.0f}%)",
            hint,
        )
    except OSError:
        table.add_row("Ổ đĩa trống", "không đọc được", "kiểm tra quyền đọc ổ đĩa")
    sample = last_browser_sample(settings.data_dir)
    chrome_bytes = sample.get("chrome_bytes") if isinstance(sample, dict) else None
    if isinstance(chrome_bytes, int):
        processes = sample.get("chrome_processes") if isinstance(sample, dict) else 0
        table.add_row(
            "Chrome của poller",
            f"{processes} process, {format_bytes(chrome_bytes)}",
            "xem data/browser-log.jsonl",
        )
    console.print(table)

    warns: list[str] = []
    if disk_warn:
        warns.append(disk_warn)
    if isinstance(chrome_bytes, int) and chrome_bytes > 1024 * 1024 * 1024:
        warns.append("Chrome của poller đang hơn 1 GB. Lần quét sau sẽ tái tạo trình duyệt.")
    cap = read_worker_cap(settings.data_dir)
    if cap is not None and cap < settings.workers:
        warns.append(f"Máy đang nặng: lần chạy sau dùng tối đa {cap} worker để PC không giật.")
    if settings.workers > ram_fit:
        warns.append(f"WORKERS={settings.workers} cao hơn mức RAM cho phép {ram_fit}. Lần chạy sẽ tự hạ.")
    if settings.workers > suggested + 2:
        warns.append(f"WORKERS={settings.workers} cao hơn gợi ý {suggested} — dễ timeout/CPU full.")
    if posts == 0:
        warns.append("Chưa có URL trong data/posts.txt")
    if static < settings.workers:
        warns.append(
            f"Proxy tĩnh ({static}) < WORKERS ({settings.workers}). "
            "Nên gắn 1 sticky proxy / browser, hoặc chấp nhận chạy direct (dễ bị chặn)."
        )
    if settings.workers >= 10 and ram > 0 and ram < 24:
        warns.append("RAM thấp so với số worker — giảm WORKERS.")

    if warns:
        console.print("\n[yellow]Cảnh báo:[/yellow]")
        for w in warns:
            console.print(f"  - {w}")
    else:
        console.print("\n[green]OK — có thể start:[/green] ./scripts/fb-poller-ctl.sh start")

    console.print("\nLệnh nhanh:")
    console.print("  ./scripts/fb-poller-ctl.sh import")
    console.print("  ./scripts/fb-poller-ctl.sh probe 10 2")
    console.print("  ./scripts/fb-poller-ctl.sh start")
    console.print("  ./scripts/fb-poller-ctl.sh status")
