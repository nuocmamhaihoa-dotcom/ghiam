"""Việc điều khiển poller từ trang và từ lệnh: URL, comment, cảnh báo, mạng."""

from __future__ import annotations

import asyncio
import csv
import io
import ipaddress
import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path
from urllib.parse import urlparse

import httpx
from sqlalchemy import select

from fb_poller.config import Settings, get_settings
from fb_poller.storage.db import init_db, session_scope
from fb_poller.storage.models import Comment, Post
from fb_poller.storage.repo import PostRepo

_FACEBOOK_HOSTS = {"facebook.com", "www.facebook.com", "m.facebook.com", "mbasic.facebook.com", "fb.watch", "www.fb.watch"}
_SHOT_KEEP = 20
_UNIT = "fb-poller.service"


def accepted_post_url(raw: str) -> str | None:
    text = raw.strip()
    if not text or len(text) > 1000 or any(ch.isspace() for ch in text):
        return None
    parsed = urlparse(text)
    if parsed.scheme != "https" or parsed.username or parsed.password:
        return None
    host = (parsed.hostname or "").casefold()
    if host not in _FACEBOOK_HOSTS:
        return None
    if not parsed.path or parsed.path == "/":
        return None
    return text


def client_allowed(ip: str, allow_file: Path | None = None) -> bool:
    if _allow_all(allow_file):
        return True
    if _private_or_local(ip):
        return True
    return ip in _allow_lines(allow_file)


def forwarded_ip(header: str | None, peer: str) -> str:
    if header:
        first = header.split(",", 1)[0].strip()
        if first:
            return first
    return peer


def layout_warning(rows: list[dict[str, object]]) -> str | None:
    recent = rows[-40:]
    if len(recent) < 10:
        return None
    failed = 0
    login = 0
    for row in recent:
        if row.get("ok") is True:
            continue
        failed += 1
        code = str(row.get("error_code") or "").casefold()
        detail = str(row.get("error_detail") or "").casefold()
        if "login" in code or "login" in detail or code in {"empty", "guest_hidden"}:
            login += 1
    if login >= 4 or failed / len(recent) >= 0.5:
        return "Nhiều bài không đọc được comment. Facebook có thể đã đổi giao diện."
    return None


def saved_interval(data_dir: Path, current: int) -> int:
    path = data_dir / "hot-interval.json"
    if path.is_symlink() or not path.is_file():
        return current
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return current
    seconds = payload.get("seconds") if isinstance(payload, dict) else None
    if seconds in {30, 45}:
        return int(seconds)
    return current


def kpi_interval(rows: list[dict[str, object]], *, current: int) -> int:
    """30 giây khi 2 giờ gần nhất đạt cổng. Chưa đủ số liệu thì giữ nguyên."""
    if len(rows) < 50:
        return current
    ok = sum(1 for row in rows if row.get("ok") is True)
    if ok / len(rows) < 0.85:
        return 45 if current == 30 else current
    latencies = sorted(int(row.get("latency_ms") or 0) for row in rows)
    p95 = latencies[int(0.95 * (len(latencies) - 1))]
    if p95 <= 5000:
        return 30
    return 45 if current == 30 else current


def public_comment(row: dict[str, object]) -> dict[str, object]:
    return {
        "comment_id": row.get("comment_id"),
        "post_id": row.get("post_id"),
        "text": row.get("text"),
        "author_name": row.get("author_name"),
        "created_time": row.get("created_time"),
    }


def comments_csv(rows: list[dict[str, object]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=["comment_id", "post_id", "author_name", "created_time", "text"])
    writer.writeheader()
    for row in rows:
        writer.writerow(public_comment(row))
    return buffer.getvalue()


def deliver_comments(url: str, rows: list[dict[str, object]]) -> bool:
    if not rows or not url.startswith(("https://", "http://")):
        return False
    body = {"comments": [public_comment(row) for row in rows]}
    try:
        response = httpx.post(url, json=body, timeout=3.0)
    except httpx.HTTPError:
        return False
    return response.status_code < 300


def save_shot(data_dir: Path, post_id: int, blob: bytes) -> Path | None:
    if not blob or len(blob) > 2 * 1024 * 1024 or post_id < 1:
        return None
    folder = data_dir / "shots"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{post_id}.png"
    if path.is_symlink():
        return None
    path.write_bytes(blob)
    files = sorted(folder.glob("*.png"), key=lambda item: item.stat().st_mtime)
    while len(files) > _SHOT_KEEP:
        oldest = files.pop(0)
        if oldest.is_symlink():
            continue
        oldest.unlink(missing_ok=True)
    return path


def read_tail_json(path: Path, limit: int = 80) -> list[dict[str, object]]:
    if path.is_symlink() or not path.is_file():
        return []
    try:
        if path.stat().st_size > 4 * 1024 * 1024:
            return []
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
    except OSError:
        return []
    rows: list[dict[str, object]] = []
    for line in lines:
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            rows.append(payload)
    return rows


def systemctl_args(action: str) -> list[str]:
    if action not in {"start", "stop", "is-active"}:
        raise ValueError("Lệnh service không được phép")
    tool = _trusted_systemctl()
    if tool is None:
        raise OSError("Không có systemctl")
    return [str(tool), action, _UNIT]


def poller_service(action: str) -> str:
    completed = subprocess.run(
        systemctl_args(action),
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    text = (completed.stdout or completed.stderr or "").strip()
    if action == "is-active":
        return text or "unknown"
    if completed.returncode != 0:
        raise OSError(text or "Không điều khiển được poller")
    return text or action


def newer_version(remote: str, current: str) -> bool:
    return _version_key(remote) > _version_key(current)


def apply_update_zip(archive: Path, root: Path) -> int:
    """Giải nén đúng thư mục mã. Không đụng data, .env, logs."""
    if archive.is_symlink() or not archive.is_file():
        raise ValueError("Gói cập nhật không hợp lệ")
    if archive.stat().st_size > 80 * 1024 * 1024:
        raise ValueError("Gói cập nhật quá lớn")
    allowed = {"fb_poller", "scripts", "docs", "deploy", "pc_agent"}
    copied = 0
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            name = info.filename
            if not name or name.endswith("/"):
                continue
            parts = Path(name).parts
            if ".." in parts or name.startswith("/") or parts[0] not in allowed:
                continue
            target = root.joinpath(*parts)
            if not _inside(root, target):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(info) as source, target.open("wb") as dest:
                shutil.copyfileobj(source, dest)
            copied += 1
    return copied


def _allow_all(path: Path | None) -> bool:
    return "*" in _allow_lines(path)


def _allow_lines(path: Path | None) -> set[str]:
    if path is None or path.is_symlink() or not path.is_file():
        return set()
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return set()
    found: set[str] = set()
    for raw in lines[:100]:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        found.add(line)
    return found


def _private_or_local(ip: str) -> bool:
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local


def _version_key(text: str) -> tuple[int, ...]:
    parts: list[int] = []
    for piece in text.strip().lstrip("v").split("."):
        digits = ""
        for char in piece:
            if char.isdigit():
                digits += char
            else:
                break
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def _inside(root: Path, target: Path) -> bool:
    try:
        target.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def list_posts_sync(project: Path, limit: int = 100) -> list[dict[str, object]]:
    return _run(_list_posts(project, limit))


def add_post_sync(project: Path, url: str) -> dict[str, int]:
    clean = accepted_post_url(url)
    if clean is None:
        raise ValueError("Chỉ nhận liên kết https của Facebook")
    return _run(_add_post(project, clean))


def set_paused_sync(project: Path, post_id: int, paused: bool) -> bool:
    if post_id < 1:
        raise ValueError("Bài không hợp lệ")
    return _run(_set_paused(project, post_id, paused))


def remove_post_sync(project: Path, post_id: int) -> bool:
    if post_id < 1:
        raise ValueError("Bài không hợp lệ")
    return _run(_remove_post(project, post_id))


def list_comments_sync(project: Path, post_id: int, limit: int = 50) -> list[dict[str, object]]:
    if post_id < 1:
        raise ValueError("Bài không hợp lệ")
    return _run(_list_comments(project, post_id, limit))


def settings_for(project: Path) -> Settings:
    settings = get_settings()
    if "sqlite" in settings.database_url:
        data = project / "data"
        data.mkdir(parents=True, exist_ok=True)
        settings.data_dir = data
        settings.database_url = f"sqlite+aiosqlite:///{(data / 'fb_poller.db').as_posix()}"
    return settings


def _run(awaitable):
    return asyncio.run(awaitable)


async def _list_posts(project: Path, limit: int) -> list[dict[str, object]]:
    settings = settings_for(project)
    await init_db(settings)
    async with session_scope() as session:
        rows = (await session.scalars(select(Post).order_by(Post.id.desc()).limit(limit))).all()
    return [
        {"id": row.id, "url": row.url, "tier": row.tier, "status": row.status, "last_error": row.last_error}
        for row in rows
    ]


async def _add_post(project: Path, url: str) -> dict[str, int]:
    settings = settings_for(project)
    await init_db(settings)
    async with session_scope() as session:
        inserted, skipped = await PostRepo(session, settings).upsert_urls([url])
    return {"inserted": inserted, "skipped": skipped}


async def _set_paused(project: Path, post_id: int, paused: bool) -> bool:
    settings = settings_for(project)
    await init_db(settings)
    async with session_scope() as session:
        return await PostRepo(session, settings).set_running(post_id, paused)


async def _remove_post(project: Path, post_id: int) -> bool:
    settings = settings_for(project)
    await init_db(settings)
    async with session_scope() as session:
        return await PostRepo(session, settings).remove_post(post_id)


async def _list_comments(project: Path, post_id: int, limit: int) -> list[dict[str, object]]:
    settings = settings_for(project)
    await init_db(settings)
    async with session_scope() as session:
        rows = (
            await session.scalars(
                select(Comment).where(Comment.post_id == post_id).order_by(Comment.id.desc()).limit(limit)
            )
        ).all()
    return [
        public_comment(
            {
                "comment_id": row.comment_id,
                "post_id": row.post_id,
                "text": row.text,
                "author_name": row.author_name,
                "created_time": row.created_time.isoformat() if row.created_time else None,
            }
        )
        for row in rows
    ]


def _trusted_systemctl() -> Path | None:
    for raw in ("/usr/bin/systemctl", "/bin/systemctl"):
        path = Path(raw)
        if not path.exists():
            continue
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved.name == "systemctl" and resolved.parent.as_posix() in {"/usr/bin", "/bin"} and os.access(resolved, os.X_OK):
            return path
    return None
