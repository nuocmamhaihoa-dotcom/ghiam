"""Giao diện web cho việc dọn rác. Không nhận đường dẫn để xoá.

Máy chủ chỉ nghe vòng lặp nội bộ. Nginx đưa /clean/ vào đây.
Mọi lần dọn đều đi qua thư viện fb_poller.cleaner.
"""

from __future__ import annotations

import argparse
import hmac
import json
import secrets
import threading
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fb_poller.cleaner import (
    CleanReport,
    bound_retention_days,
    disk_status,
    run_clean,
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
        token: str,
        *,
        home: Path | None = None,
        temp_dir: Path | None = None,
        include_system: bool = True,
        maintenance: bool = True,
    ) -> None:
        if len(token) < 16:
            raise ValueError("Mã vào cửa phải dài ít nhất 16 ký tự")
        self.project = project
        self.token = token
        self.home = home
        self.temp_dir = temp_dir
        self.include_system = include_system
        self.maintenance = maintenance
        self._stop = threading.Event()
        self._sessions: set[str] = set()
        self._guard = threading.Lock()
        self._job = threading.Lock()

    def login(self, given: str) -> str | None:
        if not hmac.compare_digest(given.encode(), self.token.encode()):
            return None
        session = secrets.token_urlsafe(32)
        with self._guard:
            self._sessions.add(session)
        return session

    def logged_in(self, session: str) -> bool:
        with self._guard:
            return bool(session) and session in self._sessions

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
            if path in {"/", "/index.html"}:
                body = page.encode("utf-8")
                self._send(HTTPStatus.OK, body, "text/html; charset=utf-8")
                return
            if path == "/api/health":
                self._json(HTTPStatus.OK, {"ok": True})
                return
            if path == "/api/me":
                if self._session() is None:
                    self._json(HTTPStatus.UNAUTHORIZED, {"ok": False})
                    return
                self._json(HTTPStatus.OK, {"ok": True})
                return
            if path == "/api/state":
                if self._refuse_guest():
                    return
                self._json(HTTPStatus.OK, ui.status())
                return
            self._json(HTTPStatus.NOT_FOUND, {"error": "Không có trang này"})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path == "/api/login":
                self._login()
                return
            if self._refuse_guest():
                return
            if path == "/api/state":
                self._switch()
                return
            self._json(HTTPStatus.NOT_FOUND, {"error": "Không có trang này"})

        def _login(self) -> None:
            try:
                payload = self._body()
                given = payload.get("token")
                if not isinstance(given, str):
                    raise ValueError("Thiếu mã vào cửa")
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            session = ui.login(given)
            if session is None:
                self._json(HTTPStatus.UNAUTHORIZED, {"error": "Mã vào cửa không đúng"})
                return
            self._json(HTTPStatus.OK, {"ok": True}, session=session)

        def _switch(self) -> None:
            try:
                payload = self._body()
                on = _flag(payload, "on")
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._run(lambda: ui.set_on(on))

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

        def _refuse_guest(self) -> bool:
            if self._session() is not None:
                return False
            self._json(HTTPStatus.UNAUTHORIZED, {"error": "Hãy nhập mã vào cửa"})
            return True

        def _session(self) -> str | None:
            raw = self.headers.get("Cookie")
            if not raw:
                return None
            jar = SimpleCookie()
            jar.load(raw)
            morsel = jar.get("clean_ui")
            if morsel is None:
                return None
            value = morsel.value
            if ui.logged_in(value):
                return value
            return None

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

        def _json(self, status: HTTPStatus, payload: dict[str, Any], *, session: str | None = None) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send(status, body, "application/json; charset=utf-8", session=session)

        def _send(self, status: HTTPStatus, body: bytes, content_type: str, *, session: str | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if session is not None:
                self.send_header(
                    "Set-Cookie",
                    f"clean_ui={session}; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200",
                )
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def _read_token(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise SystemExit(f"Không đọc được mã vào cửa: {path}")
    text = path.read_text(encoding="utf-8").strip()
    for line in text.splitlines():
        if line.startswith("CLEAN_UI_TOKEN="):
            return line.split("=", 1)[1].strip()
    return text


def main() -> None:
    parser = argparse.ArgumentParser(description="Giao diện dọn rác fb-poller")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8091)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "::1"}:
        raise SystemExit("Chỉ nghe 127.0.0.1. Hãy đưa nginx vào cổng này.")
    ui = CleanUI(args.project, _read_token(args.token_file), home=Path.home())
    ui.start_repeat()
    server = build_server(ui, args.host, args.port)
    server.serve_forever()


if __name__ == "__main__":
    main()
