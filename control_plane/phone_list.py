"""Danh sách số điện thoại xuất ra file, làm lại khi số khách trong kho đổi."""

from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path
from typing import Iterator

from control_plane import db
from control_plane.excel_import import write_phone_xlsx

_LOCK = threading.Lock()
_RUNNING = False
STAMP_NAME = "so-dien-thoai-kho.stamp"
TXT_NAME = "so-dien-thoai-kho.txt"
XLSX_NAME = "so-dien-thoai-kho.xlsx"
_MIN_FREE = 700 * 1024 * 1024


def export_folder(data_dir: Path) -> Path:
    folder = Path(data_dir) / "exports"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def phone_export_paths(data_dir: Path) -> tuple[Path, Path]:
    folder = export_folder(data_dir)
    return folder / TXT_NAME, folder / XLSX_NAME


def cached_total(db_path: Path) -> int:
    with db.connect(db_path) as conn:
        total = db._read_customer_total(conn)
    return int(total or 0)


def is_fresh(db_path: Path, data_dir: Path) -> bool:
    folder = export_folder(data_dir)
    stamp = folder / STAMP_NAME
    txt, xlsx = phone_export_paths(data_dir)
    if not stamp.is_file() or not txt.is_file() or txt.stat().st_size <= 0:
        return False
    if not xlsx.is_file() or xlsx.stat().st_size <= 0:
        return False
    return stamp.read_text(encoding="utf-8").strip() == str(cached_total(db_path))


def iter_stored_phones(db_path: Path) -> Iterator[str]:
    conn = db.connect(db_path)
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA mmap_size=0")
        cursor = conn.cursor()
        cursor.execute("SELECT phone FROM customers WHERE phone != ''")
        while True:
            batch = cursor.fetchmany(8000)
            if not batch:
                break
            for (phone,) in batch:
                text = str(phone or "").strip()
                if text:
                    yield text
    finally:
        conn.close()


def rebuild_phone_exports(db_path: Path, data_dir: Path) -> int:
    folder = export_folder(data_dir)
    os.chmod(folder, 0o700)
    previous_mask = os.umask(0o077)
    txt_partial = folder / (TXT_NAME + ".partial")
    written = 0
    try:
        total = cached_total(db_path)
        free = shutil.disk_usage(folder).free
        if free < total * 20 + _MIN_FREE:
            raise RuntimeError("Không đủ dung lượng để tạo lại danh sách số điện thoại.")
        with txt_partial.open("w", encoding="utf-8", newline="\n") as handle:
            bucket: list[str] = []
            for phone in iter_stored_phones(db_path):
                bucket.append(phone)
                if len(bucket) >= 8000:
                    handle.write("\n".join(bucket))
                    handle.write("\n")
                    written += len(bucket)
                    bucket = []
            if bucket:
                handle.write("\n".join(bucket))
                handle.write("\n")
                written += len(bucket)
        os.chmod(txt_partial, 0o600)
        write_phone_xlsx(iter_stored_phones(db_path), folder / XLSX_NAME)
        os.chmod(folder / XLSX_NAME, 0o600)
        os.replace(txt_partial, folder / TXT_NAME)
        os.chmod(folder / TXT_NAME, 0o600)
        (folder / STAMP_NAME).write_text(str(cached_total(db_path)), encoding="utf-8")
        os.chmod(folder / STAMP_NAME, 0o600)
    except Exception:
        txt_partial.unlink(missing_ok=True)
        raise
    finally:
        os.umask(previous_mask)
    return written


def _refresh(db_path: Path, data_dir: Path) -> None:
    global _RUNNING
    try:
        rebuild_phone_exports(db_path, data_dir)
    finally:
        with _LOCK:
            _RUNNING = False


def phone_file_state(db_path: Path, data_dir: Path, kind: str) -> str:
    """ready khi được phép tải, missing khi chưa có file, building khi đang tạo lại."""
    txt, xlsx = phone_export_paths(data_dir)
    target = xlsx if kind == "xlsx" else txt
    present = target.is_file() and target.stat().st_size > 0
    if os.environ.get("KHACH_REFRESH_PHONE_FILES", "1") == "0":
        return "ready" if present else "missing"
    if is_fresh(db_path, data_dir):
        return "ready"
    global _RUNNING
    with _LOCK:
        if not _RUNNING:
            _RUNNING = True
            threading.Thread(
                target=_refresh,
                args=(db_path, data_dir),
                name="khach-phone-export",
                daemon=True,
            ).start()
    return "building"
