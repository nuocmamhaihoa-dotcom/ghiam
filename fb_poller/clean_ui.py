"""Giao diện web cho việc dọn rác. Không nhận đường dẫn để xoá.

Máy chủ chỉ nghe vòng lặp nội bộ. Nginx đưa /clean/ vào đây.
Mọi lần dọn đều đi qua thư viện fb_poller.cleaner.
"""

from __future__ import annotations

import argparse
import json
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from fb_poller.cleaner import (
    CleanReport,
    bound_retention_days,
    disk_status,
    list_quarantine,
    quarantine_dir_for,
    restore_quarantine,
    run_clean,
)
from fb_poller.desk import (
    add_post_sync,
    client_allowed,
    comments_csv,
    forwarded_ip,
    list_comments_sync,
    list_posts_sync,
    poller_service,
    remove_post_sync,
    set_paused_sync,
)
from fb_poller.pc_maintenance import RuleOverrides, apply_system, inspect_system, load_rule_file, vacuum_databases
from fb_poller.speed import SpeedResult, apply_speed
from fb_poller.stability import record_browser_sample

_PAGE = Path(__file__).with_name("clean_page.html")
_MAX_BODY = 64 * 1024
_LEVELS = {"ok": "Ổ còn đủ chỗ", "low": "Ổ sắp đầy", "critical": "Ổ gần đầy"}


def _speed_dict(speed: SpeedResult) -> dict[str, object]:
    return {
        "pressure": speed.pressure,
        "reniced": speed.reniced,
        "worker_cap": speed.worker_cap,
        "speed_note": speed.note,
    }


class CleanUI:
    """Một cổng dọn. project là gốc fb-poller, không phải đường dẫn người dùng gõ."""

    def __init__(
        self,
        project: Path,
        *,
        home: Path | None = None,
        temp_dir: Path | None = None,
        include_system: bool = True,
        maintenance: bool = True,
    ) -> None:
        self.project = project
        self.home = home
        self.temp_dir = temp_dir
        self.include_system = include_system
        self.maintenance = maintenance
        self._stop = threading.Event()
        self._job = threading.Lock()

    def _rules(self) -> tuple[RuleOverrides, int]:
        rules = load_rule_file(self.project / "data" / "clean-rules.json")
        retention = rules.retention_days if rules.retention_days is not None else 3
        return rules, bound_retention_days(retention)

    def _state_path(self) -> Path:
        return self.project / "data" / "clean-switch.json"

    def is_on(self) -> bool:
        return bool(self._read_state().get("on"))

    def _read_state(self) -> dict[str, Any]:
        path = self._state_path()
        if path.is_symlink() or not path.is_file():
            return {"on": False}
        try:
            if path.stat().st_size > _MAX_BODY:
                return {"on": False}
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            return {"on": False}
        if not isinstance(payload, dict):
            return {"on": False}
        return payload

    def _write_state(self, payload: dict[str, Any]) -> None:
        path = self._state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            raise OSError("file công tắc là symlink")
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)

    def status(self) -> dict[str, Any]:
        state = self._read_state()
        level = None
        free = None
        try:
            disk = disk_status(self.project)
            level = disk.level
            free = disk.free
        except OSError:
            disk = None
        return {
            "on": state.get("on") is True,
            "free": free,
            "level": level,
            "level_label": _LEVELS.get(level or "", "Chưa đọc được ổ"),
            "last": state.get("last") if isinstance(state.get("last"), dict) else None,
            "alert": _read_json(self.project / "data" / "layout-alert.json").get("message"),
            "hot_interval": _read_json(self.project / "data" / "hot-interval.json").get("seconds"),
            "machine": _read_json(self.project / "data" / "machine-status.json"),
            "poller": _poller_state(),
        }

    def set_on(self, on: bool) -> dict[str, Any]:
        if not on:
            current = self._read_state()
            speed = apply_speed(self.project, release=True, home=self.home)
            last = current.get("last") if isinstance(current.get("last"), dict) else {}
            merged = dict(last)
            merged.update(_speed_dict(speed))
            self._write_state({"on": False, "last": merged})
            return self.status()
        self.run_all()
        return self.status()

    def run_all(self) -> dict[str, Any]:
        """Bật mọi việc dọn đang có: mọi nhóm an toàn, vacuum, cache gói và journal."""
        rules, retention = self._rules()
        report = self._scan(rules, retention, only=None, skip=None, when_low=False, apply=True)
        applied = report.applied
        vacuumed = 0
        system_freed = 0
        if self.maintenance:
            free = None if report.disk is None else report.disk.free
            rows = vacuum_databases(self.project, apply=True, free_bytes=free)
            vacuumed = sum(1 for row in rows if row.status == "vacuumed")
            system = apply_system(inspect_system(), apt_archives=Path("/var/cache/apt/archives"))
            system_freed = system.bytes_freed
        speed = apply_speed(self.project, home=self.home)
        try:
            record_browser_sample(self.project / "data")
        except OSError:
            pass
        summary = {
            "deleted_files": 0 if applied is None else applied.deleted_files,
            "quarantined_files": 0 if applied is None else applied.quarantined_files,
            "trimmed_files": 0 if applied is None else applied.trimmed_files,
            "bytes_freed": 0 if applied is None else applied.bytes_freed,
            "vacuumed": vacuumed,
            "system_freed": system_freed,
            "retention_days": retention,
            "advice": report.advice,
            "pressure": speed.pressure,
            "reniced": speed.reniced,
            "worker_cap": speed.worker_cap,
            "speed_note": speed.note,
        }
        self._write_state({"on": True, "last": summary})
        return summary

    def start_repeat(self, interval_seconds: float = 3600) -> None:
        """Khi công tắc bật, lặp lại toàn bộ việc dọn."""

        def loop() -> None:
            while not self._stop.wait(interval_seconds):
                if not self.is_on():
                    continue
                with self._job:
                    self.run_all()

        threading.Thread(target=loop, name="clean-repeat", daemon=True).start()

    def _scan(
        self,
        rules: RuleOverrides,
        retention: int,
        *,
        only: set[str] | None,
        skip: set[str] | None,
        when_low: bool,
        apply: bool,
    ) -> CleanReport:
        report = run_clean(
            home=self.home,
            project_root=self.project,
            temp_dir=self.temp_dir,
            include_system_locations=self.include_system,
            when_low=when_low,
            only=only,
            skip=skip,
            extra_excludes=rules.excludes,
            disabled_categories=set(rules.disabled),
            min_age_hours=rules.ages(),
            quarantine=True,
            retention_days=retention,
            top=8,
            apply=apply,
        )
        report.plan.warnings.extend(rules.warnings)
        return report

def _read_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _poller_state() -> str:
    try:
        return poller_service("is-active")
    except OSError:
        return "unknown"


def _post_id(payload: dict[str, Any]) -> int:
    value = payload.get("id")
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("Bài không hợp lệ")
    return value


def _quarantine_rows(project: Path) -> list[dict[str, object]]:
    folder = quarantine_dir_for(project)
    rows = []
    for record in list_quarantine(folder, project_root=project)[:50]:
        rows.append(
            {
                "id": record.id,
                "name": record.original.name,
                "size": record.size,
                "category": record.category,
            }
        )
    return rows


def _flag(payload: dict[str, Any], name: str) -> bool:
    value = payload.get(name, False)
    if not isinstance(value, bool):
        raise ValueError(f"{name} phải là đúng hoặc sai")
    return value


def build_server(ui: CleanUI, host: str, port: int) -> ThreadingHTTPServer:
    page = _PAGE.read_text(encoding="utf-8")

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path == "/api/health":
                self._json(HTTPStatus.OK, {"ok": True})
                return
            if not self._allowed():
                return
            if path in {"/", "/index.html"}:
                body = page.encode("utf-8")
                self._send(HTTPStatus.OK, body, "text/html; charset=utf-8")
                return
            if path == "/api/state":
                self._json(HTTPStatus.OK, ui.status())
                return
            if path == "/api/posts":
                self._safe(lambda: {"posts": list_posts_sync(ui.project)})
                return
            if path == "/api/comments":
                self._comments()
                return
            if path == "/api/quarantine":
                self._safe(lambda: {"items": _quarantine_rows(ui.project)})
                return
            if path == "/api/fleet":
                self._json(HTTPStatus.OK, {"machine": _read_json(ui.project / "data" / "machine-status.json")})
                return
            self._json(HTTPStatus.NOT_FOUND, {"error": "Không có trang này"})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if not self._allowed():
                return
            if path == "/api/state":
                self._switch()
                return
            if path == "/api/posts":
                self._add_post()
                return
            if path == "/api/posts/pause":
                self._pause_post()
                return
            if path == "/api/posts/remove":
                self._remove_post()
                return
            if path == "/api/quarantine/restore":
                self._restore()
                return
            if path == "/api/poller":
                self._poller()
                return
            self._json(HTTPStatus.NOT_FOUND, {"error": "Không có trang này"})

        def _allowed(self) -> bool:
            ip = forwarded_ip(self.headers.get("X-Forwarded-For"), self.client_address[0])
            if client_allowed(ip, ui.project / "data" / "clean-allow.txt"):
                return True
            self._json(HTTPStatus.FORBIDDEN, {"error": "Địa chỉ này không nằm trong mạng được phép"})
            return False

        def _switch(self) -> None:
            try:
                payload = self._body()
                on = _flag(payload, "on")
                if on and payload.get("confirm") is not True:
                    raise ValueError("Hãy xác nhận trước khi bật")
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._run(lambda: ui.set_on(on))

        def _add_post(self) -> None:
            try:
                url = self._body().get("url")
                if not isinstance(url, str):
                    raise ValueError("Thiếu liên kết")
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._safe(lambda: add_post_sync(ui.project, url))

        def _pause_post(self) -> None:
            try:
                payload = self._body()
                post_id = _post_id(payload)
                paused = _flag(payload, "paused")
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._safe(lambda: {"ok": set_paused_sync(ui.project, post_id, paused)})

        def _remove_post(self) -> None:
            try:
                post_id = _post_id(self._body())
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._safe(lambda: {"ok": remove_post_sync(ui.project, post_id)})

        def _comments(self) -> None:
            try:
                post_id = int(parse_qs(urlparse(self.path).query).get("post", ["0"])[0])
            except ValueError:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "Bài không hợp lệ"})
                return
            kind = parse_qs(urlparse(self.path).query).get("format", ["json"])[0]
            try:
                rows = list_comments_sync(ui.project, post_id)
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            if kind == "csv":
                body = comments_csv(rows).encode("utf-8")
                self._send(HTTPStatus.OK, body, "text/csv; charset=utf-8")
                return
            self._json(HTTPStatus.OK, {"comments": rows})

        def _restore(self) -> None:
            try:
                raw = self._body().get("id")
                if not isinstance(raw, str) or not raw or "/" in raw or "\\" in raw or len(raw) > 80:
                    raise ValueError("Mã hoàn tác không hợp lệ")
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            def work() -> dict[str, Any]:
                folder = quarantine_dir_for(ui.project)
                result = restore_quarantine(folder, project_root=ui.project, ids={raw})
                return {"restored": result.restored, "errors": result.errors}

            self._safe(work)

        def _poller(self) -> None:
            try:
                action = self._body().get("action")
                if action not in {"start", "stop"}:
                    raise ValueError("Chỉ bật hoặc tắt poller")
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._safe(lambda: {"state": poller_service(action)})

        def _safe(self, work: Any) -> None:
            try:
                result = work()
            except (OSError, ValueError) as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._json(HTTPStatus.OK, result if isinstance(result, dict) else {"ok": True})

        def _run(self, work: Any) -> None:
            if not ui._job.acquire(blocking=False):
                self._json(HTTPStatus.CONFLICT, {"error": "Đang dọn. Hãy đợi xong rồi bấm lại."})
                return
            try:
                try:
                    result = work()
                except ValueError as exc:
                    self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._json(HTTPStatus.OK, result)
            finally:
                ui._job.release()

        def _body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or "0")
            if length < 0 or length > _MAX_BODY:
                raise ValueError("Nội dung gửi lên quá lớn")
            raw = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError) as exc:
                raise ValueError("Nội dung không phải JSON") from exc
            if not isinstance(payload, dict):
                raise ValueError("Nội dung phải là một object")
            return payload

        def _json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send(status, body, "application/json; charset=utf-8")

        def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Giao diện dọn rác fb-poller")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8091)
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "::1"}:
        raise SystemExit("Chỉ nghe 127.0.0.1. Hãy đưa nginx vào cổng này.")
    ui = CleanUI(args.project, home=Path.home())
    ui.start_repeat()
    server = build_server(ui, args.host, args.port)
    server.serve_forever()


if __name__ == "__main__":
    main()
