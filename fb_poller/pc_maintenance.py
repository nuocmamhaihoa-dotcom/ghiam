"""Việc bảo trì ngoài việc xoá rác: vacuum SQLite, cache gói, journal, khởi động.

Không tắt chương trình khởi động. Không gọi sudo. Không nhận lệnh từ file luật.
Luật trong data/clean-rules.json chỉ được tắt nhóm, tăng tuổi file, hoặc thêm loại trừ.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Literal

from fb_poller.cleaner import (
    CATEGORIES,
    CATEGORY_FLOOR_HOURS,
    PROTECTED_FILE_NAMES,
    bound_retention_days,
    contained,
    owned_database_files,
)

VacuumStatus = Literal[
    "preview",
    "vacuumed",
    "skipped_locked",
    "skipped_protected",
    "skipped_invalid",
    "skipped_space",
    "skipped_small",
    "skipped_large",
    "error",
]

_SQLITE_HEADER = b"SQLite format 3\x00"
_MAX_VACUUM_BYTES = 4 * 1024**3
_VACUUM_MARGIN = 64 * 1024 * 1024
_SMALL_RECLAIM = 1024 * 1024
_JOURNAL_MIN = 50 * 1024 * 1024
_MAX_RETENTION_DAYS = 3650
_PROC_SCAN_CAP = 5000
_SECRET_VALUE = re.compile(
    r"(?i)(token|password|passwd|secret|api[_-]?key)(=|\s+)(\S+)"
)
_DEB_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+~_-]*\.deb$")
_ALLOWED_RULE_KEYS = frozenset({"disable", "min_age_hours", "exclude", "retention_days"})
_MIN_RETENTION_DAYS = 3
_REJECTED_RULE_KEYS = frozenset({"roots", "paths", "include", "delete", "commands", "root", "command"})
_JOURNAL_BINARIES = ("/usr/bin/journalctl", "/bin/journalctl")
_POLLER_MARKERS = ("fb-poller", "fb_poller", "fbpolleragent")
_REPORT_ONLY = (
    ("dnf", Path("/var/cache/dnf")),
    ("pacman", Path("/var/cache/pacman/pkg")),
    ("snap", Path("/var/lib/snapd/cache")),
)

try:
    import winreg
except ImportError:  # Linux và macOS không có registry Windows.
    winreg = None


@dataclass(frozen=True)
class RuleOverrides:
    disabled: frozenset[str] = frozenset()
    min_age_hours: dict[str, int] | None = None
    excludes: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    retention_days: int | None = None

    def ages(self) -> dict[str, int]:
        return {} if self.min_age_hours is None else dict(self.min_age_hours)


@dataclass(frozen=True)
class VacuumResult:
    path: Path
    status: VacuumStatus
    bytes_before: int
    bytes_reclaimable: int
    bytes_after: int
    detail: str


@dataclass(frozen=True)
class AptDeb:
    path: Path
    size: int


@dataclass(frozen=True)
class SystemReport:
    apt_archives: str
    debs: tuple[AptDeb, ...]
    journal_bytes: int
    journal_note: str
    other: tuple[tuple[str, int], ...]
    notes: tuple[str, ...]
    deleted_debs: int = 0
    bytes_freed: int = 0
    journal_status: str = "not-run"
    journal_detail: str = ""
    user_journal_status: str = "not-run"
    user_journal_detail: str = ""
    rpms: tuple[AptDeb, ...] = ()
    pacman_pkgs: tuple[AptDeb, ...] = ()
    snap_files: tuple[AptDeb, ...] = ()
    journal_dirs: tuple[str, ...] = ()
    dnf_root: str = ""
    pacman_root: str = ""
    snap_root: str = ""
    deleted_rpms: int = 0
    deleted_pacman: int = 0
    deleted_snaps: int = 0


@dataclass(frozen=True)
class StartupEntry:
    source: str
    name: str
    command: str
    enabled: bool
    keeps_poller: bool


def load_rule_file(path: Path) -> RuleOverrides:
    """Đọc luật người dùng. Khoá lạ bị bỏ. Khoá mở rộng chỗ xoá bị từ chối."""
    if path.is_symlink():
        return RuleOverrides(warnings=(f"Bỏ qua {path}: file luật là symlink",))
    if not path.is_file():
        return RuleOverrides()
    try:
        size = path.stat().st_size
    except OSError as exc:
        return RuleOverrides(warnings=(f"{path}: {exc.strerror or exc}",))
    if size > 64 * 1024:
        return RuleOverrides(warnings=(f"Bỏ qua {path}: lớn hơn 64 KB",))
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError) as exc:
        return RuleOverrides(warnings=(f"{path}: không đọc được JSON ({exc})",))
    if not isinstance(payload, dict):
        return RuleOverrides(warnings=(f"{path}: phải là object JSON",))

    warnings: list[str] = []
    for key in payload:
        if key in _REJECTED_RULE_KEYS:
            warnings.append(f"Từ chối khoá {key}: luật người dùng không được thêm chỗ xoá hoặc lệnh.")
        elif key not in _ALLOWED_RULE_KEYS:
            warnings.append(f"Bỏ qua khoá không hỗ trợ: {key}")

    disabled: list[str] = []
    raw_disabled = payload.get("disable", [])
    if isinstance(raw_disabled, list):
        for item in raw_disabled:
            name = str(item).strip().casefold()
            if name not in CATEGORIES:
                warnings.append(f"Không tắt nhóm lạ: {item}")
                continue
            disabled.append(name)
    elif "disable" in payload:
        warnings.append("disable phải là danh sách nhóm")

    hours: dict[str, int] = {}
    raw_hours = payload.get("min_age_hours", {})
    if isinstance(raw_hours, dict):
        for key, value in raw_hours.items():
            name = str(key).strip().casefold()
            if name not in CATEGORY_FLOOR_HOURS:
                warnings.append(f"Không đặt tuổi cho nhóm lạ: {key}")
                continue
            if isinstance(value, bool) or not isinstance(value, int):
                warnings.append(f"Tuổi của {key} phải là số giờ nguyên")
                continue
            floor = CATEGORY_FLOOR_HOURS[name]
            if value < floor:
                warnings.append(f"{name}: giữ mức tối thiểu {floor} giờ, không hạ xuống {value}")
                hours[name] = floor
                continue
            hours[name] = value
    elif "min_age_hours" in payload:
        warnings.append("min_age_hours phải là object")

    excludes: list[str] = []
    raw_excludes = payload.get("exclude", [])
    if isinstance(raw_excludes, list):
        for item in raw_excludes:
            if isinstance(item, str) and item.strip():
                excludes.append(item.strip())
            else:
                warnings.append("Bỏ một dòng loại trừ không phải chữ")
    elif "exclude" in payload:
        warnings.append("exclude phải là danh sách")

    retention = _retention_days(payload.get("retention_days"), "retention_days" in payload, warnings)
    return RuleOverrides(frozenset(disabled), hours, tuple(excludes), tuple(warnings), retention)


def _retention_days(value: object, present: bool, warnings: list[str]) -> int | None:
    if not present:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        warnings.append("retention_days phải là số ngày nguyên")
        return None
    bounded = bound_retention_days(value)
    if bounded != value:
        if value < _MIN_RETENTION_DAYS:
            warnings.append(f"retention_days giữ tối thiểu {_MIN_RETENTION_DAYS} ngày, không hạ xuống {value}")
        else:
            warnings.append(f"retention_days giữ tối đa {_MAX_RETENTION_DAYS} ngày, không tăng lên {value}")
    return bounded


def _process_text(pid: int) -> str:
    if pid <= 0:
        return ""
    if os.name == "nt":
        return _windows_image(pid)
    cmdline = Path(f"/proc/{pid}/cmdline")
    try:
        raw = cmdline.read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\x00", b" ").decode("utf-8", errors="replace")


def _is_poller_text(text: str) -> bool:
    """Nhận process poller theo tên lệnh, không phải thư mục cài đặt tên fb-poller."""
    folded = text.casefold()
    if "fbpolleragent" in folded:
        return True
    tokens = folded.split()
    for index, token in enumerate(tokens):
        name = token.rsplit("/", 1)[-1]
        if name in {"fb-poller", "fb-poller.exe"}:
            nxt = tokens[index + 1] if index + 1 < len(tokens) else ""
            return nxt != "clean"
        if name.startswith("fb_poller"):
            return "clean" not in tokens[index:]
    return False


def _is_hub_text(text: str) -> bool:
    folded = text.casefold()
    return "control_plane" in folded or "fb-poller-hub" in folded


def _process_is_poller(pid: int) -> bool:
    if pid == os.getpid():
        return False
    return _is_poller_text(_process_text(pid))


def _any_process(match: Callable[[str], bool]) -> bool:
    if os.name != "posix":
        return False
    proc = Path("/proc")
    if not proc.is_dir():
        return False
    me = os.getpid()
    checked = 0
    try:
        entries = list(proc.iterdir())
    except OSError:
        return False
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == me:
            continue
        checked += 1
        if checked > _PROC_SCAN_CAP:
            break
        if match(_process_text(pid)):
            return True
    return False


def _windows_image(pid: int) -> str:
    if os.name != "nt":
        return ""
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    except (AttributeError, OSError):
        return ""
    process_query = 0x1000
    handle = kernel.OpenProcess(process_query, False, pid)
    if not handle:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = ctypes.c_ulong(len(buffer))
        query = kernel.QueryFullProcessImageNameW
        if not query(handle, 0, buffer, ctypes.byref(size)):
            return ""
        return buffer.value
    except (AttributeError, OSError):
        return ""
    finally:
        kernel.CloseHandle(handle)


def _under_control_data(path: Path, project_root: Path) -> bool:
    try:
        relative = path.resolve().relative_to(project_root.resolve())
    except (OSError, ValueError):
        return False
    return bool(relative.parts) and relative.parts[0] == "control_data"


def vacuum_databases(
    project_root: Path,
    *,
    apply: bool,
    free_bytes: int | None,
    poller_alive: bool | None = None,
    hub_alive: bool | None = None,
) -> list[VacuumResult]:
    """VACUUM tại chỗ. Poller hoặc hub đang giữ file thì bỏ database đó, không thay file."""
    files = owned_database_files(project_root)
    poller = poller_running(project_root) if poller_alive is None else poller_alive
    hub = hub_running() if hub_alive is None else hub_alive
    rows: list[VacuumResult] = []
    for path in files:
        control = _under_control_data(path, project_root)
        if poller and not control:
            rows.append(
                _vacuum(path, "skipped_locked", _file_size(path), 0, _file_size(path), "poller đang chạy, không vacuum")
            )
            continue
        if hub and control:
            rows.append(
                _vacuum(path, "skipped_locked", _file_size(path), 0, _file_size(path), "hub đang chạy, không vacuum")
            )
            continue
        rows.append(_vacuum_one(path, apply=apply, free_bytes=free_bytes))
    return rows


def hub_running() -> bool:
    """Process control plane. Lệnh clean của poller không tính."""
    return _any_process(_is_hub_text)


def poller_running(project_root: Path, *, probe: Callable[[int], bool] | None = None) -> bool:
    """Pid file, rồi quét process. Service systemd không ghi pid vẫn bị nhận ra."""
    pid_file = project_root / "logs" / "fb-poller.pid"
    if not pid_file.is_symlink() and pid_file.is_file():
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pid = 0
        if pid > 0:
            check = _process_is_poller if probe is None else probe
            try:
                if bool(check(pid)):
                    return True
            except OSError:
                if probe is not None:
                    return False
    if probe is not None:
        return False
    return _any_process(_is_poller_text)


def list_apt_debs(archives: Path) -> list[AptDeb]:
    """Chỉ file .deb nằm đúng một cấp trong thư mục archives của apt."""
    try:
        root = archives.resolve()
    except OSError:
        return []
    if root.name != "archives" or root.parent.name != "apt" or not root.is_dir():
        return []
    found: list[AptDeb] = []
    try:
        children = list(root.iterdir())
    except OSError:
        return []
    for child in children:
        if child.is_symlink() or not child.is_file():
            continue
        if not _DEB_NAME.match(child.name):
            continue
        try:
            resolved = child.resolve()
            st = resolved.stat()
        except OSError:
            continue
        if resolved.parent != root or not stat.S_ISREG(st.st_mode):
            continue
        found.append(AptDeb(path=resolved, size=st.st_size))
    return sorted(found, key=lambda item: str(item.path))


_RPM_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_~^-]*\.rpm$")
_PACMAN_NAME = re.compile(r"^[A-Za-z0-9@][A-Za-z0-9.+_~@^-]*\.pkg\.tar(?:\.[A-Za-z0-9]+)?$")
_SNAP_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")


def _listed_file(path: Path, root: Path) -> AptDeb | None:
    if path.is_symlink() or not path.is_file():
        return None
    try:
        resolved = path.resolve()
        parent = path.parent.resolve()
        st = resolved.stat()
    except OSError:
        return None
    if resolved.parent != parent or not stat.S_ISREG(st.st_mode):
        return None
    if not contained(resolved, root):
        return None
    return AptDeb(path=resolved, size=st.st_size)


def list_rpm_files(cache: Path) -> list[AptDeb]:
    """Chỉ file .rpm nằm trong thư mục packages dưới một cache tên dnf."""
    try:
        root = cache.resolve()
    except OSError:
        return []
    if root.name != "dnf" or not root.is_dir() or root.is_symlink():
        return []
    found: list[AptDeb] = []
    walked = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [name for name in dirnames if not (current / name).is_symlink()]
        if current.name != "packages":
            continue
        for name in filenames:
            walked += 1
            if walked > 10_000:
                return found
            if not _RPM_NAME.match(name):
                continue
            item = _listed_file(current / name, root)
            if item is not None:
                found.append(item)
    return sorted(found, key=lambda item: str(item.path))


def list_pacman_files(cache: Path) -> list[AptDeb]:
    """Chỉ gói nằm đúng một cấp trong pacman/pkg."""
    try:
        root = cache.resolve()
    except OSError:
        return []
    if root.name != "pkg" or root.parent.name != "pacman" or not root.is_dir() or root.is_symlink():
        return []
    found: list[AptDeb] = []
    try:
        children = list(root.iterdir())
    except OSError:
        return []
    for child in children:
        if not _PACMAN_NAME.match(child.name):
            continue
        item = _listed_file(child, root)
        if item is not None:
            found.append(item)
    return sorted(found, key=lambda item: str(item.path))


def list_snap_files(cache: Path) -> list[AptDeb]:
    """Chỉ file thường nằm đúng một cấp trong snapd/cache. Không đụng lock."""
    try:
        root = cache.resolve()
    except OSError:
        return []
    if root.name != "cache" or root.parent.name != "snapd" or not root.is_dir() or root.is_symlink():
        return []
    found: list[AptDeb] = []
    try:
        children = list(root.iterdir())
    except OSError:
        return []
    for child in children:
        if child.name == "lock" or child.name.startswith("."):
            continue
        if not _SNAP_NAME.match(child.name):
            continue
        item = _listed_file(child, root)
        if item is not None:
            found.append(item)
    return sorted(found, key=lambda item: str(item.path))


def journal_bytes(directories: list[Path]) -> tuple[int, str]:
    total = 0
    notes: list[str] = []
    for directory in directories:
        if not directory.exists():
            continue
        if directory.is_symlink() or not directory.is_dir() or directory.name != "journal":
            notes.append(f"Bỏ qua {directory}: không phải thư mục journal")
            continue
        try:
            root = directory.resolve()
        except OSError as exc:
            notes.append(f"{directory}: {exc.strerror or exc}")
            continue
        walked = 0
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            current = Path(dirpath)
            dirnames[:] = [name for name in dirnames if not (current / name).is_symlink()]
            for name in filenames:
                walked += 1
                if walked > 100_000:
                    notes.append(f"Dừng đếm journal trong {root}")
                    return total, "; ".join(notes)
                path = current / name
                if path.is_symlink() or not contained(path, root):
                    continue
                try:
                    st = path.lstat()
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    total += st.st_size
    return total, "; ".join(notes)


def inspect_system(
    *,
    apt_archives: Path = Path("/var/cache/apt/archives"),
    journal_dirs: tuple[Path, ...] = (Path("/var/log/journal"), Path("/run/log/journal")),
    dnf_cache: Path = Path("/var/cache/dnf"),
    pacman_cache: Path = Path("/var/cache/pacman/pkg"),
    snap_cache: Path = Path("/var/lib/snapd/cache"),
) -> SystemReport:
    debs = tuple(list_apt_debs(apt_archives))
    rpms = tuple(list_rpm_files(dnf_cache))
    pacman_pkgs = tuple(list_pacman_files(pacman_cache))
    snap_files = tuple(list_snap_files(snap_cache))
    used, note = journal_bytes(list(journal_dirs))
    other: list[tuple[str, int]] = []
    for label, folder, listed in (
        ("dnf", dnf_cache, rpms),
        ("pacman", pacman_cache, pacman_pkgs),
        ("snap", snap_cache, snap_files),
    ):
        size = sum(item.size for item in listed)
        if size <= 0:
            size = _report_only_size(folder)
        if size > 0:
            other.append((label, size))
    notes: list[str] = []
    if other:
        notes.append("Chỉ xoá file gói đã tải. Không chạy autoremove và không gỡ phần mềm đang cài.")
    if not debs and apt_archives == Path("/var/cache/apt/archives") and not apt_archives.is_dir():
        notes.append("Không thấy /var/cache/apt/archives.")
    return SystemReport(
        apt_archives=str(apt_archives),
        debs=debs,
        journal_bytes=used,
        journal_note=note,
        other=tuple(other),
        notes=tuple(notes),
        rpms=rpms,
        pacman_pkgs=pacman_pkgs,
        snap_files=snap_files,
        journal_dirs=tuple(str(path) for path in journal_dirs),
        dnf_root=str(dnf_cache),
        pacman_root=str(pacman_cache),
        snap_root=str(snap_cache),
    )


def _delete_listed(items: tuple[AptDeb, ...] | list[AptDeb], allowed: dict[Path, int], label: str) -> tuple[int, int, list[str]]:
    deleted = 0
    freed = 0
    errors: list[str] = []
    for item in items:
        try:
            resolved = item.path.resolve()
        except OSError as exc:
            errors.append(f"{item.path}: {exc.strerror or exc}")
            continue
        if resolved not in allowed or resolved.is_symlink():
            errors.append(f"{item.path}: không còn là gói {label} an toàn")
            continue
        try:
            size = resolved.stat().st_size
            resolved.unlink()
        except OSError as exc:
            errors.append(f"{resolved}: {exc.strerror or exc}")
            continue
        deleted += 1
        freed += size
    return deleted, freed, errors


def apply_system(
    report: SystemReport,
    *,
    apt_archives: Path,
    journal: bool = True,
    journal_limit_bytes: int = 200 * 1024 * 1024,
) -> SystemReport:
    deleted, freed, errors = _delete_listed(
        report.debs,
        {item.path: item.size for item in list_apt_debs(apt_archives)},
        "deb",
    )
    deleted_rpms, rpm_freed, rpm_errors = _delete_listed(
        report.rpms,
        {item.path: item.size for item in list_rpm_files(Path(report.dnf_root))} if report.dnf_root else {},
        "rpm",
    )
    deleted_pacman, pacman_freed, pacman_errors = _delete_listed(
        report.pacman_pkgs,
        {item.path: item.size for item in list_pacman_files(Path(report.pacman_root))} if report.pacman_root else {},
        "pacman",
    )
    deleted_snaps, snap_freed, snap_errors = _delete_listed(
        report.snap_files,
        {item.path: item.size for item in list_snap_files(Path(report.snap_root))} if report.snap_root else {},
        "snap",
    )
    freed += rpm_freed + pacman_freed + snap_freed
    errors.extend(rpm_errors)
    errors.extend(pacman_errors)
    errors.extend(snap_errors)
    status = "skipped"
    detail = ""
    user_status = "skipped"
    user_detail = ""
    if journal:
        user_status, user_detail = vacuum_journal(limit_bytes=journal_limit_bytes, user=True)
        status, detail = vacuum_journal(limit_bytes=journal_limit_bytes, user=False)
        after, _note = journal_bytes([Path(path) for path in report.journal_dirs])
        freed += max(0, report.journal_bytes - after)
    notes = tuple(report.notes) + tuple(errors)
    return replace(
        report,
        deleted_debs=deleted,
        deleted_rpms=deleted_rpms,
        deleted_pacman=deleted_pacman,
        deleted_snaps=deleted_snaps,
        bytes_freed=freed,
        journal_status=status,
        journal_detail=detail,
        user_journal_status=user_status,
        user_journal_detail=user_detail,
        notes=notes,
    )


def vacuum_journal(
    *,
    limit_bytes: int = 200 * 1024 * 1024,
    binary: Path | None = None,
    runner: Callable[[list[str]], tuple[int, str]] | None = None,
    user: bool = False,
) -> tuple[str, str]:
    """Gọi đúng journalctl. `--user` thu journal của user trước. Không thử sudo."""
    tool = Path("/usr/bin/journalctl") if binary is None else binary
    if tool.as_posix() not in _JOURNAL_BINARIES:
        return "refused", "Chỉ chạy journalctl từ /usr/bin hoặc /bin."
    if limit_bytes < _JOURNAL_MIN:
        return "refused", "Giới hạn journal dưới 50 MB bị từ chối."
    if user and runner is None and _effective_uid_zero():
        return "skipped", "Bỏ journal của user khi chạy bằng root."
    if runner is None and not _trusted_journalctl(tool):
        return "unavailable", "Không có journalctl trong /usr/bin hoặc /bin. Không gọi lệnh khác."
    mebibytes = limit_bytes // (1024 * 1024)
    argv = [tool.as_posix()]
    if user:
        argv.append("--user")
    argv.append(f"--vacuum-size={mebibytes}M")
    if runner is None:
        try:
            completed = subprocess.run(argv, check=False, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return "error", str(exc)[:500]
        output = ((completed.stdout or "") + (completed.stderr or ""))[-2000:]
        if completed.returncode != 0:
            return "denied", output or f"journalctl trả về {completed.returncode}. Không thử sudo."
        return "vacuumed", output
    try:
        code, output = runner(argv)
    except OSError as exc:
        return "error", str(exc)[:500]
    if code != 0:
        return "denied", (output or f"journalctl trả về {code}. Không thử sudo.")[:500]
    return "vacuumed", output[:500]


def list_startup(
    home: Path,
    *,
    platform: str,
    include_system: bool = False,
    crontab: str | None = None,
    system_autostart: Path | None = None,
) -> list[StartupEntry]:
    """Đọc mục tự chạy. Không có hàm tắt.

    `crontab` là nội dung đã đọc. None thì không đụng crontab của user.
    """
    if platform == "nt":
        rows = _windows_startup(home)
    elif platform == "posix":
        rows = _posix_startup(home, include_system=include_system, system_autostart=system_autostart)
    else:
        raise ValueError(f"platform không hỗ trợ: {platform}")
    if crontab is not None:
        rows.extend(parse_crontab(crontab))
    return rows


def parse_crontab(text: str) -> list[StartupEntry]:
    """Đọc crontab đã có. Không ghi, không chạy lệnh trong file."""
    rows: list[StartupEntry] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("@"):
            parts = stripped.split(maxsplit=1)
            command = parts[1] if len(parts) > 1 else ""
            name = parts[0][:80]
        else:
            bits = stripped.split(maxsplit=5)
            if len(bits) < 6:
                continue
            command = bits[5]
            name = " ".join(bits[:5])[:80]
        rows.append(
            StartupEntry(
                source="crontab",
                name=name,
                command=command[:300],
                enabled=True,
                keeps_poller=_keeps_poller(command),
            )
        )
    return rows


def read_user_crontab(
    *,
    binary: Path | None = None,
    runner: Callable[[list[str]], tuple[int, str]] | None = None,
) -> str:
    """Chạy crontab -l từ /usr/bin hoặc /bin. Lỗi thì trả về chuỗi rỗng."""
    tool = Path("/usr/bin/crontab") if binary is None else binary
    if tool.as_posix() not in {"/usr/bin/crontab", "/bin/crontab"}:
        return ""
    argv = [tool.as_posix(), "-l"]
    if runner is not None:
        try:
            code, output = runner(argv)
        except OSError:
            return ""
        return output if code == 0 else ""
    if not tool.exists():
        return ""
    try:
        resolved = tool.resolve()
    except OSError:
        return ""
    if not resolved.name.startswith("crontab") or resolved.parent.as_posix() not in {"/usr/bin", "/bin", "/usr/sbin"}:
        return ""
    if not os.access(resolved, os.X_OK):
        return ""
    try:
        completed = subprocess.run(argv, check=False, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if completed.returncode != 0:
        return ""
    return completed.stdout or ""


def _vacuum_one(path: Path, *, apply: bool, free_bytes: int | None) -> VacuumResult:
    before = _file_size(path)
    if path.name.casefold() in PROTECTED_FILE_NAMES:
        return _vacuum(path, "skipped_protected", before, 0, before, "tên file được bảo vệ")
    if path.is_symlink():
        return _vacuum(path, "skipped_invalid", before, 0, before, "symlink")
    if before > _MAX_VACUUM_BYTES:
        return _vacuum(path, "skipped_large", before, 0, before, "lớn hơn 4 GB, không vacuum tự động")
    try:
        header = _read_header(path)
    except OSError as exc:
        return _vacuum(path, "error", before, 0, before, exc.strerror or str(exc))
    if not header.startswith(_SQLITE_HEADER):
        return _vacuum(path, "skipped_invalid", before, 0, before, "không phải SQLite")
    mode = "rw" if apply else "ro"
    try:
        connection = sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, timeout=1.0)
    except sqlite3.OperationalError as exc:
        return _locked_or_error(path, before, exc)
    connection.isolation_level = None
    try:
        connection.execute("PRAGMA busy_timeout=1000")
        invalid = _quick_check(connection)
        if invalid is not None:
            return _vacuum(path, "skipped_invalid", before, 0, before, invalid)
        reclaimable = _reclaimable_bytes(connection) + _wal_bytes(path)
        footprint = max(1, before + _wal_bytes(path))
        if reclaimable < _SMALL_RECLAIM and reclaimable * 10 < footprint:
            return _vacuum(path, "skipped_small", before, reclaimable, before, "ít trang trống, không viết lại cả file")
        if not apply:
            return _vacuum(path, "preview", before, reclaimable, before, "chưa vacuum")
        free_now = _live_free(path, free_bytes)
        if free_now is None or free_now < before + _wal_bytes(path) + _VACUUM_MARGIN:
            return _vacuum(path, "skipped_space", before, reclaimable, before, "cần thêm chỗ trống để viết lại database")
        try:
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.OperationalError as exc:
            return _locked_or_error(path, before, exc)
        connection.execute("VACUUM")
        invalid = _quick_check(connection)
        after = _file_size(path)
        if invalid is not None:
            return _vacuum(path, "error", before, reclaimable, after, invalid)
        return _vacuum(path, "vacuumed", before, reclaimable, after, "đã thu nhỏ tại chỗ")
    except sqlite3.OperationalError as exc:
        return _locked_or_error(path, before, exc)
    except sqlite3.DatabaseError as exc:
        return _vacuum(path, "error", before, 0, _file_size(path), str(exc)[:300])
    finally:
        connection.close()


def _locked_or_error(path: Path, before: int, exc: sqlite3.OperationalError) -> VacuumResult:
    text = str(exc).casefold()
    if "locked" in text or "busy" in text:
        return _vacuum(path, "skipped_locked", before, 0, before, "database đang được dùng, bỏ qua")
    return _vacuum(path, "error", before, 0, before, str(exc)[:300])


def _quick_check(connection: sqlite3.Connection) -> str | None:
    rows = connection.execute("PRAGMA quick_check").fetchall()
    if not rows or any(str(row[0]).lower() != "ok" for row in rows):
        return "quick_check không đạt"
    return None


def _reclaimable_bytes(connection: sqlite3.Connection) -> int:
    page = connection.execute("PRAGMA page_size").fetchone()
    free_pages = connection.execute("PRAGMA freelist_count").fetchone()
    if page is None or free_pages is None:
        return 0
    return int(page[0]) * int(free_pages[0])


def _read_header(path: Path) -> bytes:
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags)
    try:
        return os.read(fd, 16)
    finally:
        os.close(fd)


def _wal_bytes(path: Path) -> int:
    side = path.with_name(path.name + "-wal")
    try:
        if side.is_symlink() or not side.is_file():
            return 0
        resolved = side.resolve()
        if resolved.parent != path.resolve().parent:
            return 0
        return side.stat().st_size
    except OSError:
        return 0


def _live_free(path: Path, fallback: int | None) -> int | None:
    try:
        probe = path if path.exists() else path.parent
        return shutil.disk_usage(probe).free
    except OSError:
        return fallback


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _vacuum(
    path: Path,
    status: VacuumStatus,
    before: int,
    reclaimable: int,
    after: int,
    detail: str,
) -> VacuumResult:
    return VacuumResult(path, status, before, reclaimable, after, detail)


def _effective_uid_zero() -> bool:
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None:
        return False
    return int(geteuid()) == 0


def redact_command(command: str) -> str:
    """Che giá trị đứng sau token, password, secret. Phần còn lại giữ để nhận poller."""
    return _SECRET_VALUE.sub(lambda match: f"{match.group(1)}{match.group(2)}***", command)


def _trusted_journalctl(path: Path) -> bool:
    if not path.exists():
        return False
    try:
        resolved = path.resolve()
    except OSError:
        return False
    return resolved.name == "journalctl" and resolved.parent.as_posix() in {"/usr/bin", "/bin", "/usr/lib/systemd"} and os.access(resolved, os.X_OK)


def _report_only_size(path: Path) -> int:
    allowed = {item.as_posix() for _, item in _REPORT_ONLY}
    if path.as_posix() not in allowed or path.is_symlink() or not path.is_dir():
        return 0
    total = 0
    walked = 0
    try:
        root = path.resolve()
    except OSError:
        return 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [name for name in dirnames if not (current / name).is_symlink()]
        for name in filenames:
            walked += 1
            if walked > 5000:
                return total
            child = current / name
            if child.is_symlink() or not contained(child, root):
                continue
            try:
                st = child.lstat()
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
    return total


def _posix_startup(
    home: Path,
    *,
    include_system: bool,
    system_autostart: Path | None = None,
) -> list[StartupEntry]:
    rows: list[StartupEntry] = []
    autostart = home / ".config" / "autostart"
    if autostart.is_dir() and not autostart.is_symlink():
        try:
            children = sorted(autostart.iterdir(), key=lambda item: item.name)
        except OSError:
            children = []
        for child in children:
            if child.is_symlink() or not child.is_file() or child.suffix.casefold() != ".desktop":
                continue
            parsed = _parse_desktop(child)
            if parsed is not None:
                rows.append(parsed)
    wants = home / ".config" / "systemd" / "user" / "default.target.wants"
    rows.extend(_systemd_wants(wants, home, include_system=include_system))
    if include_system:
        folder = Path("/etc/xdg/autostart") if system_autostart is None else system_autostart
        rows.extend(_desktop_directory(folder, source="xdg-system"))
    return rows


def _desktop_directory(folder: Path, *, source: str) -> list[StartupEntry]:
    if not folder.is_dir() or folder.is_symlink():
        return []
    try:
        children = sorted(folder.iterdir(), key=lambda item: item.name)
    except OSError:
        return []
    rows: list[StartupEntry] = []
    for child in children:
        if child.is_symlink() or not child.is_file() or child.suffix.casefold() != ".desktop":
            continue
        parsed = _parse_desktop(child, source=source)
        if parsed is not None:
            rows.append(parsed)
    return rows


def _parse_desktop(path: Path, *, source: str = "autostart") -> StartupEntry | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    in_entry = False
    fields: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("["):
            in_entry = stripped.casefold() == "[desktop entry]"
            continue
        if not in_entry or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        fields[key.strip().casefold()] = value.strip()
    command = fields.get("exec", "")[:300]
    hidden = fields.get("hidden", "").casefold() == "true"
    enabled_flag = fields.get("x-gnome-autostart-enabled", "true").casefold() != "false"
    kde_flag = fields.get("x-kde-autostart-enabled", "true").casefold() != "false"
    return StartupEntry(
        source=source,
        name=(fields.get("name") or path.stem)[:200],
        command=command,
        enabled=not hidden and enabled_flag and kde_flag,
        keeps_poller=_keeps_poller(command),
    )


def _systemd_wants(wants: Path, home: Path, *, include_system: bool) -> list[StartupEntry]:
    if not wants.is_dir() or wants.is_symlink():
        return []
    allowed = [home / ".config" / "systemd" / "user"]
    if include_system:
        allowed.extend(
            [Path("/etc/systemd/user"), Path("/usr/lib/systemd/user"), Path("/lib/systemd/user")]
        )
    rows: list[StartupEntry] = []
    try:
        children = sorted(wants.iterdir(), key=lambda item: item.name)
    except OSError:
        return []
    for child in children:
        command = ""
        try:
            target = child.resolve()
        except OSError:
            continue
        if target.is_file() and not target.is_symlink() and _under_any(target, allowed):
            command = _exec_start(target)
        rows.append(
            StartupEntry(
                source="systemd-user",
                name=child.name[:200],
                command=command[:300],
                enabled=True,
                keeps_poller=_keeps_poller(command) or _keeps_poller(child.name),
            )
        )
    return rows


def _exec_start(path: Path) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    pending = ""
    for line in lines:
        stripped = line.strip()
        if pending:
            piece = stripped[:-1].rstrip() if stripped.endswith("\\") else stripped
            pending = f"{pending} {piece}".strip()
            if stripped.endswith("\\"):
                continue
            return pending
        if not stripped.lower().startswith("execstart="):
            continue
        value = stripped.split("=", 1)[1].strip()
        if value.endswith("\\"):
            pending = value[:-1].rstrip()
            continue
        return value
    return pending.strip()


def _windows_startup(home: Path) -> list[StartupEntry]:
    rows: list[StartupEntry] = []
    folder = home / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    if folder.is_dir() and not folder.is_symlink():
        try:
            children = sorted(folder.iterdir(), key=lambda item: item.name)
        except OSError:
            children = []
        for child in children:
            if child.is_symlink() or not child.is_file():
                continue
            hint = _lnk_hint(child) if child.suffix.casefold() == ".lnk" else ""
            command = hint[:300] if hint.strip() else str(child)[:300]
            rows.append(
                StartupEntry(
                    source="startup-folder",
                    name=child.name[:200],
                    command=command,
                    enabled=True,
                    keeps_poller=_keeps_poller(child.name) or _keeps_poller(hint),
                )
            )
    rows.extend(_run_key())
    return rows


def _run_key() -> list[StartupEntry]:
    if winreg is None:
        return []
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run")
    except OSError:
        return []
    rows: list[StartupEntry] = []
    try:
        index = 0
        while True:
            try:
                name, value, _kind = winreg.EnumValue(key, index)
            except OSError:
                break
            command = value[:300] if isinstance(value, str) else ""
            rows.append(
                StartupEntry(
                    source="run-key",
                    name=str(name)[:200],
                    command=command,
                    enabled=True,
                    keeps_poller=_keeps_poller(command),
                )
            )
            index += 1
    finally:
        winreg.CloseKey(key)
    return rows


def _under_any(path: Path, roots: list[Path]) -> bool:
    for root in roots:
        try:
            path.resolve().relative_to(root.resolve())
        except (OSError, ValueError):
            continue
        return True
    return False


def _keeps_poller(command: str) -> bool:
    folded = command.casefold()
    return any(marker in folded for marker in _POLLER_MARKERS)


def vacuum_payload(rows: list[VacuumResult]) -> list[dict[str, object]]:
    return [
        {
            "path": str(row.path),
            "status": row.status,
            "bytes_before": row.bytes_before,
            "bytes_reclaimable": row.bytes_reclaimable,
            "bytes_after": row.bytes_after,
            "detail": row.detail,
        }
        for row in rows
    ]


def system_payload(report: SystemReport) -> dict[str, object]:
    return {
        "apt_archives": report.apt_archives,
        "deb_bytes": sum(item.size for item in report.debs),
        "deb_files": len(report.debs),
        "journal_bytes": report.journal_bytes,
        "journal_note": report.journal_note,
        "other": [{"name": name, "bytes": size} for name, size in report.other],
        "notes": list(report.notes),
        "deleted_debs": report.deleted_debs,
        "bytes_freed": report.bytes_freed,
        "journal_status": report.journal_status,
        "journal_detail": report.journal_detail,
        "user_journal_status": report.user_journal_status,
        "user_journal_detail": report.user_journal_detail,
    }


def _lnk_hint(path: Path) -> str:
    """Đọc chuỗi trong shortcut. Không chạy file."""
    try:
        raw = path.read_bytes()[:1_048_576]
    except OSError:
        return ""
    utf16 = raw.decode("utf-16le", errors="ignore")
    latin = raw.decode("latin-1", errors="ignore")
    return (utf16 + "\n" + latin)[:4000]


def startup_payload(rows: list[StartupEntry]) -> list[dict[str, object]]:
    return [
        {
            "source": row.source,
            "name": row.name,
            "command": redact_command(row.command),
            "enabled": row.enabled,
            "keeps_poller": row.keeps_poller,
        }
        for row in rows
    ]
