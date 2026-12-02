"""Giữ tốc độ PC ổn định khi poller đang chạy.

Không xả RAM, không dọn registry, không tắt dịch vụ, không đặt ưu tiên âm.
Khi máy nặng, chỉ hạ ưu tiên process fb-poller và trình duyệt con của nó,
và ghi trần worker cho lần chạy sau. Khi máy rảnh, trả lại ưu tiên bình thường.
"""

from __future__ import annotations

import ctypes
import json
import os
import signal
import subprocess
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
    paused: int = 0
    resumed: int = 0
    autostart_held: int = 0
    efficiency: bool = False
    governor_changed: bool = False
    other_power_tool: str | None = None
    temp_c: float | None = None
    load_1: float | None = None
    ram_ratio: float | None = None
    claim_percent: int | None = None


def pressure_of(
    *,
    cores: int,
    load_1: float | None,
    ram_ratio: float | None,
    disk_level: str | None,
    temp_c: float | None = None,
) -> Pressure:
    """calm: máy rảnh. busy: nên nhường. strained: máy sắp nghẽn."""
    cores = max(1, cores)
    if temp_c is not None and temp_c >= 85:
        return "strained"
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
    temp_c: float | None = None,
    processes: list[tuple[int, int, str]] | None = None,
    set_priority: Callable[[int, int], bool] | None = None,
    signal_process: Callable[[int, int], bool] | None = None,
    set_io: Callable[[int, bool], bool] | None = None,
    home: Path | None = None,
    other_power_tool: str | None = None,
    detect_power: bool | None = None,
    efficiency: bool = False,
) -> SpeedResult:
    """Đo máy rồi nhường CPU, hoặc thả ưu tiên khi công tắc tắt.

    efficiency mặc định tắt. Không đổi governor CPU của cả máy.
    """
    live = processes is None
    if cores is None or load_1 is None or ram_ratio is None or disk_level is None:
        measured = _measure(project)
        cores = measured[0] if cores is None else cores
        load_1 = measured[1] if load_1 is None else load_1
        ram_ratio = measured[2] if ram_ratio is None else ram_ratio
        disk_level = measured[3] if disk_level is None else disk_level
    if temp_c is None and live:
        temp_c = _temp_c()
    pressure = "calm" if release else pressure_of(
        cores=cores,
        load_1=load_1,
        ram_ratio=ram_ratio,
        disk_level=disk_level,
        temp_c=temp_c,
    )
    cap = None if release else worker_cap_for(cores=cores, pressure=pressure, ram_ratio=ram_ratio)
    data = project / "data"
    _write_cap(data, cap, pressure)
    procs = processes if processes is not None else _processes()
    excludes = _excludes(data)
    priority = set_priority or (_set_priority if live else (lambda _pid, _nice: False))
    signaler = signal_process or (_signal if live else (lambda _pid, _sig: False))
    ionice = set_io or (_set_io if live else (lambda _pid, _idle: False))
    if detect_power is None:
        detect_power = live
    other = other_power_tool if other_power_tool is not None else (_detect_power_tool() if detect_power else None)
    reniced, paused, resumed = _balance(
        data,
        procs,
        excludes,
        pressure=pressure,
        cap=cap,
        set_priority=priority,
        signal_process=signaler,
        set_io=ionice,
    )
    held = 0
    if home is not None:
        held = _hold_autostart(home, hold=pressure == "strained" and not release)
    if efficiency:
        efficiency = False
    note = _note(pressure, release, paused, other)
    _log_event(
        data,
        {
            "pressure": pressure,
            "reniced": reniced,
            "paused": paused,
            "resumed": resumed,
            "worker_cap": cap,
            "autostart_held": held,
            "other_power_tool": other,
            "governor_changed": False,
            "efficiency": False,
            "claim_percent": None,
            "temp_c": temp_c,
            "load_1": load_1,
            "ram_ratio": ram_ratio,
        },
    )
    return SpeedResult(
        pressure,
        reniced,
        cap,
        note,
        paused=paused,
        resumed=resumed,
        autostart_held=held,
        efficiency=False,
        governor_changed=False,
        other_power_tool=other,
        temp_c=temp_c,
        load_1=load_1,
        ram_ratio=ram_ratio,
        claim_percent=None,
    )


def _note(pressure: Pressure, release: bool, paused: int, other: str | None) -> str:
    if release:
        text = "Đã trả poller về tốc độ bình thường."
    elif pressure == "calm":
        text = "Máy đang rảnh. Poller chạy đủ tốc độ."
    elif pressure == "busy":
        text = "Máy đang bận. Poller nhường CPU để PC không giật."
    else:
        text = "Máy đang nghẽn. Poller hạ ưu tiên và lần chạy sau dùng ít worker hơn."
    if paused:
        text += f" Đã tạm dừng {paused} trình duyệt dư của poller."
    if other:
        text += f" Đang có {other}, không đụng tần số CPU."
    return text


_BUILTIN_EXCLUDE = ("audiodg", "msmpeng", "avp.exe", "clamd", "sshd", "nginx", "thaotac", "systemd")


def _excludes(data_dir: Path) -> set[str]:
    found = {item.casefold() for item in _BUILTIN_EXCLUDE}
    path = data_dir / "speed-exclude.txt"
    if path.is_symlink() or not path.is_file():
        return found
    try:
        if path.stat().st_size > 64 * 1024:
            return found
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return found
    for raw in lines[:100]:
        line = raw.strip().casefold()
        if not line or line.startswith("#") or "/" in line or "\\" in line or len(line) > 64:
            continue
        found.add(line)
    return found


def _excluded(cmdline: str, excludes: set[str]) -> bool:
    folded = cmdline.casefold()
    return any(name in folded for name in excludes if name)


def _balance(
    data: Path,
    processes: list[tuple[int, int, str]],
    excludes: set[str],
    *,
    pressure: Pressure,
    cap: int | None,
    set_priority: Callable[[int, int], bool],
    signal_process: Callable[[int, int], bool],
    set_io: Callable[[int, bool], bool],
) -> tuple[int, int, int]:
    resumed = _resume(data, processes, signal_process)
    if pressure == "calm":
        pollers, browsers = _split(processes, excludes)
        reniced = 0
        for pid in pollers + browsers:
            if set_priority(pid, 0):
                reniced += 1
            set_io(pid, False)
        return reniced, 0, resumed
    pollers, browsers = _split(processes, excludes)
    keep_n = max(1, cap or 1)
    keep = browsers[:keep_n]
    excess = browsers[keep_n:]
    base = _NICE[pressure]
    harder = min(19, base + 5)
    reniced = 0
    for pid in pollers + keep:
        if set_priority(pid, base):
            reniced += 1
        set_io(pid, True)
    paused = 0
    stopped: list[int] = []
    for pid in excess:
        if set_priority(pid, harder):
            reniced += 1
        set_io(pid, True)
        if pressure == "strained" and signal_process(pid, signal.SIGSTOP):
            paused += 1
            stopped.append(pid)
    if stopped:
        _write_paused(data, stopped)
    return reniced, paused, resumed


def _split(processes: list[tuple[int, int, str]], excludes: set[str]) -> tuple[list[int], list[int]]:
    me = os.getpid()
    pollers = [
        pid
        for pid, _ppid, cmd in processes
        if pid != me and pid > 1 and _is_poller_text(cmd) and not _excluded(cmd, excludes)
    ]
    poller_set = set(pollers)
    browsers: list[int] = []
    parents = set(poller_set)
    seen: set[int] = set()
    for _hop in range(2):
        found: list[int] = []
        for pid, ppid, cmd in processes:
            if pid == me or pid <= 1 or pid in poller_set or pid in seen:
                continue
            if ppid in parents and _is_browser(cmd) and not _excluded(cmd, excludes):
                found.append(pid)
        if not found:
            break
        found.sort()
        browsers.extend(found)
        seen.update(found)
        parents = set(found)
    return pollers, browsers


def _resume(data: Path, processes: list[tuple[int, int, str]], signal_process: Callable[[int, int], bool]) -> int:
    path = data / "speed-paused.json"
    if path.is_symlink() or not path.is_file():
        return 0
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return 0
    if not isinstance(payload, list):
        return 0
    by_pid = {pid: cmd for pid, _ppid, cmd in processes}
    resumed = 0
    for item in payload:
        if isinstance(item, bool) or not isinstance(item, int):
            continue
        cmd = by_pid.get(item, "")
        if cmd and _is_browser(cmd) and signal_process(item, signal.SIGCONT):
            resumed += 1
    path.unlink(missing_ok=True)
    return resumed


def _write_paused(data: Path, pids: list[int]) -> None:
    path = data / "speed-paused.json"
    if path.is_symlink():
        return
    data.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pids), encoding="utf-8")


def _hold_autostart(home: Path, *, hold: bool) -> int:
    folder = home / ".config" / "autostart"
    if folder.is_symlink() or not folder.is_dir():
        return 0
    changed = 0
    try:
        children = list(folder.iterdir())
    except OSError:
        return 0
    for child in children:
        if child.is_symlink() or child.parent != folder:
            continue
        if hold and child.suffix == ".desktop" and _desktop_is_ours(child):
            dest = child.with_name(child.name + ".held")
            if dest.exists() or dest.parent != folder:
                continue
            child.rename(dest)
            changed += 1
        if not hold and child.name.endswith(".desktop.held") and _desktop_is_ours(child):
            dest = child.with_name(child.name[: -len(".held")])
            if dest.exists() or dest.parent != folder:
                continue
            child.rename(dest)
            changed += 1
    return changed


def _desktop_is_ours(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    folded = text.casefold()
    if "exec=" not in folded:
        return False
    return "fb-poller" in folded or "fb_poller" in folded


def _log_event(data: Path, event: dict[str, object]) -> None:
    path = data / "speed-log.jsonl"
    if path.is_symlink():
        return
    data.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event, ensure_ascii=False)
    try:
        if path.is_file() and path.stat().st_size > 256 * 1024:
            tail = path.read_text(encoding="utf-8", errors="replace").splitlines()[-80:]
            path.write_text("\n".join(tail + [line]) + "\n", encoding="utf-8")
            return
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        return


def _temp_c() -> float | None:
    root = Path("/sys/class/thermal")
    if not root.is_dir():
        return None
    hottest: float | None = None
    try:
        zones = list(root.glob("thermal_zone*/temp"))
    except OSError:
        return None
    for zone in zones[:8]:
        if zone.is_symlink():
            continue
        try:
            milli = int(zone.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            continue
        reading = milli / 1000 if milli > 200 else float(milli)
        hottest = reading if hottest is None else max(hottest, reading)
    return hottest


def _detect_power_tool() -> str | None:
    tool = _trusted_binary(("systemctl",), ("/usr/bin/systemctl", "/bin/systemctl"))
    if tool is None:
        return None
    for name in ("tlp", "auto-cpufreq", "power-profiles-daemon"):
        try:
            completed = subprocess.run(
                [str(tool), "is-active", name],
                check=False,
                capture_output=True,
                text=True,
                timeout=3,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if (completed.stdout or "").strip() == "active":
            return name
    return None


def _signal(pid: int, sig: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, sig)
    except OSError:
        return False
    return True


def _set_io(pid: int, idle: bool) -> bool:
    tool = _trusted_binary(("ionice",), ("/usr/bin/ionice", "/bin/ionice"))
    if tool is None or pid <= 1:
        return False
    klass = "3" if idle else "2"
    try:
        completed = subprocess.run(
            [str(tool), "-c", klass, "-p", str(pid)],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def _trusted_binary(names: tuple[str, ...], candidates: tuple[str, ...]) -> Path | None:
    allowed = set(names)
    for raw in candidates:
        path = Path(raw)
        if not path.exists():
            continue
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved.name not in allowed:
            continue
        if resolved.parent.as_posix() not in {"/usr/bin", "/bin", "/usr/sbin"}:
            continue
        if os.access(resolved, os.X_OK):
            return path
    return None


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
