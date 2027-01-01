"""Giữ poller trong phần RAM và số process mà PC chịu được.

Không đếm Chrome của người dùng. Chỉ đếm trình duyệt do poller mở.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from fb_poller.pc_maintenance import _is_poller_text

_BROWSER_PREFIXES = ("chrome", "chromium", "headless_shell")
_CLOSED_MARKERS = (
    "target closed",
    "browser closed",
    "browser has been closed",
    "connection closed",
    "target page, context or browser has been closed",
)
_PER_WORKER = 160 * 1024 * 1024
_BROWSER_BASE = 200 * 1024 * 1024
_MIN_BROWSER_LIMIT = 384 * 1024 * 1024
_MAX_BROWSER_LIMIT = 2 * 1024 * 1024 * 1024


def browser_closed(detail: str | None) -> bool:
    text = (detail or "").casefold()
    return any(marker in text for marker in _CLOSED_MARKERS)


def should_recycle_context(*, jobs_done: int, age_sec: float, every_jobs: int, max_age_sec: int) -> bool:
    if every_jobs > 0 and jobs_done >= every_jobs:
        return True
    return max_age_sec > 0 and age_sec >= max_age_sec


def should_recycle_browser(
    *,
    tree_bytes: int,
    process_count: int,
    age_sec: float,
    limit_bytes: int,
    max_age_sec: int,
) -> bool:
    if max_age_sec > 0 and age_sec >= max_age_sec:
        return True
    return limit_bytes > 0 and process_count > 0 and tree_bytes >= limit_bytes


def workers_for_memory(
    *,
    requested: int,
    total_bytes: int | None,
    available_bytes: int | None,
    per_worker_bytes: int = _PER_WORKER,
    browser_base_bytes: int = _BROWSER_BASE,
) -> int:
    """Số worker vừa với RAM còn trống. Giữ 40% RAM ngoài poller."""
    requested = max(1, min(14, requested))
    del total_bytes
    if available_bytes is None or available_bytes <= 0:
        return requested
    budget = int(available_bytes * 0.60)
    room = budget - browser_base_bytes
    if room < per_worker_bytes:
        return 1
    return max(1, min(requested, room // per_worker_bytes))


def browser_limit_bytes(total_bytes: int | None, configured_mb: int) -> int:
    if configured_mb > 0:
        return configured_mb * 1024 * 1024
    if total_bytes is None or total_bytes <= 0:
        return 512 * 1024 * 1024
    scaled = int(total_bytes * 0.35)
    return max(_MIN_BROWSER_LIMIT, min(_MAX_BROWSER_LIMIT, scaled))


def ram_bytes() -> tuple[int | None, int | None]:
    """(tổng, còn trống) theo byte. Thiếu số liệu thì None."""
    try:
        text = Path("/proc/meminfo").read_text(encoding="utf-8")
    except OSError:
        return None, None
    total = available = None
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        try:
            value = int(parts[1]) * 1024
        except ValueError:
            continue
        if parts[0] == "MemTotal:":
            total = value
        elif parts[0] == "MemAvailable:":
            available = value
    return total, available


def chrome_under(root_pid: int, *, proc: Path = Path("/proc")) -> tuple[int, int]:
    """(byte, số process) của Chrome nằm dưới root_pid."""
    rows = _proc_rows(proc)
    return _sum_chrome(root_pid, rows, proc)


def poller_chrome_stats(*, proc: Path = Path("/proc")) -> tuple[int, int]:
    rows = _proc_rows(proc)
    roots = [pid for pid, _ppid, cmd in rows if _is_poller_text(cmd)]
    seen: set[int] = set()
    total = count = 0
    for root in roots:
        part, part_count, seen = _sum_chrome(root, rows, proc, seen)
        total += part
        count += part_count
    return total, count


def record_browser_sample(data_dir: Path, *, proc: Path = Path("/proc")) -> dict[str, int | None]:
    chrome_bytes, chrome_processes = poller_chrome_stats(proc=proc)
    total, available = ram_bytes()
    row: dict[str, int | None] = {
        "chrome_processes": chrome_processes,
        "chrome_bytes": chrome_bytes,
        "ram_total": total,
        "ram_available": available,
    }
    _append_jsonl(data_dir / "browser-log.jsonl", row)
    return row


def last_browser_sample(data_dir: Path) -> dict[str, object] | None:
    path = data_dir / "browser-log.jsonl"
    if path.is_symlink() or not path.is_file():
        return None
    try:
        if path.stat().st_size > 2 * 1024 * 1024:
            return None
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    return None


def _append_jsonl(path: Path, row: dict[str, int | None]) -> None:
    if path.is_symlink():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, ensure_ascii=False)
    try:
        if path.is_file() and path.stat().st_size > 256 * 1024:
            tail = path.read_text(encoding="utf-8", errors="replace").splitlines()[-80:]
            path.write_text("\n".join(tail + [line]) + "\n", encoding="utf-8")
        else:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        # Poller và giao diện dọn chạy bằng hai user. File chỉ có số đếm.
        path.chmod(0o666)
    except OSError:
        return


def _proc_rows(proc: Path) -> list[tuple[int, int, str]]:
    if not proc.is_dir():
        return []
    rows: list[tuple[int, int, str]] = []
    try:
        entries = list(proc.iterdir())
    except OSError:
        return []
    seen = 0
    for entry in entries:
        if not entry.name.isdigit():
            continue
        seen += 1
        if seen > 5000:
            break
        try:
            raw = (entry / "cmdline").read_bytes()
            stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = raw.replace(b"\x00", b" ").decode("utf-8", errors="replace")
        rows.append((int(entry.name), _ppid(stat), text))
    return rows


def _sum_chrome(
    root_pid: int,
    rows: list[tuple[int, int, str]],
    proc: Path,
    seen: set[int] | None = None,
) -> tuple[int, int] | tuple[int, int, set[int]]:
    own_seen = seen is None
    found = set() if seen is None else seen
    by_parent: dict[int, list[tuple[int, str]]] = {}
    for pid, ppid, cmd in rows:
        by_parent.setdefault(ppid, []).append((pid, cmd))
    total = count = 0
    stack = [root_pid]
    while stack:
        parent = stack.pop()
        for pid, cmd in by_parent.get(parent, []):
            if pid in found or pid == root_pid:
                continue
            found.add(pid)
            stack.append(pid)
            if _is_chrome(cmd):
                total += _rss_bytes(proc / str(pid))
                count += 1
    if own_seen:
        return total, count
    return total, count, found


def _is_chrome(cmdline: str) -> bool:
    token = cmdline.strip().split()
    if not token:
        return False
    name = token[0].rsplit("/", 1)[-1].rsplit("\\", 1)[-1].casefold()
    return name.startswith(_BROWSER_PREFIXES) or name == "headless_shell"


def _rss_bytes(pid_dir: Path) -> int:
    rollup = pid_dir / "smaps_rollup"
    if rollup.is_file() and not rollup.is_symlink():
        try:
            for line in rollup.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("Pss:"):
                    return int(line.split()[1]) * 1024
        except (OSError, ValueError, IndexError):
            pass
    status = pid_dir / "status"
    if status.is_file() and not status.is_symlink():
        try:
            for line in status.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
        except (OSError, ValueError, IndexError):
            pass
    return 0


def _ppid(stat: str) -> int:
    end = stat.rfind(")")
    if end < 0:
        return 0
    fields = stat[end + 2 :].split()
    if len(fields) < 2:
        return 0
    try:
        return int(fields[1])
    except ValueError:
        return 0


def running_as_root() -> bool:
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None:
        return False
    return geteuid() == 0
