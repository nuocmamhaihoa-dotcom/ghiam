"""Giữ tốc độ PC ổn định khi poller đang chạy.

Không xả RAM, không dọn registry, không tắt dịch vụ, không đặt ưu tiên âm.
Khi máy nặng, chỉ hạ ưu tiên process fb-poller và trình duyệt con của nó,
và ghi trần worker cho lần chạy sau. Khi máy rảnh, trả lại ưu tiên bình thường.
"""

from __future__ import annotations

import ctypes
import json
import os
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from fb_poller.cleaner import disk_status
from fb_poller.pc_maintenance import _is_poller_text

Pressure = str
_NICE = {"calm": 0, "busy": 5, "strained": 10}
_MAX_WORKERS = 14
_CAP_NAME = "speed-cap.json"


@dataclass(frozen=True)
class SpeedResult:
    pressure: Pressure
    reniced: int
    worker_cap: int | None
    note: str


def pressure_of(
    *,
    cores: int,
    load_1: float | None,
    ram_ratio: float | None,
    disk_level: str | None,
) -> Pressure:
    """calm: máy rảnh. busy: nên nhường. strained: máy sắp nghẽn."""
    cores = max(1, cores)
    strained = (
        disk_level == "critical"
        or (ram_ratio is not None and ram_ratio < 0.15)
        or (load_1 is not None and load_1 > cores * 1.5)
    )
    busy = (
        disk_level == "low"
        or (ram_ratio is not None and ram_ratio < 0.30)
        or (load_1 is not None and load_1 > cores * 0.9)
    )
    if strained:
        return "strained"
    if busy:
        return "busy"
    return "calm"


def worker_cap_for(*, cores: int, pressure: Pressure, ram_ratio: float | None) -> int | None:
    if pressure == "calm":
        return None
    cores = max(1, cores)
    base = max(1, cores // 2) if pressure == "strained" else max(1, cores * 7 // 10)
    if ram_ratio is not None and ram_ratio < 0.20:
        base = 1
    elif ram_ratio is not None and ram_ratio < 0.35:
        base = min(base, 2)
    return min(_MAX_WORKERS, base)


def read_worker_cap(data_dir: Path) -> int | None:
    """Trần worker do lần giữ tốc độ ghi. File lạ hoặc symlink thì bỏ."""
    path = data_dir / _CAP_NAME
    if path.is_symlink() or not path.is_file():
        return None
    try:
        if path.stat().st_size > 4096:
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get("max_workers")
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 1 or value > _MAX_WORKERS:
        return None
    return value


def apply_speed(
    project: Path,
    *,
    release: bool = False,
    cores: int | None = None,
    load_1: float | None = None,
    ram_ratio: float | None = None,
    disk_level: str | None = None,
    processes: list[tuple[int, int, str]] | None = None,
    set_priority: Callable[[int, int], bool] | None = None,
) -> SpeedResult:
    """Đo máy rồi nhường CPU, hoặc thả ưu tiên khi công tắc tắt."""
    if cores is None or load_1 is None or ram_ratio is None or disk_level is None:
        measured = _measure(project)
        cores = measured[0] if cores is None else cores
        load_1 = measured[1] if load_1 is None else load_1
        ram_ratio = measured[2] if ram_ratio is None else ram_ratio
        disk_level = measured[3] if disk_level is None else disk_level
    pressure = "calm" if release else pressure_of(
        cores=cores,
        load_1=load_1,
        ram_ratio=ram_ratio,
        disk_level=disk_level,
    )
    cap = None if release else worker_cap_for(cores=cores, pressure=pressure, ram_ratio=ram_ratio)
    _write_cap(project / "data", cap, pressure)
    nice = _NICE[pressure]
    reniced = _renice(
        processes if processes is not None else _processes(),
        nice,
        set_priority or _set_priority,
    )
    if release:
        note = "Đã trả poller về tốc độ bình thường."
    elif pressure == "calm":
        note = "Máy đang rảnh. Poller chạy đủ tốc độ."
    elif pressure == "busy":
        note = "Máy đang bận. Poller nhường CPU để PC không giật."
    else:
        note = "Máy đang nghẽn. Poller hạ ưu tiên và lần chạy sau dùng ít worker hơn."
    return SpeedResult(pressure, reniced, cap, note)


def _measure(project: Path) -> tuple[int, float | None, float | None, str | None]:
    cores = os.cpu_count() or 1
    level = None
    try:
        level = disk_status(project).level
    except OSError:
        level = None
    return cores, _load(), _ram_ratio(), level


def _load() -> float | None:
    try:
        text = Path("/proc/loadavg").read_text(encoding="utf-8")
        return float(text.split()[0])
    except (OSError, ValueError, IndexError):
        return None


def _ram_ratio() -> float | None:
    if os.name == "nt":
        return _windows_ram_ratio()
    try:
        text = Path("/proc/meminfo").read_text(encoding="utf-8")
    except OSError:
        return None
    total = available = None
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        if parts[0] == "MemTotal:":
            total = int(parts[1])
        elif parts[0] == "MemAvailable:":
            available = int(parts[1])
    if not total or available is None:
        return None
    return available / total


def _processes() -> list[tuple[int, int, str]]:
    if os.name == "nt":
        return _windows_processes()
    return _linux_processes()


def _linux_processes() -> list[tuple[int, int, str]]:
    root = Path("/proc")
    if not root.is_dir():
        return []
    rows: list[tuple[int, int, str]] = []
    seen = 0
    try:
        entries = list(root.iterdir())
    except OSError:
        return []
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
        ppid = _ppid(stat)
        text = raw.replace(b"\x00", b" ").decode("utf-8", errors="replace")
        rows.append((int(entry.name), ppid, text))
    return rows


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


def _exe_name(cmdline: str) -> str:
    text = cmdline.strip()
    if not text:
        return ""
    token = text.split()[0]
    return token.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].casefold()


def _is_browser(cmdline: str) -> bool:
    name = _exe_name(cmdline)
    return name.startswith(("chrome", "chromium")) or name == "headless_shell"


def _targets(processes: list[tuple[int, int, str]]) -> set[int]:
    me = os.getpid()
    pollers = {pid for pid, _ppid, cmd in processes if pid != me and _is_poller_text(cmd)}
    browsers: set[int] = set()
    parents = set(pollers)
    for _hop in range(2):
        found: set[int] = set()
        for pid, ppid, cmd in processes:
            if pid == me or pid in pollers or pid in browsers or pid in found:
                continue
            if ppid in parents and _is_browser(cmd):
                found.add(pid)
        if not found:
            break
        browsers |= found
        parents = found
    return pollers | browsers


def _renice(
    processes: list[tuple[int, int, str]],
    nice: int,
    set_priority: Callable[[int, int], bool],
) -> int:
    level = min(19, max(0, nice))
    changed = 0
    for pid in _targets(processes):
        if pid <= 1:
            continue
        if set_priority(pid, level):
            changed += 1
    return changed


def _set_priority(pid: int, nice: int) -> bool:
    if nice < 0:
        return False
    if os.name == "nt":
        return _windows_priority(pid, nice)
    setter = getattr(os, "setpriority", None)
    if setter is None:
        return False
    try:
        setter(os.PRIO_PROCESS, pid, nice)
    except (OSError, PermissionError, AttributeError):
        return False
    return True


def _write_cap(data_dir: Path, cap: int | None, pressure: Pressure) -> None:
    path = data_dir / _CAP_NAME
    if path.is_symlink():
        return
    if cap is None:
        if path.is_file():
            path.unlink(missing_ok=True)
        return
    data_dir.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps({"max_workers": cap, "pressure": pressure}, ensure_ascii=False),
        encoding="utf-8",
    )
    temporary.replace(path)


def _windows_ram_ratio() -> float | None:
    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    if not status.ullTotalPhys:
        return None
    return status.ullAvailPhys / status.ullTotalPhys


def _windows_processes() -> list[tuple[int, int, str]]:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    snapshot = kernel.CreateToolhelp32Snapshot(0x00000002, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        return []

    class Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    entry = Entry()
    entry.dwSize = ctypes.sizeof(entry)
    rows: list[tuple[int, int, str]] = []
    try:
        if not kernel.Process32FirstW(snapshot, ctypes.byref(entry)):
            return []
        while True:
            rows.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID), entry.szExeFile))
            if not kernel.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel.CloseHandle(snapshot)
    return rows


def _windows_priority(pid: int, nice: int) -> bool:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel.OpenProcess(0x0200, False, pid)
    if not handle:
        return False
    try:
        level = 0x00000020 if nice == 0 else 0x00004000
        return bool(kernel.SetPriorityClass(handle, level))
    finally:
        kernel.CloseHandle(handle)
