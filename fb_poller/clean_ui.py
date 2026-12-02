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
from datetime import datetime, timezone
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fb_poller.cleaner import (
    CATEGORIES,
    CleanReport,
    bound_retention_days,
    list_quarantine,
    purge_quarantine,
    quarantine_dir_for,
    report_dict,
    restore_quarantine,
    run_clean,
)
from fb_poller.pc_maintenance import RuleOverrides, load_rule_file

_PAGE = Path(__file__).with_name("clean_page.html")
_MAX_BODY = 64 * 1024
_LEVELS = {"ok": "Ổ còn đủ chỗ", "low": "Ổ sắp đầy", "critical": "Ổ gần đầy"}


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
    ) -> None:
        if len(token) < 16:
            raise ValueError("Mã vào cửa phải dài ít nhất 16 ký tự")
        self.project = project
        self.token = token
        self.home = home
        self.temp_dir = temp_dir
        self.include_system = include_system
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

    def _groups(self, chosen: set[str] | None) -> tuple[set[str] | None, set[str] | None]:
        """Danh sách rỗng nghĩa là không dọn nhóm nào. None nghĩa là mọi nhóm đang bật."""
        if chosen is None:
            return None, None
        if not chosen:
            return None, set(CATEGORIES)
        return chosen, None

    def preview(self, chosen: set[str] | None, *, when_low: bool) -> dict[str, Any]:
        rules, retention = self._rules()
        only, skip = self._groups(chosen)
        report = self._scan(rules, retention, only=only, skip=skip, when_low=when_low, apply=False)
        return self._payload(report, retention)

    def apply(self, chosen: set[str] | None, *, when_low: bool) -> dict[str, Any]:
        rules, retention = self._rules()
        only, skip = self._groups(chosen)
        report = self._scan(rules, retention, only=only, skip=skip, when_low=when_low, apply=True)
        return self._payload(report, retention)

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

    def quarantine(self) -> dict[str, Any]:
        _rules, retention = self._rules()
        now = datetime.now(timezone.utc)
        rows = []
        for record in list_quarantine(quarantine_dir_for(self.project), project_root=self.project):
            age_days = (now - record.quarantined_at).days
            rows.append(
                {
                    "id": record.id,
                    "path": str(record.original),
                    "bytes": record.size,
                    "category": record.category,
                    "days_left": retention - age_days,
                }
            )
        return {"retention_days": retention, "items": rows}

    def restore(self, ids: set[str] | None) -> dict[str, Any]:
        result = restore_quarantine(
            quarantine_dir_for(self.project),
            project_root=self.project,
            ids=ids,
        )
        return {"restored": result.restored, "bytes": result.bytes_restored, "errors": result.errors}

    def purge(self) -> dict[str, Any]:
        _rules, retention = self._rules()
        removed, freed = purge_quarantine(
            quarantine_dir_for(self.project),
            project_root=self.project,
            now=datetime.now(timezone.utc),
            retention_days=retention,
        )
        return {"purged": removed, "bytes": freed}

    def _payload(self, report: CleanReport, retention: int) -> dict[str, Any]:
        payload = report_dict(report)
        level = None if report.disk is None else report.disk.level
        payload["level_label"] = "Chưa đọc được ổ" if level is None else _LEVELS[level]
        payload["retention_days"] = retention
        descriptions = CATEGORIES
        categories = payload.get("categories")
        if isinstance(categories, list):
            for row in categories:
                if isinstance(row, dict):
                    name = str(row.get("category") or "")
                    row["description"] = descriptions.get(name, "")
        return payload


def _chosen_groups(payload: dict[str, Any]) -> set[str] | None:
    if "only" not in payload:
        return None
    raw = payload["only"]
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ValueError("only phải là danh sách tên nhóm")
    return {item.strip().casefold() for item in raw if item.strip()}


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
            if path == "/api/quarantine":
                if self._refuse_guest():
                    return
                self._run(lambda: ui.quarantine())
                return
            self._json(HTTPStatus.NOT_FOUND, {"error": "Không có trang này"})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path == "/api/login":
                self._login()
                return
            if self._refuse_guest():
                return
            routes = {
                "/api/preview": self._preview,
                "/api/apply": self._apply,
                "/api/restore": self._restore,
                "/api/purge": self._purge,
            }
            handler = routes.get(path)
            if handler is None:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Không có trang này"})
                return
            handler()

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

        def _preview(self) -> None:
            try:
                payload = self._body()
                chosen = _chosen_groups(payload)
                when_low = _flag(payload, "when_low")
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._run(lambda: ui.preview(chosen, when_low=when_low))

        def _apply(self) -> None:
            try:
                payload = self._body()
                if payload.get("confirm") is not True:
                    raise ValueError("Chưa xác nhận. Không dọn.")
                chosen = _chosen_groups(payload)
                when_low = _flag(payload, "when_low")
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._run(lambda: ui.apply(chosen, when_low=when_low))

        def _restore(self) -> None:
            try:
                payload = self._body()
                if payload.get("confirm") is not True:
                    raise ValueError("Chưa xác nhận. Không trả file.")
                raw = payload.get("ids")
                if raw is None:
                    ids = None
                elif isinstance(raw, list) and all(isinstance(item, str) for item in raw):
                    ids = {item for item in raw if item}
                    if not ids:
                        raise ValueError("Chưa chọn bản nào để trả")
                else:
                    raise ValueError("ids phải là danh sách mã")
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._run(lambda: ui.restore(ids))

        def _purge(self) -> None:
            try:
                payload = self._body()
                if payload.get("confirm") is not True:
                    raise ValueError("Chưa xác nhận. Không xoá kho.")
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._run(ui.purge)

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
    ui = CleanUI(args.project, _read_token(args.token_file))
    server = build_server(ui, args.host, args.port)
    server.serve_forever()


if __name__ == "__main__":
    main()
