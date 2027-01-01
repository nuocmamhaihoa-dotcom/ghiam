"""Dọn rác an toàn để PC chạy poller đỡ đầy ổ và đỡ đơ.

Chỉ xoá trong các thư mục rác đã biết: file tạm cũ, cache trình duyệt,
thùng rác, báo cáo lỗi, log poller nằm im hoặc log đang phình. Không nhận
đường dẫn tuỳ ý từ người dùng. Luật thêm chỉ được siết (bỏ nhóm, tăng tuổi,
thêm loại trừ), không được mở thêm chỗ xoá.

Không đụng cookie, mật khẩu, database, .env, URL, proxy, mã nguồn,
thư mục hệ thống, hay bộ cài Playwright (cài lại trình duyệt rất nặng).
File xoá được chuyển vào data/clean-quarantine để hoàn tác, trừ khi ổ đã
nguy kịch và file đó tạo lại được.
"""

from __future__ import annotations

import errno
import hashlib
import heapq
import json
import os
import shutil
import stat
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Literal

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
        "dawncache",
        "dawngraphitecache",
        "dawnwebgpucache",
        "graphitedawncache",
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
        ".sqlite-journal",
        ".sqlite3",
        ".sqlite3-journal",
        ".db-journal",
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
    "DawnCache",
    "DawnGraphiteCache",
    "DawnWebGPUCache",
    "GraphiteDawnCache",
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

# Nhóm người vận hành tick được. Mô tả là hợp đồng: không nhóm nào đụng cookie hay DB.
CATEGORIES: dict[str, str] = {
    "temp": "File tạm cũ của user và /var/tmp. Trên /tmp chỉ đụng file của đúng user này.",
    "browser-cache": "Cache, code cache, GPU cache và crashpad. Cookie, mật khẩu, lịch sử và hồ sơ được giữ.",
    "crash": "Dump và báo cáo lỗi Windows đã cũ. Windows tạo lại khi ứng dụng hỏng.",
    "package-cache": "Gói đã tải (pip, Delivery Optimization). Không gỡ phần mềm đang cài.",
    "trash": "Thùng rác của user. Tuổi tính theo ngày bỏ vào thùng, không theo ngày sửa nội dung.",
    "logs": "Log poller đã xoay. Log đang mở chỉ bị cắt đuôi tại chỗ, không xoá, để process còn ghi tiếp.",
    "reports": "Báo cáo Playwright và kết quả test cũ. Lần chạy sau tạo lại.",
    "thumbnails": "Ảnh thu nhỏ. Ứng dụng vẽ lại khi mở thư mục.",
}

# Tuổi tối thiểu khi luật lưu trên đĩa muốn siết. Lệnh một lần vẫn dùng cờ CLI.
CATEGORY_FLOOR_HOURS: dict[str, int] = {
    "temp": 24,
    "browser-cache": 1,
    "crash": 24,
    "package-cache": 24,
    "trash": 24,
    "logs": 24 * 7,
    "reports": 24,
    "thumbnails": 1,
}

_QUARANTINE_MARGIN = 64 * 1024 * 1024
_LARGEST_WALK_CAP = 100_000
_LOCKED_ERRNOS = frozenset({errno.EACCES, errno.EPERM, errno.EBUSY, errno.ETXTBSY, errno.EAGAIN})
_BUSY_ERRNOS = frozenset({errno.EBUSY, errno.ETXTBSY})
_MAX_RETENTION_DAYS = 3650
_MAX_AGE_HOURS = 24 * _MAX_RETENTION_DAYS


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
    category: str = "temp"
    description: str = ""
    regenerable: bool = True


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
    category: str = "temp"
    regenerable: bool = True


@dataclass(frozen=True)
class Exclusions:
    """Loại trừ chỉ thu hẹp. Không có chiều thêm đường dẫn được xoá."""

    prefixes: tuple[Path, ...] = ()
    names: frozenset[str] = field(default_factory=frozenset)
    suffixes: frozenset[str] = field(default_factory=frozenset)

    def hit(self, path: Path) -> bool:
        if path.name.casefold() in self.names:
            return True
        suffix = path.suffix.casefold()
        if suffix and suffix in self.suffixes:
            return True
        try:
            resolved = path.resolve()
        except OSError:
            return True
        for prefix in self.prefixes:
            try:
                root = prefix.resolve()
            except OSError:
                continue
            if resolved == root or _is_under(resolved, root):
                return True
        return False


@dataclass
class CleanPlan:
    items: list[JunkFile] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    home: Path | None = None
    project_root: Path | None = None
    exclusions: Exclusions = field(default_factory=Exclusions)
    excluded_files: int = 0

    def reclaimable_bytes(self) -> int:
        return sum(reclaimable(item) for item in self.items)


@dataclass(frozen=True)
class TargetSummary:
    id: str
    title: str
    files: int
    bytes: int
    category: str = ""
    description: str = ""


@dataclass(frozen=True)
class LargeFile:
    path: Path
    size: int
    disposition: str
    note: str
    age_days: int | None = None


@dataclass(frozen=True)
class CategoryChoice:
    """Một nhóm trên bảng chọn. Tắt thì không vào kế hoạch xoá."""

    category: str
    description: str
    enabled: bool
    reason: str
    files: int
    bytes: int


@dataclass(frozen=True)
class QuarantineRecord:
    id: str
    original: Path
    root: Path
    size: int
    quarantined_at: datetime
    category: str
    target_id: str


@dataclass
class RestoreResult:
    restored: int = 0
    bytes_restored: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class ApplyResult:
    deleted_files: int = 0
    trimmed_files: int = 0
    quarantined_files: int = 0
    removed_dirs: int = 0
    purged_files: int = 0
    bytes_freed: int = 0
    bytes_quarantined: int = 0
    bytes_purged: int = 0
    skipped_locked: list[str] = field(default_factory=list)
    skipped_excluded: list[str] = field(default_factory=list)
    skipped_protected: list[str] = field(default_factory=list)
    skipped_space: list[str] = field(default_factory=list)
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
    skipped_reason: str | None = None
    largest: list[LargeFile] = field(default_factory=list)
    categories: list[CategoryChoice] = field(default_factory=list)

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


def _device_id(path: Path) -> int | None:
    """Số thiết bị của đúng phân vùng. Trên Linux anchor của mọi đường dẫn đều là `/`."""
    try:
        return path.stat().st_dev
    except OSError:
        return None


def select_disk(paths: list[Path]) -> DiskStatus | None:
    """Chọn ổ đang chật nhất trong các đường dẫn còn đọc được."""
    best: DiskStatus | None = None
    seen: set[int | str] = set()
    for raw in paths:
        probe = raw if raw.exists() else raw.parent
        if not probe.exists():
            continue
        device = _device_id(probe)
        if device is None:
            try:
                key: int | str = "anchor:" + probe.resolve().anchor
            except OSError:
                continue
        else:
            key = device
        if key in seen:
            continue
        seen.add(key)
        try:
            status = disk_status(probe)
        except OSError:
            continue
        if best is None or (status.free_ratio, status.free) < (best.free_ratio, best.free):
            best = status
    return best


def bound_retention_days(days: int) -> int:
    """Kho cách ly không dưới 3 ngày và không vượt quá 10 năm."""
    if days < 3:
        return 3
    if days > _MAX_RETENTION_DAYS:
        return _MAX_RETENTION_DAYS
    return days


def _bound_hours(hours: int, floor: int) -> int:
    chosen = hours if hours > floor else floor
    if chosen > _MAX_AGE_HOURS:
        return _MAX_AGE_HOURS
    return chosen


def _default_temp_dir() -> Path:
    if os.name == "nt":
        return Path.home() / "AppData" / "Local" / "Temp"
    return Path("/tmp")


def _accepted_temp(path: Path) -> bool:
    """TEMP/TMP/TMPDIR chỉ được là thư mục tạm thật, không phải cả cây cache."""
    try:
        resolved = path.resolve()
    except OSError:
        return False
    if os.name == "nt":
        expected = _default_temp_dir()
        try:
            expected_resolved = expected.resolve()
        except OSError:
            return False
        return resolved == expected_resolved or _is_under(resolved, expected_resolved)
    folded = resolved.as_posix().rstrip("/")
    if folded in {"/tmp", "/var/tmp"}:
        return True
    for root in (Path("/tmp"), Path("/var/tmp")):
        try:
            root_resolved = root.resolve()
        except OSError:
            continue
        if resolved == root_resolved or _is_under(resolved, root_resolved):
            return True
    try:
        relative = resolved.relative_to(Path.home().resolve())
    except (OSError, ValueError):
        return False
    if not relative.parts:
        return False
    if relative.parts[0].casefold() in {".cache", ".config", ".local", ".ssh", ".gnupg", ".var", "snap"}:
        return False
    return resolved.name.casefold() in {"tmp", "temp"}


def system_temp_dir() -> Path:
    for key in ("TEMP", "TMP", "TMPDIR"):
        raw = os.environ.get(key, "").strip()
        if not raw:
            continue
        candidate = Path(raw)
        if _accepted_temp(candidate):
            return candidate
    return _default_temp_dir()


def _effective_uid(running_uid: int | None) -> int | None:
    if running_uid is not None:
        return running_uid
    getuid = getattr(os, "getuid", None)
    if getuid is None:
        return None
    return int(getuid())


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
    running_uid: int | None = None,
) -> list[JunkTarget]:
    system = platform if platform is not None else os.name
    if system not in {"nt", "posix"}:
        raise ValueError(f"platform không hỗ trợ: {system}")
    temp_age = timedelta(hours=_bound_hours(min_temp_hours, CATEGORY_FLOOR_HOURS["temp"]))
    cache_age = timedelta(hours=_bound_hours(cache_min_hours, CATEGORY_FLOOR_HOURS["browser-cache"]))
    log_age = timedelta(days=min(3650, max(7, int(log_keep_days))))
    week = timedelta(days=7)
    uid = _effective_uid(running_uid)
    targets: list[JunkTarget] = []

    def add(target: JunkTarget) -> None:
        if target.category not in CATEGORIES:
            raise RuntimeError(f"nhóm không có trong danh mục: {target.category}")
        targets.append(replace(target, description=CATEGORIES[target.category]))

    temp = temp_dir or system_temp_dir()
    # Root sở hữu cả bộ cài và file dịch vụ. Uid 0 không phải ranh giới an toàn trên /tmp.
    skip_shared = uid == 0
    if not (skip_shared and _is_shared_temp(temp)):
        add(
            JunkTarget(
                id="user-temp",
                title="File tạm của user",
                root=temp,
                min_age=temp_age,
                mode="delete",
                only_owned=_temp_only_owned(temp, home, system),
                category="temp",
            )
        )
    if system == "posix" and include_system_locations and not skip_shared:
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
                    category="temp",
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
        _add_browser_caches(add, local / "Opera Software" / "Opera Stable", "opera", "Opera", cache_age)
        _add_browser_caches(add, local / "Vivaldi" / "User Data", "vivaldi", "Vivaldi", cache_age)
        _add_firefox_caches(
            add,
            roaming / "Mozilla" / "Firefox" / "Profiles",
            "firefox",
            "Firefox",
            cache_age,
        )
        for title, folder, age, category in (
            ("Dump lỗi ứng dụng", local / "CrashDumps", temp_age, "crash"),
            ("Báo cáo lỗi Windows", local / "Microsoft" / "Windows" / "WER" / "ReportArchive", temp_age, "crash"),
            ("Hàng đợi báo cáo lỗi Windows", local / "Microsoft" / "Windows" / "WER" / "ReportQueue", temp_age, "crash"),
            ("Cache Internet Explorer", local / "Microsoft" / "Windows" / "INetCache", cache_age, "browser-cache"),
            (
                "Cache tải Windows",
                local / "Microsoft" / "Windows" / "DeliveryOptimization" / "Cache",
                temp_age,
                "package-cache",
            ),
            ("Cache pip", local / "pip" / "Cache", week, "package-cache"),
        ):
            _add_if_dir(add, folder, title, age, category)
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
        _add_browser_caches(add, home / ".cache" / "opera", "opera", "Opera", cache_age)
        _add_browser_caches(add, home / ".config" / "opera", "opera-config", "Opera", cache_age)
        _add_browser_caches(add, home / ".cache" / "vivaldi", "vivaldi", "Vivaldi", cache_age)
        _add_browser_caches(add, home / ".config" / "vivaldi", "vivaldi-config", "Vivaldi", cache_age)
        _add_browser_caches(
            add,
            home / ".var" / "app" / "com.google.Chrome" / "cache" / "google-chrome",
            "chrome-flatpak",
            "Chrome",
            cache_age,
        )
        _add_browser_caches(
            add,
            home / ".var" / "app" / "com.google.Chrome" / "config" / "google-chrome",
            "chrome-flatpak-config",
            "Chrome",
            cache_age,
        )
        _add_browser_caches(
            add,
            home / ".var" / "app" / "org.chromium.Chromium" / "cache" / "chromium",
            "chromium-flatpak",
            "Chromium",
            cache_age,
        )
        _add_browser_caches(
            add,
            home / "snap" / "chromium" / "common" / ".cache" / "chromium",
            "chromium-snap",
            "Chromium",
            cache_age,
        )
        _add_firefox_caches(add, home / ".cache" / "mozilla" / "firefox", "firefox", "Firefox", cache_age)
        _add_if_dir(add, home / ".cache" / "thumbnails", "Ảnh thu nhỏ", cache_age, "thumbnails")
        _add_if_dir(add, home / ".cache" / "pip", "Cache pip", week, "package-cache")
        for name, title in (("files", "Thùng rác"), ("info", "Mô tả thùng rác")):
            _add_if_dir(
                add,
                home / ".local" / "share" / "Trash" / name,
                title,
                temp_age,
                "trash",
                regenerable=False,
            )

    add(
        JunkTarget(
            id="project-logs",
            title="Log poller",
            root=project_root / "logs",
            min_age=log_age,
            mode="logs",
            trim_bytes=max(0, log_trim_bytes),
            tail_bytes=max(1, log_tail_bytes),
            category="logs",
            regenerable=False,
        )
    )
    day = timedelta(days=1)
    for folder, title in (
        (project_root / "playwright-report", "Báo cáo Playwright"),
        (project_root / "test-results", "Kết quả test cũ"),
    ):
        if folder.is_dir():
            add(
                JunkTarget(
                    id=folder.name,
                    title=title,
                    root=folder,
                    min_age=day,
                    mode="delete",
                    category="reports",
                )
            )
    return targets


def build_plan(
    targets: list[JunkTarget],
    *,
    now: datetime | None = None,
    home: Path | None = None,
    project_root: Path | None = None,
    exclusions: Exclusions | None = None,
) -> CleanPlan:
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    rules = exclusions or Exclusions()
    items: list[JunkFile] = []
    warnings: list[str] = []
    excluded = 0
    for target in targets:
        found, notes, skipped = scan_target(
            target,
            moment,
            home=home,
            project_root=project_root,
            exclusions=rules,
        )
        items.extend(found)
        warnings.extend(notes)
        excluded += skipped
    return CleanPlan(
        items=_dedupe(items),
        warnings=warnings,
        home=home,
        project_root=project_root,
        exclusions=rules,
        excluded_files=excluded,
    )


def scan_target(
    target: JunkTarget,
    now: datetime,
    *,
    home: Path | None = None,
    project_root: Path | None = None,
    exclusions: Exclusions | None = None,
) -> tuple[list[JunkFile], list[str], int]:
    warnings: list[str] = []
    root = target.root
    if not root_is_safe(root, home=home, project_root=project_root):
        warnings.append(f"Bỏ qua {root}: không phải thư mục rác an toàn")
        return [], warnings, 0
    if not root.exists():
        return [], warnings, 0
    if root.is_symlink() or not root.is_dir():
        warnings.append(f"Bỏ qua {root}: không phải thư mục thật")
        return [], warnings, 0

    found: list[JunkFile] = []
    excluded = 0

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
            item, was_excluded = _consider_file(current / name, target, now, exclusions, notes=warnings)
            if was_excluded:
                excluded += 1
            if item is not None:
                found.append(item)
    return found, warnings, excluded


def apply_plan(
    plan: CleanPlan,
    *,
    quarantine_dir: Path | None = None,
    project_root: Path | None = None,
    disk_level: DiskLevel | None = None,
    retention_days: int = 3,
    now: datetime | None = None,
) -> ApplyResult:
    """Xoá, cắt log, hoặc chuyển vào kho cách ly.

    Kho cách ly chỉ được là `<project>/data/clean-quarantine`. Đường dẫn khác
    làm cả lần dọn dừng, không xoá gì. Ổ mức critical thì file tạo lại được
    bị xoá hẳn để lấy chỗ ngay; log thì vẫn cách ly, và được giữ nguyên nếu
    không đủ chỗ để giữ bản sao.
    """
    result = ApplyResult()
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    project = project_root or plan.project_root
    use_quarantine = False
    if quarantine_dir is not None:
        if project is None or not quarantine_dir_is_safe(quarantine_dir, project):
            result.errors.append("Thư mục cách ly không an toàn. Không xoá và không chuyển file.")
            return result
        try:
            quarantine_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            result.errors.append(f"{quarantine_dir}: {exc.strerror or exc}")
            return result
        use_quarantine = True
        purged, purged_bytes = purge_quarantine(
            quarantine_dir,
            project_root=project,
            now=moment,
            retention_days=retention_days,
        )
        result.purged_files = purged
        result.bytes_purged = purged_bytes
        result.bytes_freed += purged_bytes

    delete_roots: dict[Path, JunkFile] = {}
    for item in plan.items:
        if plan.exclusions.hit(item.path):
            result.skipped_excluded.append(f"{item.path}: nằm trong danh sách loại trừ")
            continue
        reason = _reject_apply(item, home=plan.home, project_root=plan.project_root)
        if reason is not None:
            _record_reject(result, item.path, reason)
            continue
        try:
            if item.action == "trim":
                if item.trim_keep_bytes < 1:
                    result.errors.append(f"{item.path}: không có đoạn log để giữ")
                    continue
                freed = trim_tail(item.path, item.trim_keep_bytes)
                if freed > 0:
                    result.trimmed_files += 1
                    result.bytes_freed += freed
            elif item.action == "delete":
                handled = _delete_or_quarantine(
                    item,
                    result,
                    quarantine_dir=quarantine_dir if use_quarantine else None,
                    project_root=project,
                    disk_level=disk_level,
                    now=moment,
                )
                if handled:
                    delete_roots[item.root] = item
            else:
                unexpected: Action = item.action
                result.errors.append(f"{item.path}: hành động không hỗ trợ ({unexpected})")
        except OSError as exc:
            _record_oserror(result, item.path, exc)
    for root, sample in delete_roots.items():
        if root_is_safe(root, home=plan.home, project_root=plan.project_root):
            result.removed_dirs += remove_empty_dirs(
                root,
                only_owned=sample.only_owned,
                owner_uid=sample.owner_uid,
            )
    return result


def _fsync_file(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _trim_paths(path: Path) -> tuple[Path, Path]:
    recovery = path.with_name(path.name + ".trim-new")
    meta = path.with_name(path.name + ".trim-state")
    if recovery.parent != path.parent or meta.parent != path.parent:
        raise OSError("file phục hồi log nằm ngoài thư mục log")
    return recovery, meta


def _finish_interrupted_trim(path: Path) -> None:
    """Nếu lần cắt trước dừng giữa chừng thì hoàn tất từ bản đã fsync, cùng inode."""
    recovery, meta = _trim_paths(path)
    if meta.is_symlink():
        return
    if not meta.is_file():
        if recovery.is_file() and not recovery.is_symlink():
            recovery.unlink(missing_ok=True)
        return
    stage = ""
    try:
        stage = meta.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return
    if stage != "writing" or recovery.is_symlink() or not recovery.is_file():
        meta.unlink(missing_ok=True)
        return
    data = recovery.read_bytes()
    with path.open("rb+") as handle:
        handle.seek(0)
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
        handle.truncate(len(data))
        handle.flush()
        os.fsync(handle.fileno())
    recovery.unlink(missing_ok=True)
    meta.unlink(missing_ok=True)


def trim_tail(path: Path, keep_bytes: int) -> int:
    """Giữ phần cuối file trên cùng inode. Bản đuôi được fsync trước khi ghi đè."""
    if keep_bytes < 1:
        raise ValueError("keep_bytes phải lớn hơn 0")
    if path.is_symlink():
        raise OSError("không cắt symlink")
    _finish_interrupted_trim(path)
    before = path.stat().st_size
    if before <= keep_bytes:
        return 0
    with path.open("rb") as handle:
        handle.seek(before - keep_bytes)
        data = handle.read(keep_bytes)
    if len(data) > keep_bytes:
        data = data[-keep_bytes:]
    newline = data.find(b"\n")
    if 0 <= newline < len(data) - 1:
        data = data[newline + 1 :]
    if not data:
        return 0
    recovery, meta = _trim_paths(path)
    if recovery.is_symlink() or meta.is_symlink():
        raise OSError("file phục hồi log là symlink")
    recovery.write_bytes(data)
    _fsync_file(recovery)
    meta.write_text("writing\n", encoding="utf-8")
    _fsync_file(meta)
    with path.open("rb+") as handle:
        handle.seek(0)
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
        handle.truncate(len(data))
        handle.flush()
        os.fsync(handle.fileno())
    recovery.unlink(missing_ok=True)
    meta.unlink(missing_ok=True)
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
    when_low: bool = False,
    only: set[str] | None = None,
    skip: set[str] | None = None,
    extra_excludes: tuple[str, ...] = (),
    exclude_file: Path | None = None,
    disabled_categories: set[str] | None = None,
    min_age_hours: dict[str, int] | None = None,
    top: int = 10,
    quarantine: bool = True,
    retention_days: int = 3,
    disk_override: DiskStatus | None = None,
    running_uid: int | None = None,
) -> CleanReport:
    home_path = (home or Path.home()).expanduser()
    project = project_root or ROOT
    temp = temp_dir or system_temp_dir()
    exclusions, exclude_notes = _collect_exclusions(
        project,
        extra_excludes=extra_excludes,
        exclude_file=exclude_file,
    )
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
        running_uid=running_uid,
    )
    targets = apply_age_floors(targets, min_age_hours or {})
    installed = list(targets)
    targets = drop_categories(targets, disabled_categories or set())
    targets = filter_targets(targets, only=only, skip=skip)
    plan = build_plan(
        targets,
        now=now,
        home=home_path,
        project_root=project,
        exclusions=exclusions,
    )
    plan.warnings.extend(exclude_notes)
    if _effective_uid(running_uid) == 0:
        plan.warnings.append(
            "Đang chạy bằng root: không dọn /tmp và /var/tmp, vì file của root gồm cả bộ cài và dữ liệu của dịch vụ."
        )
    unknown_disabled = sorted(
        {item.casefold() for item in (disabled_categories or set())} - set(CATEGORIES)
    )
    if unknown_disabled:
        plan.warnings.append("Bỏ qua nhóm lạ trong luật: " + ", ".join(unknown_disabled))
    disk = disk_override if disk_override is not None else select_disk([project, home_path, temp])
    reason, gate_notes = _gate_plan(plan, when_low=when_low, disk_override=disk_override)
    plan.warnings.extend(gate_notes)
    largest, large_notes = list_largest(
        targets,
        plan,
        kept=[(path, "database của poller — không xoá") for path in owned_database_files(project)],
        limit=top,
    )
    plan.warnings.extend(large_notes)
    choices = category_choices(
        installed,
        plan,
        only=only,
        skip=skip,
        disabled=disabled_categories or set(),
    )
    applied = None
    kept_days = bound_retention_days(retention_days)
    if apply and reason is None:
        qdir = quarantine_dir_for(project) if quarantine else None
        level = None if disk is None else disk.level
        if when_low and disk_override is None:
            applied = _apply_by_volume(
                plan,
                quarantine_dir=qdir,
                project_root=project,
                retention_days=kept_days,
                now=now,
            )
        else:
            applied = apply_plan(
                plan,
                quarantine_dir=qdir,
                project_root=project,
                disk_level=level,
                retention_days=kept_days,
                now=now,
            )
    elif apply and quarantine:
        moment = now or datetime.now(timezone.utc)
        removed, freed = purge_quarantine(
            quarantine_dir_for(project),
            project_root=project,
            now=moment,
            retention_days=kept_days,
        )
        if removed:
            applied = ApplyResult(purged_files=removed, bytes_purged=freed, bytes_freed=freed)
    return CleanReport(
        plan=plan,
        disk=disk,
        applied=applied,
        skipped_reason=reason,
        largest=largest,
        categories=choices,
    )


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
                category=group[0].category,
                description=CATEGORIES.get(group[0].category, ""),
            )
        )
    rows.sort(key=lambda row: (-row.bytes, row.title))
    return rows


def summarize_categories(plan: CleanPlan) -> list[TargetSummary]:
    grouped: dict[str, list[JunkFile]] = {}
    for item in plan.items:
        grouped.setdefault(item.category, []).append(item)
    rows: list[TargetSummary] = []
    for category, group in grouped.items():
        rows.append(
            TargetSummary(
                id=category,
                title=category,
                files=len(group),
                bytes=sum(reclaimable(item) for item in group),
                category=category,
                description=CATEGORIES.get(category, ""),
            )
        )
    rows.sort(key=lambda row: (-row.bytes, row.category))
    return rows


def category_catalog() -> list[tuple[str, str, int]]:
    return [(key, CATEGORIES[key], CATEGORY_FLOOR_HOURS[key]) for key in CATEGORIES]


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
        "skipped_reason": report.skipped_reason,
        "bytes": report.plan.reclaimable_bytes(),
        "files": len(report.plan.items),
        "targets": [
            {
                "id": row.id,
                "title": row.title,
                "category": row.category,
                "description": row.description,
                "files": row.files,
                "bytes": row.bytes,
            }
            for row in summarize(report.plan)
        ],
        "largest": [
            {
                "path": str(item.path),
                "bytes": item.size,
                "disposition": item.disposition,
                "note": item.note,
                "age_days": item.age_days,
            }
            for item in report.largest
        ],
        "excluded_files": report.plan.excluded_files,
        "categories": [
            {
                "category": row.category,
                "enabled": row.enabled,
                "reason": row.reason,
                "files": row.files,
                "bytes": row.bytes,
            }
            for row in report.categories
        ],
        "warnings": list(report.plan.warnings),
        "applied": applied is not None,
        "deleted_files": 0 if applied is None else applied.deleted_files,
        "trimmed_files": 0 if applied is None else applied.trimmed_files,
        "quarantined_files": 0 if applied is None else applied.quarantined_files,
        "removed_dirs": 0 if applied is None else applied.removed_dirs,
        "purged_files": 0 if applied is None else applied.purged_files,
        "bytes_freed": 0 if applied is None else applied.bytes_freed,
        "bytes_quarantined": 0 if applied is None else applied.bytes_quarantined,
        "bytes_purged": 0 if applied is None else applied.bytes_purged,
        "skipped_locked": [] if applied is None else list(applied.skipped_locked),
        "skipped_excluded": [] if applied is None else list(applied.skipped_excluded),
        "skipped_protected": [] if applied is None else list(applied.skipped_protected),
        "skipped_space": [] if applied is None else list(applied.skipped_space),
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


def _add_if_dir(
    add,
    folder: Path,
    title: str,
    min_age: timedelta,
    category: str,
    *,
    regenerable: bool = True,
) -> None:
    if not folder.is_dir() or folder.is_symlink():
        return
    add(
        JunkTarget(
            id=f"dir:{folder.as_posix()}",
            title=title,
            root=folder,
            min_age=min_age,
            mode="delete",
            category=category,
            regenerable=regenerable,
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
                        category="browser-cache",
                    )
                )
    for rel in _BROWSER_CACHE_RELS:
        cache_root = base / rel
        if cache_root.is_dir() and not cache_root.is_symlink():
            add(
                JunkTarget(
                    id=f"{browser}:direct:{rel}",
                    title=f"{title} — {rel}",
                    root=cache_root,
                    min_age=min_age,
                    mode="delete",
                    category="browser-cache",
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
                    category="browser-cache",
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
                        category="browser-cache",
                    )
                )


def _consider_file(
    path: Path,
    target: JunkTarget,
    now: datetime,
    exclusions: Exclusions | None = None,
    notes: list[str] | None = None,
) -> tuple[JunkFile | None, bool]:
    """Trả về file sẽ dọn, và cờ file bị loại trừ dù đủ điều kiện xoá."""
    if path.is_symlink():
        return None, False
    try:
        st = path.lstat()
    except OSError:
        return None, False
    if not stat.S_ISREG(st.st_mode):
        return None, False
    if target.only_owned and not _owned_by_me(st, target.owner_uid):
        return None, False
    if not contained(path, target.root):
        return None, False
    excluded = exclusions is not None and exclusions.hit(path)
    if _is_protected_file(path) or _has_protected_component(path, target.root):
        return None, False
    if target.category == "trash":
        basis = _trash_deleted_at(path, target.root)
        if basis is None:
            return None, False
    else:
        basis = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
    age = now - basis
    mode = target.mode
    if mode == "logs":
        if not _is_log_name(path.name):
            return None, False
        oversized = target.trim_bytes > 0 and st.st_size > target.trim_bytes
        if path.name.casefold() in ACTIVE_LOG_NAMES:
            if oversized and not excluded:
                return _file(path, target, st.st_size, "trim", target.tail_bytes), False
            return None, bool(oversized and excluded)
        if age >= target.min_age:
            if excluded:
                return None, True
            return _file(path, target, st.st_size, "delete", 0), False
        if oversized and not excluded:
            return _file(path, target, st.st_size, "trim", target.tail_bytes), False
        return None, bool(oversized and excluded)
    if mode == "delete":
        if _skip_runtime_name(path.name) or age < target.min_age:
            return None, False
        if excluded:
            return None, True
        if _probe_busy(path):
            if notes is not None:
                notes.append(f"{path}: đang bị khoá, không tính vào dung lượng sẽ giải phóng")
            return None, False
        return _file(path, target, st.st_size, "delete", 0), False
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
        category=target.category,
        regenerable=target.regenerable,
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


def _probe_busy(path: Path) -> bool:
    """Chỉ nhận file đang bị giữ theo kiểu không mở được. Thiếu quyền ghi không tính là khoá."""
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        winerror = getattr(exc, "winerror", None)
        if winerror in {32, 33}:
            return True
        return exc.errno in _BUSY_ERRNOS
    else:
        os.close(fd)
        return False


def _trash_deleted_at(path: Path, root: Path) -> datetime | None:
    """Ngày bỏ vào thùng. Không có ngày thì giữ file, không dùng mtime của nội dung."""
    info: Path | None
    if root.name.casefold() == "files":
        info = root.parent / "info" / f"{path.name}.trashinfo"
    elif root.name.casefold() == "info" and path.name.casefold().endswith(".trashinfo"):
        info = path
    else:
        try:
            return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        except OSError:
            return None
    if info is None or info.is_symlink() or not info.is_file():
        return None
    parsed = _deletion_date(info)
    if parsed is not None:
        return parsed
    try:
        return datetime.fromtimestamp(info.stat().st_mtime, tz=timezone.utc)
    except OSError:
        return None


def _deletion_date(info: Path) -> datetime | None:
    try:
        text = info.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if len(text) > 64 * 1024:
        text = text[: 64 * 1024]
    for line in text.splitlines():
        if not line.startswith("DeletionDate="):
            continue
        raw = line.split("=", 1)[1].strip()
        try:
            naive = datetime.strptime(raw, "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return None
        local = datetime.now().astimezone().tzinfo
        if local is None:
            return naive.replace(tzinfo=timezone.utc)
        return naive.replace(tzinfo=local)
    return None


def _dedupe(items: list[JunkFile]) -> list[JunkFile]:
    seen: set[str] = set()
    unique: list[JunkFile] = []
    for item in sorted(items, key=lambda row: str(row.path)):
        try:
            st = item.path.stat()
            key = f"{st.st_dev}:{st.st_ino}"
        except OSError:
            try:
                key = str(item.path.resolve())
            except OSError:
                key = str(item.path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def filter_targets(
    targets: list[JunkTarget],
    *,
    only: set[str] | None,
    skip: set[str] | None,
) -> list[JunkTarget]:
    only_set = {item.casefold() for item in only} if only else None
    skip_set = {item.casefold() for item in skip} if skip else set()
    unknown = set()
    if only_set is not None:
        unknown |= only_set - set(CATEGORIES)
    unknown |= skip_set - set(CATEGORIES)
    if unknown:
        names = ", ".join(sorted(unknown))
        valid = ", ".join(CATEGORIES)
        raise ValueError(f"Không có nhóm {names}. Nhóm hợp lệ: {valid}")
    chosen: list[JunkTarget] = []
    for target in targets:
        category = target.category.casefold()
        if only_set is not None and category not in only_set:
            continue
        if category in skip_set:
            continue
        chosen.append(target)
    return chosen


def apply_age_floors(targets: list[JunkTarget], hours: dict[str, int]) -> list[JunkTarget]:
    if not hours:
        return list(targets)
    updated: list[JunkTarget] = []
    for target in targets:
        raw = hours.get(target.category)
        if raw is None:
            updated.append(target)
            continue
        floor = CATEGORY_FLOOR_HOURS.get(target.category, 24)
        try:
            chosen = int(raw)
        except (TypeError, ValueError):
            updated.append(target)
            continue
        if chosen < floor:
            chosen = floor
        if chosen > _MAX_AGE_HOURS:
            chosen = _MAX_AGE_HOURS
        updated.append(replace(target, min_age=max(target.min_age, timedelta(hours=chosen))))
    return updated


def drop_categories(targets: list[JunkTarget], disabled: set[str]) -> list[JunkTarget]:
    blocked = {item.casefold() for item in disabled if item.casefold() in CATEGORIES}
    if not blocked:
        return list(targets)
    return [target for target in targets if target.category.casefold() not in blocked]


def parse_excludes(lines: list[str], *, base: Path) -> tuple[Exclusions, list[str]]:
    prefixes: list[Path] = []
    names: list[str] = []
    suffixes: list[str] = []
    warnings: list[str] = []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if len(line) > 4096:
            warnings.append("Bỏ một dòng loại trừ dài hơn 4096 ký tự")
            continue
        if line.startswith("*."):
            suffix = line[1:].casefold()
            if suffix == "." or "/" in suffix or "\\" in suffix:
                warnings.append(f"Bỏ loại trừ không hợp lệ: {line}")
                continue
            suffixes.append(suffix)
            continue
        if line.startswith("*"):
            warnings.append(f"Chỉ nhận dạng *.đuôi, bỏ: {line}")
            continue
        if "/" in line or "\\" in line:
            path = Path(line)
            if not path.is_absolute():
                path = base / path
            prefixes.append(path)
            continue
        if line in {".", ".."}:
            warnings.append(f"Bỏ loại trừ không hợp lệ: {line}")
            continue
        names.append(line.casefold())
    return Exclusions(tuple(prefixes), frozenset(names), frozenset(suffixes)), warnings


def _gate_plan(
    plan: CleanPlan,
    *,
    when_low: bool,
    disk_override: DiskStatus | None,
    level_of: Callable[[Path], DiskLevel | None] | None = None,
) -> tuple[str | None, list[str]]:
    """--when-low chỉ giữ file nằm trên ổ thấp hoặc nguy kịch. Ổ không đọc được thì bỏ file đó."""
    if not when_low:
        return None, []
    kept: list[JunkFile] = []
    notes: list[str] = []
    ok_roots: list[str] = []
    unknown = 0
    levels: dict[str, DiskLevel | None] = {}
    for item in plan.items:
        key = str(item.root)
        if key not in levels:
            if level_of is not None:
                levels[key] = level_of(item.root)
            else:
                levels[key] = _volume_level(item.root, disk_override)
        level = levels[key]
        if level is None:
            unknown += 1
            continue
        if level == "ok":
            if key not in ok_roots:
                ok_roots.append(key)
            continue
        if level == "low" or level == "critical":
            kept.append(item)
            continue
        unexpected: DiskLevel = level
        raise RuntimeError(f"mức ổ đĩa không hỗ trợ: {unexpected}")
    plan.items = kept
    if unknown:
        notes.append(f"Bỏ {unknown} file vì không đọc được ổ của thư mục đó.")
    if ok_roots and kept:
        notes.append("Giữ nguyên file trên ổ còn đủ chỗ: " + ", ".join(ok_roots))
    if kept:
        return None, notes
    if not plan.items and unknown == 0 and not ok_roots:
        overall = None if disk_override is None else disk_override.level
        if overall == "low" or overall == "critical":
            return None, notes
    if unknown and not ok_roots:
        return "Không đọc được ổ đĩa. --when-low không dọn khi không biết chỗ trống.", notes
    return "Ổ còn đủ chỗ. --when-low không dọn.", notes


def _volume_level(path: Path, override: DiskStatus | None) -> DiskLevel | None:
    if override is not None:
        return override.level
    try:
        probe = path if path.exists() else path.parent
        if not probe.exists():
            return None
        return disk_status(probe).level
    except OSError:
        return None


def _apply_by_volume(
    plan: CleanPlan,
    *,
    quarantine_dir: Path | None,
    project_root: Path,
    retention_days: int,
    now: datetime | None,
) -> ApplyResult:
    """Mỗi ổ dùng đúng mức của nó. Ổ nguy kịch không kéo ổ khác xoá hẳn."""
    groups: dict[DiskLevel, list[JunkFile]] = {}
    for item in list(plan.items):
        level = _volume_level(item.root, None)
        if level is None or level == "ok":
            continue
        groups.setdefault(level, []).append(item)
    merged = ApplyResult()
    saved = list(plan.items)
    for level, group in groups.items():
        plan.items = group
        part = apply_plan(
            plan,
            quarantine_dir=quarantine_dir,
            project_root=project_root,
            disk_level=level,
            retention_days=retention_days,
            now=now,
        )
        _merge_apply(merged, part)
    plan.items = saved
    return merged


def _merge_apply(into: ApplyResult, part: ApplyResult) -> None:
    into.deleted_files += part.deleted_files
    into.trimmed_files += part.trimmed_files
    into.quarantined_files += part.quarantined_files
    into.removed_dirs += part.removed_dirs
    into.purged_files += part.purged_files
    into.bytes_freed += part.bytes_freed
    into.bytes_quarantined += part.bytes_quarantined
    into.bytes_purged += part.bytes_purged
    into.skipped_locked.extend(part.skipped_locked)
    into.skipped_excluded.extend(part.skipped_excluded)
    into.skipped_protected.extend(part.skipped_protected)
    into.skipped_space.extend(part.skipped_space)
    into.errors.extend(part.errors)


def category_choices(
    targets: list[JunkTarget],
    plan: CleanPlan,
    *,
    only: set[str] | None,
    skip: set[str] | None,
    disabled: set[str],
) -> list[CategoryChoice]:
    """Bảng nhóm: bật, tắt bởi luật, hoặc nằm ngoài lệnh."""
    present = {target.category.casefold() for target in targets}
    counts: dict[str, tuple[int, int]] = {}
    for item in plan.items:
        files, size = counts.get(item.category, (0, 0))
        counts[item.category] = (files + 1, size + reclaimable(item))
    only_set = {item.casefold() for item in only} if only else None
    skip_set = {item.casefold() for item in skip} if skip else set()
    disabled_set = {item.casefold() for item in disabled}
    rows: list[CategoryChoice] = []
    for key, description in CATEGORIES.items():
        if key in disabled_set:
            enabled, reason = False, "tắt trong data/clean-rules.json"
        elif key in skip_set:
            enabled, reason = False, "bỏ qua bằng --skip"
        elif only_set is not None and key not in only_set:
            enabled, reason = False, "ngoài --only"
        elif key not in present:
            enabled, reason = False, "không có thư mục này trên máy"
        else:
            enabled, reason = True, "bật"
        files, size = counts.get(key, (0, 0))
        rows.append(CategoryChoice(key, description, enabled, reason, files, size))
    return rows


def apply_blocked_reason(*, when_low: bool, disk: DiskStatus | None) -> str | None:
    if not when_low:
        return None
    if disk is None:
        return "Không đọc được ổ đĩa. --when-low không dọn khi không biết chỗ trống."
    level = disk.level
    if level == "ok":
        return "Ổ còn đủ chỗ. --when-low không dọn."
    if level == "low" or level == "critical":
        return None
    unexpected: DiskLevel = level
    raise RuntimeError(f"mức ổ đĩa không hỗ trợ: {unexpected}")


def owned_database_files(project_root: Path) -> list[Path]:
    """Chỉ file SQLite nằm đúng một cấp trong data/ hoặc control_data/."""
    found: list[Path] = []
    try:
        project = project_root.resolve()
    except OSError:
        return []
    for folder in ("data", "control_data"):
        root = project / folder
        if not root.is_dir() or root.is_symlink():
            continue
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for child in children:
            if child.is_symlink() or not child.is_file():
                continue
            if child.suffix.casefold() not in {".db", ".sqlite", ".sqlite3"}:
                continue
            try:
                resolved = child.resolve()
            except OSError:
                continue
            if resolved.parent != root:
                continue
            found.append(resolved)
    return sorted(found)


def list_largest(
    targets: list[JunkTarget],
    plan: CleanPlan,
    *,
    kept: list[tuple[Path, str]] | None = None,
    limit: int = 10,
) -> tuple[list[LargeFile], list[str]]:
    """File lớn nhất trong đúng các gốc rác, cộng database được giữ. Không đi theo symlink."""
    capped = max(0, min(int(limit), 100))
    if capped == 0:
        return [], []
    planned: dict[str, JunkFile] = {}
    for item in plan.items:
        try:
            planned[str(item.path.resolve())] = item
        except OSError:
            continue
    heap: list[tuple[int, str, str, str, int]] = []
    seen: set[str] = set()
    warnings: list[str] = []

    def consider(path: Path, size: int, disposition: str, note: str, age_days: int) -> None:
        if size <= 0:
            return
        try:
            st_id = path.stat()
            identity = f"{st_id.st_dev}:{st_id.st_ino}"
        except OSError:
            return
        if identity in seen:
            return
        seen.add(identity)
        entry = (size, str(path), disposition, note, age_days)
        if len(heap) < capped:
            heapq.heappush(heap, entry)
            return
        if entry[0] > heap[0][0]:
            heapq.heapreplace(heap, entry)

    for target in targets:
        if not root_is_safe(target.root, home=plan.home, project_root=plan.project_root):
            continue
        if not target.root.is_dir() or target.root.is_symlink():
            continue
        walked = 0
        stop = False
        for dirpath, dirnames, filenames in os.walk(target.root, followlinks=False):
            current = Path(dirpath)
            kept_dirs: list[str] = []
            for name in dirnames:
                child = current / name
                if name.casefold() in PROTECTED_DIR_NAMES or child.is_symlink():
                    continue
                if not contained(child, target.root):
                    continue
                kept_dirs.append(name)
            dirnames[:] = kept_dirs
            for name in filenames:
                walked += 1
                if walked > _LARGEST_WALK_CAP:
                    warnings.append(f"Dừng liệt kê file lớn trong {target.root}: quá {_LARGEST_WALK_CAP} file")
                    stop = True
                    break
                path = current / name
                if path.is_symlink():
                    continue
                try:
                    st = path.lstat()
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode) or not contained(path, target.root):
                    continue
                if target.only_owned and not _owned_by_me(st, target.owner_uid):
                    continue
                try:
                    path_key = str(path.resolve())
                except OSError:
                    continue
                age_days = _age_days(st.st_mtime)
                if path_key in planned:
                    consider(path, st.st_size, "sẽ dọn", planned[path_key].title, age_days)
                elif _is_protected_file(path):
                    consider(path, st.st_size, "giữ", "file được bảo vệ", age_days)
                else:
                    consider(path, st.st_size, "để lại", "chưa đủ cũ hoặc không thuộc luật xoá", age_days)
            if stop:
                break
    for path, note in kept or []:
        if path.is_symlink() or not path.is_file():
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        consider(path, st.st_size, "giữ", note, _age_days(st.st_mtime))
    ordered = sorted(heap, key=lambda row: (-row[0], row[1]))
    return [
        LargeFile(path=Path(path), size=size, disposition=disposition, note=note, age_days=age_days)
        for size, path, disposition, note, age_days in ordered
    ], warnings


def _age_days(mtime: float) -> int:
    try:
        moment = datetime.fromtimestamp(mtime, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return 0
    return max(0, (datetime.now(timezone.utc) - moment).days)


def quarantine_dir_for(project_root: Path) -> Path:
    return project_root / "data" / "clean-quarantine"


def quarantine_dir_is_safe(path: Path, project_root: Path) -> bool:
    """Chỉ đúng `<project>/data/clean-quarantine` sau khi giải symlink."""
    try:
        resolved = path.resolve()
        project = project_root.resolve()
        relative = resolved.relative_to(project)
    except (OSError, ValueError):
        return False
    return relative.parts == ("data", "clean-quarantine")


def _collect_exclusions(
    project: Path,
    *,
    extra_excludes: tuple[str, ...],
    exclude_file: Path | None,
) -> tuple[Exclusions, list[str]]:
    notes: list[str] = []
    rules = Exclusions()
    if extra_excludes:
        parsed, warnings = parse_excludes(list(extra_excludes), base=project)
        rules = _merge_exclusions(rules, parsed)
        notes.extend(warnings)
    path = exclude_file if exclude_file is not None else project / "data" / "clean-exclude.txt"
    if path.is_symlink():
        notes.append(f"Bỏ qua {path}: file loại trừ là symlink")
        return rules, notes
    if not path.is_file():
        return rules, notes
    try:
        size = path.stat().st_size
        text = path.read_text(encoding="utf-8", errors="replace") if size <= 64 * 1024 else ""
    except OSError as exc:
        notes.append(f"{path}: {exc.strerror or exc}")
        return rules, notes
    if size > 64 * 1024:
        notes.append(f"Bỏ qua {path}: lớn hơn 64 KB")
        return rules, notes
    lines = text.splitlines()
    parsed, warnings = parse_excludes(lines[:1000], base=project)
    if len(lines) > 1000:
        warnings.append(f"{path}: chỉ đọc 1000 dòng đầu")
    return _merge_exclusions(rules, parsed), notes + warnings


def _merge_exclusions(left: Exclusions, right: Exclusions) -> Exclusions:
    return Exclusions(left.prefixes + right.prefixes, left.names | right.names, left.suffixes | right.suffixes)


def _record_reject(result: ApplyResult, path: Path, reason: str) -> None:
    line = f"{path}: {reason}"
    if reason == "file được bảo vệ":
        result.skipped_protected.append(line)
        return
    if "loại trừ" in reason:
        result.skipped_excluded.append(line)
        return
    result.errors.append(line)


def _record_oserror(result: ApplyResult, path: Path, exc: OSError) -> None:
    line = f"{path}: {exc.strerror or exc}"
    if _is_locked_error(exc):
        result.skipped_locked.append(line)
        return
    result.errors.append(line)


def _is_locked_error(exc: OSError) -> bool:
    winerror = getattr(exc, "winerror", None)
    if winerror in {32, 33}:
        return True
    return exc.errno in _LOCKED_ERRNOS


def _delete_or_quarantine(
    item: JunkFile,
    result: ApplyResult,
    *,
    quarantine_dir: Path | None,
    project_root: Path | None,
    disk_level: DiskLevel | None,
    now: datetime,
) -> bool:
    if quarantine_dir is not None and project_root is not None and _want_quarantine(item, disk_level):
        if _space_for(quarantine_dir, item.path.stat().st_size):
            _quarantine_one(item, quarantine_dir, now)
            result.quarantined_files += 1
            result.bytes_quarantined += item.size
            return True
        if not item.regenerable:
            result.skipped_space.append(
                f"{item.path}: không đủ chỗ để cách ly, giữ nguyên vì đây không phải file tạo lại được"
            )
            return False
    before = item.path.stat().st_size
    item.path.unlink()
    result.deleted_files += 1
    result.bytes_freed += before
    return True


def _want_quarantine(item: JunkFile, disk_level: DiskLevel | None) -> bool:
    if item.action != "delete":
        return False
    if disk_level == "critical" and item.regenerable:
        return False
    if disk_level == "critical" or disk_level == "low" or disk_level == "ok" or disk_level is None:
        return True
    unexpected: DiskLevel = disk_level
    raise RuntimeError(f"mức ổ đĩa không hỗ trợ: {unexpected}")


def _space_for(quarantine_dir: Path, size: int) -> bool:
    probe = quarantine_dir if quarantine_dir.exists() else quarantine_dir.parent
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        return False
    return free > size + _QUARANTINE_MARGIN


def _quarantine_one(item: JunkFile, quarantine_dir: Path, now: datetime) -> None:
    blobs = quarantine_dir / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(str(item.path.resolve()).encode("utf-8")).hexdigest()[:16]
    entry_id = f"{now.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{digest}"
    blob = blobs / entry_id
    meta = blobs / f"{entry_id}.json"
    if blob.exists() or meta.exists() or blob.is_symlink() or meta.is_symlink():
        raise OSError("bản cách ly đã tồn tại")
    original = str(item.path.resolve())
    root = str(item.root.resolve())
    _move_aside(item.path, blob)
    record = {
        "id": entry_id,
        "original": original,
        "root": root,
        "size": blob.stat().st_size,
        "quarantined_at": _stamp(now),
        "category": item.category,
        "target_id": item.target_id,
    }
    try:
        _write_json_atomic(meta, record)
    except OSError:
        if not item.path.exists():
            try:
                os.rename(blob, item.path)
            except OSError:
                blob.unlink(missing_ok=True)
        else:
            blob.unlink(missing_ok=True)
        meta.unlink(missing_ok=True)
        raise


def _move_aside(src: Path, dest: Path) -> None:
    try:
        os.rename(src, dest)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    try:
        shutil.copyfile(src, dest)
        if dest.stat().st_size != src.stat().st_size:
            raise OSError("bản cách ly không khớp kích thước")
        src.unlink()
    except OSError:
        dest.unlink(missing_ok=True)
        raise


def _write_json_atomic(path: Path, payload: dict[str, object]) -> None:
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_stamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def purge_quarantine(
    quarantine_dir: Path,
    *,
    project_root: Path,
    now: datetime,
    retention_days: int,
) -> tuple[int, int]:
    if not quarantine_dir_is_safe(quarantine_dir, project_root):
        return 0, 0
    moment = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    cutoff = moment - timedelta(days=bound_retention_days(retention_days))
    removed = 0
    freed = 0
    for record in _quarantine_records(quarantine_dir):
        if record.quarantined_at >= cutoff:
            continue
        freed += _drop_record(quarantine_dir, record.id)
        removed += 1
    extra, extra_bytes = _purge_orphans(quarantine_dir, cutoff)
    return removed + extra, freed + extra_bytes


def list_quarantine(
    quarantine_dir: Path,
    *,
    project_root: Path,
) -> list[QuarantineRecord]:
    """Mọi bản trong kho, cũ nhất trước. Thư mục lạ thì trả về rỗng."""
    if not quarantine_dir_is_safe(quarantine_dir, project_root):
        return []
    records = _quarantine_records(quarantine_dir)
    records.sort(key=lambda record: (record.quarantined_at, record.id))
    return records


def restore_quarantine(
    quarantine_dir: Path,
    *,
    project_root: Path,
    ids: set[str] | None = None,
) -> RestoreResult:
    result = RestoreResult()
    if not quarantine_dir_is_safe(quarantine_dir, project_root):
        result.errors.append("Thư mục cách ly không an toàn. Không trả file.")
        return result
    found: set[str] = set()
    for record in _quarantine_records(quarantine_dir):
        found.add(record.id)
        if ids is not None and record.id not in ids:
            continue
        error = _restore_one(quarantine_dir, record, project_root)
        if error is None:
            result.restored += 1
            result.bytes_restored += record.size
            continue
        result.errors.append(error)
    if ids is not None:
        for missing in sorted(ids - found):
            result.errors.append(f"{missing}: không có trong kho")
    return result


def _drop_records_without_blob(quarantine_dir: Path) -> None:
    """JSON không có blob là lần cách ly dở. Bỏ metadata để kho không trỏ vào file mất."""
    blobs = quarantine_dir / "blobs"
    if not blobs.is_dir() or blobs.is_symlink():
        return
    try:
        children = list(blobs.iterdir())
        blob_root = blobs.resolve()
    except OSError:
        return
    for child in children:
        if child.is_symlink() or child.suffix != ".json" or not child.is_file():
            continue
        try:
            if child.parent.resolve() != blob_root:
                continue
        except OSError:
            continue
        blob = blobs / child.stem
        if blob.is_file() and not blob.is_symlink():
            continue
        child.unlink(missing_ok=True)


def _quarantine_records(quarantine_dir: Path) -> list[QuarantineRecord]:
    _drop_records_without_blob(quarantine_dir)
    blobs = quarantine_dir / "blobs"
    if not blobs.is_dir() or blobs.is_symlink():
        return []
    records: list[QuarantineRecord] = []
    try:
        children = list(blobs.iterdir())
    except OSError:
        return []
    try:
        blob_root = blobs.resolve()
    except OSError:
        return []
    for child in children:
        if child.is_symlink() or child.suffix != ".json" or not child.is_file():
            continue
        try:
            if child.parent.resolve() != blob_root:
                continue
            payload = json.loads(child.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            continue
        record = _record_from(payload, child.stem)
        if record is not None:
            records.append(record)
    return records


def _record_from(payload: object, stem: str) -> QuarantineRecord | None:
    if not isinstance(payload, dict):
        return None
    if payload.get("id") != stem or not isinstance(stem, str) or not stem or "/" in stem or "\\" in stem:
        return None
    original = payload.get("original")
    root = payload.get("root")
    when = _parse_stamp(payload.get("quarantined_at"))
    size = payload.get("size")
    category = payload.get("category")
    target_id = payload.get("target_id")
    if not isinstance(original, str) or not isinstance(root, str) or when is None:
        return None
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        return None
    if not isinstance(category, str) or not isinstance(target_id, str):
        return None
    return QuarantineRecord(
        id=stem,
        original=Path(original),
        root=Path(root),
        size=size,
        quarantined_at=when,
        category=category,
        target_id=target_id,
    )


def _drop_record(quarantine_dir: Path, entry_id: str) -> int:
    blob = quarantine_dir / "blobs" / entry_id
    meta = quarantine_dir / "blobs" / f"{entry_id}.json"
    freed = _unlink_store_file(blob, quarantine_dir)
    _unlink_store_file(meta, quarantine_dir)
    return max(0, freed)


def _unlink_store_file(path: Path, quarantine_dir: Path) -> int:
    blobs = quarantine_dir / "blobs"
    try:
        if path.parent.resolve() != blobs.resolve():
            return 0
    except OSError:
        return 0
    if path.is_symlink():
        path.unlink(missing_ok=True)
        return 0
    if not path.is_file():
        return 0
    try:
        size = path.stat().st_size
        path.unlink()
    except OSError:
        return 0
    return size


def _purge_orphans(quarantine_dir: Path, cutoff: datetime) -> tuple[int, int]:
    blobs = quarantine_dir / "blobs"
    if not blobs.is_dir() or blobs.is_symlink():
        return 0, 0
    known = {record.id for record in _quarantine_records(quarantine_dir)}
    removed = 0
    freed = 0
    try:
        children = list(blobs.iterdir())
        blob_root = blobs.resolve()
    except OSError:
        return 0, 0
    for child in children:
        try:
            if child.parent.resolve() != blob_root:
                continue
        except OSError:
            continue
        if child.is_symlink():
            child.unlink(missing_ok=True)
            removed += 1
            continue
        stem = child.name[:-5] if child.name.endswith(".json") else child.name
        if stem in known or not child.is_file():
            continue
        try:
            modified = datetime.fromtimestamp(child.stat().st_mtime, tz=timezone.utc)
            size = child.stat().st_size
        except OSError:
            continue
        if modified >= cutoff:
            continue
        try:
            child.unlink()
        except OSError:
            continue
        removed += 1
        if not child.name.endswith(".json"):
            freed += size
    return removed, freed


def _restore_one(quarantine_dir: Path, record: QuarantineRecord, project_root: Path) -> str | None:
    if not root_is_safe(record.root, project_root=project_root):
        return f"{record.id}: thư mục gốc không còn an toàn"
    if record.original.is_symlink() or not contained(record.original, record.root):
        return f"{record.id}: đường cũ nằm ngoài thư mục rác"
    if _is_protected_file(record.original) or _has_protected_component(record.original, record.root):
        return f"{record.id}: file được bảo vệ, không trả lại"
    blobs = quarantine_dir / "blobs"
    blob = blobs / record.id
    meta = blobs / f"{record.id}.json"
    try:
        if blob.is_symlink() or not blob.is_file() or blob.parent.resolve() != blobs.resolve():
            return f"{record.id}: mất bản cách ly"
    except OSError as exc:
        return f"{record.id}: {exc.strerror or exc}"
    if record.original.exists():
        return f"{record.original}: chỗ cũ đã có file, không ghi đè"
    parent = record.original.parent
    if parent.is_symlink() or not parent.is_dir():
        return f"{record.original}: thư mục cũ không còn"
    try:
        os.rename(blob, record.original)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            return f"{record.original}: {exc.strerror or exc}"
        try:
            shutil.copyfile(blob, record.original)
            if record.original.stat().st_size != blob.stat().st_size:
                record.original.unlink(missing_ok=True)
                return f"{record.original}: bản trả về không khớp kích thước"
            blob.unlink()
        except OSError as copy_exc:
            return f"{record.original}: {copy_exc.strerror or copy_exc}"
    meta.unlink(missing_ok=True)
    return None
