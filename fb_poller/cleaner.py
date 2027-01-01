"""Dọn rác an toàn để PC chạy poller đỡ đầy ổ và đỡ đơ.

Chỉ xoá trong các thư mục rác đã biết: file tạm cũ, cache trình duyệt,
thùng rác, báo cáo lỗi, log poller nằm im hoặc log đang phình. Không nhận
đường dẫn tuỳ ý từ người dùng.

Không đụng cookie, mật khẩu, database, .env, URL, proxy, mã nguồn,
thư mục hệ thống, hay bộ cài Playwright (cài lại trình duyệt rất nặng).
"""

from __future__ import annotations

import os
import shutil
import stat
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fb_poller.config import ROOT

Action = Literal["delete", "trim"]
Mode = Literal["delete", "logs"]
DiskLevel = Literal["ok", "low", "critical"]

LOG_TRIM_BYTES = 128 * 1024 * 1024
LOG_TAIL_BYTES = 8 * 1024 * 1024
_GIB = 1024 ** 3

# Tên thư mục được phép làm gốc khi xoá. Thư mục hồ sơ trình duyệt
# (User Data, Default, .config, ...) không nằm ở đây.
CLEAN_ROOT_NAMES = frozenset(
    {
        "cache",
        "code cache",
        "gpucache",
        "shadercache",
        "grshadercache",
        "cachestorage",
        "reports",
        "cache2",
        "startupcache",
        "tmp",
        "temp",
        "pip",
        "thumbnails",
        "files",
        "info",
        "logs",
        "playwright-report",
        "test-results",
        "crashdumps",
        "reportarchive",
        "reportqueue",
        "inetcache",
    }
)

ALLOWED_PROJECT_DIRS = frozenset({"logs", "playwright-report", "test-results"})

PROTECTED_DIR_NAMES = frozenset(
    {
        ".git",
        ".venv",
        ".ssh",
        ".gnupg",
        ".aws",
        "node_modules",
        "data",
        "control_data",
        "windows",
        "system32",
        "syswow64",
        "program files",
        "program files (x86)",
    }
)

PROTECTED_FILE_NAMES = frozenset(
    {
        ".env",
        "posts.txt",
        "proxies_static.txt",
        "proxies_4g.txt",
        "config.json",
        "cookies",
        "cookies.sqlite",
        "cookies.sqlite-wal",
        "login data",
        "login data-journal",
        "login data for account",
        "logins.json",
        "web data",
        "web data-journal",
        "bookmarks",
        "bookmarks.bak",
        "preferences",
        "prefs.js",
        "history",
        "favicons",
        "sessionstore.jsonlz4",
        "extensions.json",
    }
)

PROTECTED_SUFFIXES = frozenset(
    {
        ".db",
        ".db-wal",
        ".db-shm",
        ".sqlite",
        ".sqlite-wal",
        ".sqlite-shm",
        ".sqlite3",
    }
)

_BANNED_COMPONENTS = frozenset(
    {
        "system32",
        "syswow64",
        "program files",
        "program files (x86)",
        ".ssh",
        ".gnupg",
        ".aws",
    }
)

_SHALLOW_FORBIDDEN = frozenset(
    {
        "home",
        "users",
        "etc",
        "usr",
        "bin",
        "boot",
        "root",
        "proc",
        "sys",
        "dev",
        "windows",
        "program files",
        "program files (x86)",
    }
)

_BROWSER_CACHE_RELS = (
    "Cache",
    "Code Cache",
    "GPUCache",
    "ShaderCache",
    "GrShaderCache",
    "Service Worker/CacheStorage",
    "Crashpad/reports",
)
_FIREFOX_CACHE_RELS = ("cache2", "startupCache")
_BROWSER_TOP_LEVEL = ("ShaderCache", "GrShaderCache", "Crashpad/reports")

# Poller/agent giữ các file này mở. Xoá sẽ làm process ghi tiếp vào inode đã gỡ
# và ổ vẫn đầy. Chỉ cắt đuôi.
ACTIVE_LOG_NAMES = frozenset(
    {
        "fb-poller.out",
        "fb-poller.service.log",
        "server.out",
        "agent.log",
    }
)


@dataclass(frozen=True)
class JunkTarget:
    """Một thư mục rác đã biết. `root` phải là chính thư mục cache/temp/log, không phải hồ sơ."""

    id: str
    title: str
    root: Path
    min_age: timedelta
    mode: Mode
    only_owned: bool = False
    owner_uid: int | None = None
    trim_bytes: int = 0
    tail_bytes: int = 0


@dataclass(frozen=True)
class JunkFile:
    target_id: str
    title: str
    root: Path
    path: Path
    size: int
    action: Action
    trim_keep_bytes: int = 0
    only_owned: bool = False
    owner_uid: int | None = None


@dataclass
class CleanPlan:
    items: list[JunkFile] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    home: Path | None = None
    project_root: Path | None = None

    def reclaimable_bytes(self) -> int:
        return sum(reclaimable(item) for item in self.items)


@dataclass(frozen=True)
class TargetSummary:
    id: str
    title: str
    files: int
    bytes: int


@dataclass
class ApplyResult:
    deleted_files: int = 0
    trimmed_files: int = 0
    removed_dirs: int = 0
    bytes_freed: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class DiskStatus:
    path: Path
    total: int
    free: int

    @property
    def free_ratio(self) -> float:
        if self.total <= 0:
            return 1.0
        return self.free / self.total

    @property
    def level(self) -> DiskLevel:
        return disk_level(self.free, self.total)


@dataclass
class CleanReport:
    plan: CleanPlan
    disk: DiskStatus | None
    applied: ApplyResult | None = None

    @property
    def advice(self) -> str:
        junk = self.plan.reclaimable_bytes()
        if self.disk is None:
            if junk > 0:
                return "Có rác có thể dọn. Chưa đọc được dung lượng ổ đĩa."
            return "Không thấy rác đủ cũ để dọn."
        return stability_advice(self.disk, junk)


def disk_level(free_bytes: int, total_bytes: int) -> DiskLevel:
    """Mức ổn định theo chỗ trống. Poller và Chromium chết khi ổ gần đầy."""
    if total_bytes <= 0:
        return "ok"
    ratio = free_bytes / total_bytes
    free_gb = free_bytes / _GIB
    if ratio < 0.08 or free_gb < 5:
        return "critical"
    if ratio < 0.15 or free_gb < 20:
        return "low"
    return "ok"


def stability_advice(disk: DiskStatus, junk_bytes: int) -> str:
    level = disk.level
    if level == "critical":
        return (
            "Ổ đĩa gần đầy — máy dễ đơ, trình duyệt và poller có thể dừng vì không ghi được file. "
            "Nên dọn ngay."
        )
    if level == "low":
        return "Ổ đĩa còn ít chỗ trống. Dọn rác giúp máy chạy ổn định hơn."
    if level == "ok" and junk_bytes >= _GIB:
        return "Ổ đĩa còn chỗ, nhưng rác đã hơn 1 GB. Dọn để máy nhẹ và ổn định hơn."
    if level == "ok" and junk_bytes > 0:
        return "Máy vẫn ổn. Có một ít rác cũ, dọn được nếu muốn gọn hơn."
    if level == "ok":
        return "Không thấy rác đủ cũ. Ổ đĩa còn chỗ, máy đang ở trạng thái ổn."
    unexpected: DiskLevel = level
    raise RuntimeError(f"mức ổ đĩa không hỗ trợ: {unexpected}")


def format_bytes(size: int) -> str:
    value = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{max(0, size)} B"


def disk_status(path: Path) -> DiskStatus:
    usage = shutil.disk_usage(path if path.exists() else path.parent)
    return DiskStatus(path=path, total=usage.total, free=usage.free)


def select_disk(paths: list[Path]) -> DiskStatus | None:
    """Chọn ổ đang chật nhất trong các đường dẫn còn đọc được."""
    best: DiskStatus | None = None
    seen: set[str] = set()
    for raw in paths:
        probe = raw if raw.exists() else raw.parent
        if not probe.exists():
            continue
        try:
            anchor = probe.resolve().anchor
        except OSError:
            continue
        if anchor in seen:
            continue
        seen.add(anchor)
        try:
            status = disk_status(probe)
        except OSError:
            continue
        if best is None or (status.free_ratio, status.free) < (best.free_ratio, best.free):
            best = status
    return best


def system_temp_dir() -> Path:
    for key in ("TEMP", "TMP", "TMPDIR"):
        raw = os.environ.get(key, "").strip()
        if raw:
            return Path(raw)
    if os.name == "nt":
        return Path.home() / "AppData" / "Local" / "Temp"
    return Path("/tmp")


def root_is_safe(
    root: Path,
    *,
    home: Path | None = None,
    project_root: Path | None = None,
) -> bool:
    """Từ chối gốc ổ, thư mục hệ thống, hồ sơ, và mọi thứ trong project ngoài log/báo cáo test."""
    try:
        resolved = root.resolve()
    except OSError:
        return False
    if resolved.parent == resolved:
        return False
    folded = [part.casefold() for part in resolved.parts]
    if any(part in _BANNED_COMPONENTS for part in folded):
        return False
    if "windows" in folded and "appdata" not in folded:
        return False
    if home is not None:
        try:
            if resolved == home.resolve():
                return False
        except OSError:
            return False
    if len(resolved.parts) == 2 and folded[-1] in _SHALLOW_FORBIDDEN:
        return False
    if resolved.name.casefold() not in CLEAN_ROOT_NAMES:
        return False
    if len(resolved.parts) < 3 and resolved.as_posix().rstrip("/").casefold() != "/tmp":
        return False
    if not _generic_name_has_parent(resolved):
        return False
    if project_root is not None and not _project_dir_allowed(resolved, project_root):
        return False
    return True


def default_targets(
    *,
    home: Path,
    project_root: Path,
    temp_dir: Path | None = None,
    platform: str | None = None,
    min_temp_hours: int = 24,
    log_keep_days: int = 7,
    cache_min_hours: int = 1,
    include_system_locations: bool = True,
    log_trim_bytes: int = LOG_TRIM_BYTES,
    log_tail_bytes: int = LOG_TAIL_BYTES,
) -> list[JunkTarget]:
    system = platform if platform is not None else os.name
    if system not in {"nt", "posix"}:
        raise ValueError(f"platform không hỗ trợ: {system}")
    temp_age = timedelta(hours=max(1, min_temp_hours))
    cache_age = timedelta(hours=max(0, cache_min_hours))
    log_age = timedelta(days=max(1, log_keep_days))
    week = timedelta(days=7)
    targets: list[JunkTarget] = []

    def add(target: JunkTarget) -> None:
        targets.append(target)

    temp = temp_dir or system_temp_dir()
    add(
        JunkTarget(
            id="user-temp",
            title="File tạm của user",
            root=temp,
            min_age=temp_age,
            mode="delete",
            only_owned=_temp_only_owned(temp, home, system),
        )
    )
    if system == "posix" and include_system_locations:
        var_tmp = Path("/var/tmp")
        if var_tmp.is_dir():
            add(
                JunkTarget(
                    id="var-tmp",
                    title="File tạm hệ thống (/var/tmp)",
                    root=var_tmp,
                    min_age=max(temp_age, week),
                    mode="delete",
                    only_owned=True,
                )
            )

    if system == "nt":
        local = home / "AppData" / "Local"
        roaming = home / "AppData" / "Roaming"
        _add_browser_caches(add, local / "Google" / "Chrome" / "User Data", "chrome", "Chrome", cache_age)
        _add_browser_caches(add, local / "Microsoft" / "Edge" / "User Data", "edge", "Edge", cache_age)
        _add_browser_caches(
            add,
            local / "BraveSoftware" / "Brave-Browser" / "User Data",
            "brave",
            "Brave",
            cache_age,
        )
        _add_browser_caches(add, local / "Chromium" / "User Data", "chromium", "Chromium", cache_age)
        _add_firefox_caches(
            add,
            roaming / "Mozilla" / "Firefox" / "Profiles",
            "firefox",
            "Firefox",
            cache_age,
        )
        for title, folder, age in (
            ("Dump lỗi ứng dụng", local / "CrashDumps", temp_age),
            ("Báo cáo lỗi Windows", local / "Microsoft" / "Windows" / "WER" / "ReportArchive", temp_age),
            ("Hàng đợi báo cáo lỗi Windows", local / "Microsoft" / "Windows" / "WER" / "ReportQueue", temp_age),
            ("Cache Internet Explorer", local / "Microsoft" / "Windows" / "INetCache", cache_age),
            (
                "Cache tải Windows",
                local / "Microsoft" / "Windows" / "DeliveryOptimization" / "Cache",
                temp_age,
            ),
            ("Cache pip", local / "pip" / "Cache", week),
        ):
            _add_if_dir(add, folder, title, age)
    else:
        _add_browser_caches(add, home / ".cache" / "google-chrome", "chrome", "Chrome", cache_age)
        _add_browser_caches(add, home / ".config" / "google-chrome", "chrome-config", "Chrome", cache_age)
        _add_browser_caches(add, home / ".cache" / "microsoft-edge", "edge", "Edge", cache_age)
        _add_browser_caches(
            add,
            home / ".cache" / "BraveSoftware" / "Brave-Browser",
            "brave",
            "Brave",
            cache_age,
        )
        _add_browser_caches(add, home / ".cache" / "chromium", "chromium", "Chromium", cache_age)
        _add_firefox_caches(add, home / ".cache" / "mozilla" / "firefox", "firefox", "Firefox", cache_age)
        _add_if_dir(add, home / ".cache" / "thumbnails", "Ảnh thu nhỏ", cache_age)
        _add_if_dir(add, home / ".cache" / "pip", "Cache pip", week)
        for name, title in (("files", "Thùng rác"), ("info", "Mô tả thùng rác")):
            _add_if_dir(add, home / ".local" / "share" / "Trash" / name, title, temp_age)

    add(
        JunkTarget(
            id="project-logs",
            title="Log poller",
            root=project_root / "logs",
            min_age=log_age,
            mode="logs",
            trim_bytes=max(0, log_trim_bytes),
            tail_bytes=max(1, log_tail_bytes),
        )
    )
    day = timedelta(days=1)
    for folder, title in (
        (project_root / "playwright-report", "Báo cáo Playwright"),
        (project_root / "test-results", "Kết quả test cũ"),
    ):
        if folder.is_dir():
            add(JunkTarget(id=folder.name, title=title, root=folder, min_age=day, mode="delete"))
    return targets


def build_plan(
    targets: list[JunkTarget],
    *,
    now: datetime | None = None,
    home: Path | None = None,
    project_root: Path | None = None,
) -> CleanPlan:
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    items: list[JunkFile] = []
    warnings: list[str] = []
    for target in targets:
        found, notes = scan_target(target, moment, home=home, project_root=project_root)
        items.extend(found)
        warnings.extend(notes)
    return CleanPlan(
        items=_dedupe(items),
        warnings=warnings,
        home=home,
        project_root=project_root,
    )


def scan_target(
    target: JunkTarget,
    now: datetime,
    *,
    home: Path | None = None,
    project_root: Path | None = None,
) -> tuple[list[JunkFile], list[str]]:
    warnings: list[str] = []
    root = target.root
    if not root_is_safe(root, home=home, project_root=project_root):
        warnings.append(f"Bỏ qua {root}: không phải thư mục rác an toàn")
        return [], warnings
    if not root.exists():
        return [], warnings
    if root.is_symlink() or not root.is_dir():
        warnings.append(f"Bỏ qua {root}: không phải thư mục thật")
        return [], warnings

    found: list[JunkFile] = []

    def on_error(err: OSError) -> None:
        warnings.append(f"{err.filename}: {err.strerror or err}")

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=on_error):
        current = Path(dirpath)
        kept: list[str] = []
        for name in dirnames:
            child = current / name
            if name.casefold() in PROTECTED_DIR_NAMES or child.is_symlink():
                continue
            if not contained(child, root):
                continue
            kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            item = _consider_file(current / name, target, now)
            if item is not None:
                found.append(item)
    return found, warnings


def apply_plan(plan: CleanPlan) -> ApplyResult:
    result = ApplyResult()
    delete_roots: dict[Path, JunkFile] = {}
    for item in plan.items:
        reason = _reject_apply(item, home=plan.home, project_root=plan.project_root)
        if reason is not None:
            result.errors.append(f"{item.path}: {reason}")
            continue
        try:
            if item.action == "delete":
                before = item.path.stat().st_size
                item.path.unlink()
                result.deleted_files += 1
                result.bytes_freed += before
                delete_roots[item.root] = item
            elif item.action == "trim":
                if item.trim_keep_bytes < 1:
                    result.errors.append(f"{item.path}: không có đoạn log để giữ")
                    continue
                freed = trim_tail(item.path, item.trim_keep_bytes)
                if freed > 0:
                    result.trimmed_files += 1
                    result.bytes_freed += freed
            else:
                unexpected: Action = item.action
                result.errors.append(f"{item.path}: hành động không hỗ trợ ({unexpected})")
        except OSError as exc:
            result.errors.append(f"{item.path}: {exc.strerror or exc}")
    for root, sample in delete_roots.items():
        if root_is_safe(root, home=plan.home, project_root=plan.project_root):
            result.removed_dirs += remove_empty_dirs(root, only_owned=sample.only_owned, owner_uid=sample.owner_uid)
    return result


def trim_tail(path: Path, keep_bytes: int) -> int:
    """Giữ phần cuối file. Dùng cho log đang mở: cùng inode, poller vẫn ghi tiếp được."""
    if keep_bytes < 1:
        raise ValueError("keep_bytes phải lớn hơn 0")
    before = path.stat().st_size
    if before <= keep_bytes:
        return 0
    with path.open("rb+") as handle:
        handle.seek(before - keep_bytes)
        skipped = handle.readline()
        if handle.tell() >= before:
            data = skipped[-keep_bytes:]
        else:
            data = handle.read()
        if not data:
            handle.seek(max(0, before - keep_bytes))
            data = handle.read()
        handle.seek(0)
        handle.write(data)
        handle.truncate()
    after = path.stat().st_size
    return max(0, before - after)


def remove_empty_dirs(root: Path, *, only_owned: bool, owner_uid: int | None = None) -> int:
    if not root_is_safe(root):
        return 0
    removed = 0
    for dirpath, _dirnames, _filenames in os.walk(root, topdown=False, followlinks=False):
        current = Path(dirpath)
        try:
            if current.resolve() == root.resolve():
                continue
        except OSError:
            continue
        if current.is_symlink() or current.name.casefold() in PROTECTED_DIR_NAMES:
            continue
        if not contained(current, root):
            continue
        try:
            st = current.lstat()
        except OSError:
            continue
        if not stat.S_ISDIR(st.st_mode):
            continue
        if only_owned and not _owned_by_me(st, owner_uid):
            continue
        try:
            current.rmdir()
        except OSError:
            continue
        removed += 1
    return removed


def run_clean(
    *,
    home: Path | None = None,
    project_root: Path | None = None,
    temp_dir: Path | None = None,
    apply: bool = False,
    min_temp_hours: int = 24,
    log_keep_days: int = 7,
    cache_min_hours: int = 1,
    now: datetime | None = None,
    platform: str | None = None,
    include_system_locations: bool = True,
    log_trim_bytes: int = LOG_TRIM_BYTES,
    log_tail_bytes: int = LOG_TAIL_BYTES,
) -> CleanReport:
    home_path = (home or Path.home()).expanduser()
    project = project_root or ROOT
    temp = temp_dir or system_temp_dir()
    targets = default_targets(
        home=home_path,
        project_root=project,
        temp_dir=temp,
        platform=platform,
        min_temp_hours=min_temp_hours,
        log_keep_days=log_keep_days,
        cache_min_hours=cache_min_hours,
        include_system_locations=include_system_locations,
        log_trim_bytes=log_trim_bytes,
        log_tail_bytes=log_tail_bytes,
    )
    plan = build_plan(targets, now=now, home=home_path, project_root=project)
    disk = select_disk([project, home_path, temp])
    applied = apply_plan(plan) if apply else None
    return CleanReport(plan=plan, disk=disk, applied=applied)


def summarize(plan: CleanPlan) -> list[TargetSummary]:
    grouped: dict[str, list[JunkFile]] = {}
    for item in plan.items:
        grouped.setdefault(item.target_id, []).append(item)
    rows: list[TargetSummary] = []
    for target_id, group in grouped.items():
        rows.append(
            TargetSummary(
                id=target_id,
                title=group[0].title,
                files=len(group),
                bytes=sum(reclaimable(item) for item in group),
            )
        )
    rows.sort(key=lambda row: (-row.bytes, row.title))
    return rows


def report_dict(report: CleanReport) -> dict[str, object]:
    disk = report.disk
    applied = report.applied
    return {
        "disk": None
        if disk is None
        else {
            "path": str(disk.path),
            "total": disk.total,
            "free": disk.free,
            "free_ratio": round(disk.free_ratio, 4),
            "level": disk.level,
        },
        "advice": report.advice,
        "bytes": report.plan.reclaimable_bytes(),
        "files": len(report.plan.items),
        "targets": [
            {"id": row.id, "title": row.title, "files": row.files, "bytes": row.bytes}
            for row in summarize(report.plan)
        ],
        "warnings": list(report.plan.warnings),
        "applied": applied is not None,
        "deleted_files": 0 if applied is None else applied.deleted_files,
        "trimmed_files": 0 if applied is None else applied.trimmed_files,
        "removed_dirs": 0 if applied is None else applied.removed_dirs,
        "bytes_freed": 0 if applied is None else applied.bytes_freed,
        "errors": [] if applied is None else list(applied.errors),
    }


def reclaimable(item: JunkFile) -> int:
    action = item.action
    if action == "delete":
        return item.size
    if action == "trim":
        return max(0, item.size - item.trim_keep_bytes)
    unexpected: Action = action
    raise RuntimeError(f"hành động không hỗ trợ: {unexpected}")


def contained(path: Path, root: Path) -> bool:
    """File phải nằm trong root sau khi giải symlink. Symlink trỏ ra ngoài bị loại."""
    try:
        root_resolved = root.resolve()
        resolved = path.resolve()
    except OSError:
        return False
    if resolved == root_resolved:
        return False
    try:
        resolved.relative_to(root_resolved)
    except ValueError:
        return False
    return True


def _temp_only_owned(temp: Path, home: Path, system: str) -> bool:
    """Temp nằm ngoài home (kể cả /tmp) có thể chứa file của user khác."""
    if system != "posix":
        return False
    if _is_shared_temp(temp):
        return True
    try:
        temp.resolve().relative_to(home.resolve())
    except (OSError, ValueError):
        return True
    return False


def _is_shared_temp(path: Path) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    return resolved.as_posix().rstrip("/") in {"/tmp", "/var/tmp"}


def _generic_name_has_parent(resolved: Path) -> bool:
    name = resolved.name.casefold()
    parent = resolved.parent.name.casefold()
    if name in {"files", "info"}:
        return parent == "trash"
    if name == "reports":
        return parent == "crashpad"
    return True


def _project_dir_allowed(resolved: Path, project_root: Path) -> bool:
    try:
        rel = resolved.relative_to(project_root.resolve())
    except (OSError, ValueError):
        return True
    if not rel.parts:
        return False
    return rel.parts[0].casefold() in ALLOWED_PROJECT_DIRS


def _add_if_dir(add, folder: Path, title: str, min_age: timedelta) -> None:
    if not folder.is_dir() or folder.is_symlink():
        return
    add(
        JunkTarget(
            id=f"dir:{folder.as_posix()}",
            title=title,
            root=folder,
            min_age=min_age,
            mode="delete",
        )
    )


def _add_browser_caches(add, base: Path, browser: str, title: str, min_age: timedelta) -> None:
    if not base.is_dir() or base.is_symlink():
        return
    skip = {rel.split("/", 1)[0].casefold() for rel in _BROWSER_TOP_LEVEL}
    try:
        children = list(base.iterdir())
    except OSError:
        return
    for child in children:
        if not child.is_dir() or child.is_symlink():
            continue
        if child.name.casefold() in skip:
            continue
        for rel in _BROWSER_CACHE_RELS:
            cache_root = child / rel
            if cache_root.is_dir() and not cache_root.is_symlink():
                add(
                    JunkTarget(
                        id=f"{browser}:{child.name}:{rel}",
                        title=f"{title} — {child.name} / {rel}",
                        root=cache_root,
                        min_age=min_age,
                        mode="delete",
                    )
                )
    for rel in _BROWSER_TOP_LEVEL:
        cache_root = base / rel
        if cache_root.is_dir() and not cache_root.is_symlink():
            add(
                JunkTarget(
                    id=f"{browser}:top:{rel}",
                    title=f"{title} — {rel}",
                    root=cache_root,
                    min_age=min_age,
                    mode="delete",
                )
            )


def _add_firefox_caches(add, base: Path, browser: str, title: str, min_age: timedelta) -> None:
    if not base.is_dir() or base.is_symlink():
        return
    try:
        children = list(base.iterdir())
    except OSError:
        return
    for child in children:
        if not child.is_dir() or child.is_symlink():
            continue
        for rel in _FIREFOX_CACHE_RELS:
            cache_root = child / rel
            if cache_root.is_dir() and not cache_root.is_symlink():
                add(
                    JunkTarget(
                        id=f"{browser}:{child.name}:{rel}",
                        title=f"{title} — {child.name} / {rel}",
                        root=cache_root,
                        min_age=min_age,
                        mode="delete",
                    )
                )


def _consider_file(path: Path, target: JunkTarget, now: datetime) -> JunkFile | None:
    if path.is_symlink():
        return None
    try:
        st = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    if target.only_owned and not _owned_by_me(st, target.owner_uid):
        return None
    if not contained(path, target.root):
        return None
    if _is_protected_file(path) or _has_protected_component(path, target.root):
        return None
    mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
    age = now - mtime
    mode = target.mode
    if mode == "logs":
        if not _is_log_name(path.name):
            return None
        oversized = target.trim_bytes > 0 and st.st_size > target.trim_bytes
        if path.name.casefold() in ACTIVE_LOG_NAMES:
            if oversized:
                return _file(path, target, st.st_size, "trim", target.tail_bytes)
            return None
        if age >= target.min_age:
            return _file(path, target, st.st_size, "delete", 0)
        if oversized:
            return _file(path, target, st.st_size, "trim", target.tail_bytes)
        return None
    if mode == "delete":
        if _skip_runtime_name(path.name) or age < target.min_age:
            return None
        return _file(path, target, st.st_size, "delete", 0)
    unexpected: Mode = mode
    raise RuntimeError(f"chế độ không hỗ trợ: {unexpected}")


def _file(path: Path, target: JunkTarget, size: int, action: Action, keep: int) -> JunkFile:
    return JunkFile(
        target_id=target.id,
        title=target.title,
        root=target.root,
        path=path,
        size=size,
        action=action,
        trim_keep_bytes=keep,
        only_owned=target.only_owned,
        owner_uid=target.owner_uid,
    )


def _reject_apply(item: JunkFile, *, home: Path | None, project_root: Path | None) -> str | None:
    if not root_is_safe(item.root, home=home, project_root=project_root):
        return "thư mục không an toàn"
    if not contained(item.path, item.root):
        return "file nằm ngoài thư mục rác"
    if item.path.is_symlink():
        return "bỏ qua symlink"
    if _is_protected_file(item.path) or _has_protected_component(item.path, item.root):
        return "file được bảo vệ"
    try:
        st = item.path.lstat()
    except OSError as exc:
        return exc.strerror or str(exc)
    if not stat.S_ISREG(st.st_mode):
        return "không phải file thường"
    if item.only_owned and not _owned_by_me(st, item.owner_uid):
        return "không phải file của user này"
    return None


def _is_protected_file(path: Path) -> bool:
    if path.name.casefold() in PROTECTED_FILE_NAMES:
        return True
    return path.suffix.casefold() in PROTECTED_SUFFIXES


def _has_protected_component(path: Path, root: Path) -> bool:
    try:
        rel = path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return True
    return any(part.casefold() in PROTECTED_DIR_NAMES for part in rel.parts)


def _is_log_name(name: str) -> bool:
    lower = name.casefold()
    if lower.endswith(".pid"):
        return False
    return lower.endswith((".log", ".out", ".old")) or ".log." in lower


def _skip_runtime_name(name: str) -> bool:
    lower = name.casefold()
    return lower.endswith((".pid", ".lock", ".sock", ".swp", ".swo"))


def _owned_by_me(st: os.stat_result, owner_uid: int | None) -> bool:
    if owner_uid is not None:
        return st.st_uid == owner_uid
    getuid = getattr(os, "getuid", None)
    if getuid is None:
        return True
    return st.st_uid == getuid()


def _dedupe(items: list[JunkFile]) -> list[JunkFile]:
    seen: set[str] = set()
    unique: list[JunkFile] = []
    for item in sorted(items, key=lambda row: str(row.path)):
        try:
            key = str(item.path.resolve())
        except OSError:
            key = str(item.path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique
