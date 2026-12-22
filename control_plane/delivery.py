"""Gói phần mềm để điện thoại và máy khác tải. Không gồm token hay cơ sở dữ liệu."""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

from control_plane.version import IPHONE_BUILD

PACKAGE_NAME = f"fb-poller-iphone-{IPHONE_BUILD}.zip"
_FILES = (
    "iphone.html",
    "dashboard.html",
    "phone.html",
    "sample-people.html",
    "manifest.webmanifest",
    "apple-touch-icon.png",
    "watch.js",
    "version.js",
)
_GUIDE = """fb-poller — đường truyền tải

Trên iPhone, mở Safari rồi vào trang /tai của hub.
Bấm Mở app. Sau đó bấm Chia sẻ, rồi Thêm vào Màn hình chính.

Gói zip này là bản giao diện để lưu. App chạy khi mở /iphone trên hub.
Không có token và không có dữ liệu đã lưu trong gói này.
"""


def ensure_package(static_dir: Path, data_dir: Path) -> Path:
    folder = data_dir / "delivery"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / PACKAGE_NAME
    marker = folder / "build.txt"
    if dest.is_file() and marker.is_file() and marker.read_text(encoding="utf-8").strip() == str(IPHONE_BUILD):
        return dest
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("fb-poller/HUONG-DAN.txt", _GUIDE)
        for name in _FILES:
            path = static_dir / name
            if path.is_file():
                archive.write(path, f"fb-poller/{name}")
    marker.write_text(str(IPHONE_BUILD), encoding="utf-8")
    return dest


DANHBA_NAME = "danh-ba-iphone.zip"
_DANHBA_GUIDE = """Danh bạ — chạy trên iPhone

Cách cài để máy tự chạy và tự lấy bản mới:
1. Mở Safari trên iPhone, vào trang /danhba/ của hub.
2. Bấm Chia sẻ, rồi Thêm vào Màn hình chính.
3. Mở icon Danh bạ. Lần sau có bản mới, mở lại icon là máy tự cập nhật.

Gói zip này là mã nguồn Xcode, không phải file cài trên iPhone.
Trong app, tên mặc định là Khach. Dán số, bấm Nạp lên iPhone.
App chia mỗi 5000 số một nhóm. Một số chỉ nằm trong một nhóm.

Gói này không kèm danh bạ của bạn.
"""


def _danhba_skipped(path: Path) -> bool:
    if path.name.startswith(".") or path.name == ".DS_Store":
        return True
    return "xcuserdata" in path.parts


def _danhba_stamp(source: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(source.rglob("*")):
        if not path.is_file() or _danhba_skipped(path):
            continue
        digest.update(path.relative_to(source).as_posix().encode())
        digest.update(path.read_bytes())
    digest.update(_DANHBA_GUIDE.encode())
    return digest.hexdigest()


def ensure_danhba_package(source: Path, data_dir: Path) -> Path | None:
    if not source.is_dir():
        return None
    folder = data_dir / "delivery"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / DANHBA_NAME
    marker = folder / "danhba-stamp.txt"
    stamp = _danhba_stamp(source)
    if dest.is_file() and marker.is_file() and marker.read_text(encoding="utf-8").strip() == stamp:
        return dest
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("DanhBa/HUONG-DAN.txt", _DANHBA_GUIDE)
        for path in sorted(source.rglob("*")):
            if not path.is_file() or _danhba_skipped(path):
                continue
            archive.write(path, f"DanhBa/{path.relative_to(source).as_posix()}")
    marker.write_text(stamp, encoding="utf-8")
    return dest


PC_NAME = "ghiam-phan-mem-pc.zip"
PC_INNER = "ghiam-pc"
PC_PATH = "/tai/pc.zip"
PC_PATH_VI = "/tai/phan-mem-pc.zip"
PC_PAGE = "/tai-pc"
GITHUB_PC_ZIP = (
    "https://github.com/nuocmamhaihoa-dotcom/ghiam/blob/"
    "cursor/ai-goi-chot-don-ad8d/dist/ghiam-phan-mem-pc.zip"
)
GITHUB_PC_ZIP_VERSIONED = (
    "https://github.com/nuocmamhaihoa-dotcom/ghiam/blob/"
    "cursor/ai-goi-chot-don-ad8d/dist/ghiam-phan-mem-pc-0.4.0.zip"
)
GITHUB_PC_RAW = (
    "https://raw.githubusercontent.com/nuocmamhaihoa-dotcom/ghiam/"
    "cursor/ai-goi-chot-don-ad8d/dist/ghiam-phan-mem-pc-0.4.0.zip"
)
GITHUB_PC_ARCHIVE = (
    "https://github.com/nuocmamhaihoa-dotcom/ghiam/archive/refs/heads/"
    "cursor/ai-goi-chot-don-ad8d.zip"
)
GITHUB_PC_HTML = (
    "https://htmlpreview.github.io/?"
    "https://github.com/nuocmamhaihoa-dotcom/ghiam/blob/"
    "cursor/ai-goi-chot-don-ad8d/dist/tai.html"
)
HUB_PC_ZIP = "http://14.225.198.188:8088/tai/pc.zip"
HUB_PC_PAGE = "http://14.225.198.188:8088/tai-pc"
HUB_PC_ZIP_VI = "http://14.225.198.188:8088/tai/phan-mem-pc.zip"
_PC_ROOT_FILES = (
    "MO-PHAN-MEM-PC.bat",
    "CHAY-PHAN-TICH-GHI-AM.bat",
    "THEO-DOI-GHI-AM.bat",
    "VERSION",
    "requirements.txt",
    "requirements-pc.txt",
    "requirements-voice.txt",
    "pc-call-lab.example.json",
)
_PC_DOCS = (
    "pc-phan-tich-ghi-am.md",
    "ity-ghi-am-import.md",
    "phan-mem-tai-tao-giong.md",
    "nang-cap-8-lop-thi-truong.md",
    "ai-goi-nguon-hoc.md",
    "desk-kich-ban-lo-trinh.md",
)
_PC_SKIP_DIR = {
    "__pycache__",
    ".git",
    ".venv",
    "data",
    "logs",
    "control_data",
    "models",
    "tessdata_best",
    "node_modules",
    "ios",
    "dist",
    "playwright-report",
    "test-results",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    "xcuserdata",
}
_PC_SKIP_FILE = {
    ".env",
    "pc-call-lab.json",
    ".DS_Store",
    "FbPollerAgent.ps1",
    "Install-Agent.ps1",
    "Install-Server.ps1",
    "Uninstall-Agent.ps1",
    "Open-Phone.ps1",
    "Update-FromManifest.ps1",
    "fb-poller-ctl.ps1",
    "fb-poller-ctl.sh",
    "install-server.sh",
    "setup_machine.sh",
    "configure_pc.sh",
}
_PC_SKIP_SUFFIX = {".pyc", ".pyo", ".db", ".log", ".part"}
_PC_GUIDE = """Phần mềm PC ghi âm — chốt đơn

Tải trên PC — mở trang GitHub rồi bấm nút mũi tên (Download raw file).
Không mở link .zip raw trên tab: trình duyệt sẽ trắng.
https://github.com/nuocmamhaihoa-dotcom/ghiam/blob/cursor/ai-goi-chot-don-ad8d/dist/ghiam-phan-mem-pc-0.4.0.zip
Trang tự tải (HTML):
https://htmlpreview.github.io/?https://github.com/nuocmamhaihoa-dotcom/ghiam/blob/cursor/ai-goi-chot-don-ad8d/dist/tai.html
Tải cả mã nguồn (trình duyệt tự lưu file):
https://github.com/nuocmamhaihoa-dotcom/ghiam/archive/refs/heads/cursor/ai-goi-chot-don-ad8d.zip

Tải trên VPS hub:
http://14.225.198.188:8088/tai/pc.zip
Trang hướng dẫn: http://14.225.198.188:8088/tai-pc
Đường tiếng Việt: http://14.225.198.188:8088/tai/phan-mem-pc.zip
Link tải ổn định trên hub: /tai/pc.zip

Cài trên Windows 10/11:

1. Giải nén file zip. Mở thư mục ghiam-pc.
2. Cài Python 3.11 trở lên từ python.org. Khi cài, tick Add python.exe to PATH.
3. Cài ffmpeg và thêm vào PATH (phần mềm vẫn mở nếu chưa có ffmpeg; phân tích ghi âm cần ffmpeg).
4. Double-click MO-PHAN-MEM-PC.bat. Một lần mở là đủ.
5. Lần đầu máy tạo .venv và file pc-call-lab.json từ mẫu. Mở file đó, điền hubUrl = địa chỉ VPS (trang bàn gọi /ban).
6. Giao diện phần mềm: http://127.0.0.1:8103/

Khi mở, máy tự tải ghi âm về ổ đĩa, phân tích, theo dõi file mới, đồng bộ kho giọng và kiểm tra bản mới.

Gói này không chứa mật khẩu, không chứa token, không chứa file ghi âm và không chứa cơ sở dữ liệu.
Tài khoản ITY đặt biến môi trường ITY_USERNAME / ITY_PASSWORD trên máy Windows (thêm ITY_USERNAME_2 / ITY_PASSWORD_2 nếu có hai tài khoản). Không ghi mật khẩu vào JSON.

Cập nhật: mở phần mềm rồi bấm Cập nhật phiên bản mới nhất, hoặc tải lại /tai/pc.zip rồi giải nén đè lên (máy giữ pc-call-lab.json và thư mục data).
"""


def pc_download_filename(version: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in ".-" else "-" for ch in (version or "0").strip())
    return f"ghiam-phan-mem-pc-{safe or '0'}.zip"


def _pc_version(root: Path) -> str:
    path = root / "VERSION"
    if not path.is_file():
        return "0.0.0"
    first = path.read_text(encoding="utf-8").splitlines()
    return (first[0] if first else "").strip() or "0.0.0"


def _pc_skipped(path: Path, root: Path) -> bool:
    if path.name in _PC_SKIP_FILE:
        return True
    if path.suffix.lower() in _PC_SKIP_SUFFIX:
        return True
    if path.name.endswith(".db-wal") or path.name.endswith(".db-shm"):
        return True
    lowered = path.name.lower()
    if "ity-accounts" in lowered or lowered.endswith(".env"):
        return True
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        parts = path.parts
    if any(part in _PC_SKIP_DIR for part in parts):
        return True
    return False


def _pc_add(files: list[tuple[str, Path]], root: Path, path: Path) -> None:
    if not path.is_file() or _pc_skipped(path, root):
        return
    files.append((path.relative_to(root).as_posix(), path))


def list_pc_package_files(root: Path) -> list[tuple[str, Path]]:
    files: list[tuple[str, Path]] = []
    for name in _PC_ROOT_FILES:
        _pc_add(files, root, root / name)
    control = root / "control_plane"
    if control.is_dir():
        for path in sorted(control.rglob("*")):
            _pc_add(files, root, path)
    windows = root / "pc_agent" / "windows"
    if windows.is_dir():
        for path in sorted(windows.iterdir()):
            _pc_add(files, root, path)
    scripts = root / "scripts"
    if scripts.is_dir():
        for path in sorted(scripts.iterdir()):
            _pc_add(files, root, path)
    docs = root / "docs"
    for name in _PC_DOCS:
        _pc_add(files, root, docs / name)
    return files


def _pc_stamp(root: Path, files: list[tuple[str, Path]]) -> str:
    digest = hashlib.sha256()
    digest.update(_pc_version(root).encode())
    digest.update(_PC_GUIDE.encode())
    for rel, path in files:
        digest.update(rel.encode())
        stat = path.stat()
        digest.update(str(stat.st_size).encode())
        digest.update(str(int(stat.st_mtime_ns)).encode())
    return digest.hexdigest()


def ensure_pc_package(root: Path, data_dir: Path) -> Path:
    """Gói phần mềm PC đầy đủ: launcher, mã Python, tài liệu. Không gồm secret hay data."""
    folder = data_dir / "delivery"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / PC_NAME
    marker = folder / "pc-stamp.txt"
    files = list_pc_package_files(root)
    stamp = _pc_stamp(root, files)
    if dest.is_file() and marker.is_file() and marker.read_text(encoding="utf-8").strip() == stamp:
        return dest
    tmp = dest.with_suffix(".zip.part")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{PC_INNER}/HUONG-DAN.txt", _PC_GUIDE)
        for rel, path in files:
            archive.write(path, f"{PC_INNER}/{rel}")
    tmp.replace(dest)
    marker.write_text(stamp, encoding="utf-8")
    return dest
