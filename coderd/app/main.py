from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse

from app import db
from app.hub import Hub
from app.local import attach_workspace, configure, local_enabled, pick_complete, status_payload, stop_local

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
PAGE = Path(__file__).resolve().parent / "static" / "index.html"
EVENT_KINDS = {"text", "tool", "done", "error", "cancelled"}


def db_path() -> Path:
    raw = os.environ.get("CODERD_DB")
    if raw:
        return Path(raw)
    return ROOT / "var" / "coderd.db"


def bare_path() -> Path:
    raw = os.environ.get("GIT_BARE")
    if raw:
        return Path(raw)
    return ROOT / "var" / "git" / "workspace.git"


def _last_user_text(messages: object) -> str:
    if not isinstance(messages, list):
        return ""
    user = ""
    for item in messages:
        if not isinstance(item, dict) or item.get("role") != "user":
            continue
        content = item.get("content")
        if isinstance(content, str):
            user = content
            continue
        if isinstance(content, list):
            parts: list[str] = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    parts.append(str(part.get("text") or ""))
            user = "\n".join(parts)
    return user


def require_user(request: Request) -> None:
    expected = os.environ.get("AUTH_TOKEN", "")
    header = request.headers.get("authorization", "")
    cookie = request.cookies.get("coderd_token", "")
    if not expected or (header != f"Bearer {expected}" and cookie != expected):
        raise HTTPException(status_code=401, detail="thiếu token")


def require_worker(request: Request) -> None:
    expected = os.environ.get("WORKER_TOKEN", "")
    header = request.headers.get("authorization", "")
    if not expected or header != f"Bearer {expected}":
        raise HTTPException(status_code=401, detail="thiếu token worker")


def create_app() -> FastAPI:
    application = FastAPI(title="coderd", docs_url=None, redoc_url=None, openapi_url=None)
    database = db_path()
    db.init_db(database)
    db.detach_all(database)
    application.state.database = database
    application.state.hub = Hub(database)
    if local_enabled():
        configure(application.state.hub, ROOT)

    @application.get("/v1/media/{name}")
    def media(name: str, request: Request):
        require_user(request)
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,80}", name):
            raise HTTPException(status_code=404, detail="không có ảnh")
        hub: Hub = application.state.hub
        if hub.workspace is None:
            attach_workspace(hub, ROOT)
        workspace = hub.workspace
        if workspace is None:
            raise HTTPException(status_code=404, detail="không có ảnh")
        path = (workspace.root / "images" / name).resolve()
        images = (workspace.root / "images").resolve()
        if path.parent != images or not path.is_file():
            raise HTTPException(status_code=404, detail="không có ảnh")
        kind = "image/svg+xml" if path.suffix == ".svg" else "image/png"
        return FileResponse(path, media_type=kind)

    @application.get("/v1/pages/{name}")
    def page_file(name: str, request: Request):
        require_user(request)
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,80}", name):
            raise HTTPException(status_code=404, detail="không có trang")
        hub: Hub = application.state.hub
        if hub.workspace is None:
            attach_workspace(hub, ROOT)
        workspace = hub.workspace
        if workspace is None:
            raise HTTPException(status_code=404, detail="không có trang")
        path = (workspace.root / "pages" / name).resolve()
        pages = (workspace.root / "pages").resolve()
        if path.parent != pages or not path.is_file():
            raise HTTPException(status_code=404, detail="không có trang")
        return FileResponse(path, media_type="text/html; charset=utf-8")

    @application.post("/v1/upload")
    async def upload(name: str, request: Request) -> dict[str, str]:
        require_user(request)
        cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name)[:80].strip(".-") or "tep"
        data = await request.body()
        if not data:
            raise HTTPException(status_code=400, detail="tệp trống")
        if len(data) > 2_000_000:
            raise HTTPException(status_code=413, detail="tệp quá lớn")
        hub: Hub = application.state.hub
        if hub.workspace is None:
            attach_workspace(hub, ROOT)
        workspace = hub.workspace
        if workspace is None:
            raise HTTPException(status_code=500, detail="chưa có workspace")
        folder = workspace.root / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / cleaned).write_bytes(data)
        return {"name": cleaned, "path": f"uploads/{cleaned}"}

    @application.get("/health")
    async def health() -> dict[str, bool | str]:
        hub: Hub = application.state.hub
        if hub.local:
            await hub.dispatch()
        return {"ok": True, "anh": True, "ban": "nang-cap"}

    @application.get("/v1/status")
    async def get_status(request: Request) -> dict:
        require_user(request)
        hub: Hub = application.state.hub
        if hub.local:
            await hub.dispatch()
        return status_payload(hub)

    @application.get("/", response_class=HTMLResponse)
    def home() -> HTMLResponse:
        response = HTMLResponse(PAGE.read_text(encoding="utf-8"))
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        token = os.environ.get("AUTH_TOKEN", "")
        if token:
            response.set_cookie(
                "coderd_token",
                token,
                max_age=60 * 60 * 24 * 365,
                httponly=True,
                samesite="lax",
                path="/",
            )
        return response

    @application.get("/v1/sessions")
    def get_sessions(request: Request) -> list[dict]:
        require_user(request)
        return db.list_sessions(database)

    @application.post("/v1/sessions")
    def create_session(request: Request) -> dict:
        require_user(request)
        return db.create_session(database)

    @application.get("/v1/sessions/{session_id}/messages")
    def get_messages(session_id: str, request: Request) -> list[dict]:
        require_user(request)
        if db.get_session(database, session_id) is None:
            raise HTTPException(status_code=404, detail="không có phiên")
        return db.list_messages(database, session_id)

    @application.post("/v1/sessions/{session_id}/fork")
    def fork_session(session_id: str, request: Request) -> dict:
        require_user(request)
        item = db.fork_session(database, session_id)
        if item is None:
            raise HTTPException(status_code=404, detail="không có phiên")
        return item

    @application.patch("/v1/sessions/{session_id}")
    async def patch_session(session_id: str, request: Request) -> dict:
        require_user(request)
        body = await request.json()
        title = str(body.get("title") or "")
        item = db.set_session_title(database, session_id, title)
        if item is None:
            raise HTTPException(status_code=404, detail="không có phiên hoặc tên trống")
        return item

    @application.get("/v1/sessions/{session_id}/export")
    def export_session(session_id: str, request: Request):
        require_user(request)
        payload = db.export_session(database, session_id)
        if payload is None:
            raise HTTPException(status_code=404, detail="không có phiên")
        filename = f"coderd-{session_id[:8]}.json"
        return JSONResponse(
            content=payload,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @application.get("/v1/pins")
    def get_pins(request: Request) -> dict:
        require_user(request)
        hub: Hub = application.state.hub
        if hub.workspace is None:
            attach_workspace(hub, ROOT)
        workspace = hub.workspace
        if workspace is None:
            return {"pins": []}
        from worker.extras import load_pins

        return {"pins": load_pins(workspace.root)}

    @application.post("/v1/sessions/{session_id}/messages")
    async def post_message(session_id: str, request: Request) -> dict:
        require_user(request)
        if db.get_session(database, session_id) is None:
            raise HTTPException(status_code=404, detail="không có phiên")
        body = await request.json()
        text = str(body.get("text") or "")
        if not text.strip():
            raise HTTPException(status_code=400, detail="tin trống")
        if len(text) > 32000:
            raise HTTPException(status_code=400, detail="tin quá dài")
        message = db.add_message(database, session_id, text)
        await application.state.hub.dispatch()
        current = db.get_message(database, message["id"])
        return current or message

    @application.get("/v1/workers")
    def get_workers(request: Request) -> list[dict]:
        require_user(request)
        return db.list_workers(database)

    @application.post("/v1/chat/completions")
    async def chat_completions(request: Request):
        require_user(request)
        body = await request.json()
        user = _last_user_text(body.get("messages") or [])
        if not user.strip():
            raise HTTPException(status_code=400, detail="tin trống")
        hub: Hub = application.state.hub
        if hub.workspace is None:
            attach_workspace(hub, ROOT)
        workspace = hub.workspace
        if workspace is None:
            raise HTTPException(status_code=500, detail="chưa có workspace")
        from worker.agent import collect_turn, openai_complete_for_workspace
        from worker.extras import active_model

        complete = (
            openai_complete_for_workspace(workspace.root)
            if os.environ.get("MODEL_BASE_URL")
            else pick_complete()
        )
        text = await asyncio.to_thread(collect_turn, workspace, user, complete)
        created = int(time.time())
        _base, model = active_model(workspace.root)
        chat_id = "chatcmpl-" + db.new_id()[:12]
        if body.get("stream"):
            chunk = {
                "id": chat_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": text},
                        "finish_reason": "stop",
                    }
                ],
            }

            async def chunks():
                yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
                yield "data: [DONE]\n\n"

            return StreamingResponse(chunks(), media_type="text/event-stream")
        return {
            "id": chat_id,
            "object": "chat.completion",
            "created": created,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }

    @application.post("/v1/messages/{message_id}/cancel")
    async def cancel_message(message_id: str, request: Request) -> dict:
        require_user(request)
        message = db.get_message(database, message_id)
        if message is None:
            raise HTTPException(status_code=404, detail="không có tin")
        if message["state"] in db.TERMINAL:
            return message
        db.set_message_state(database, message_id, "cancelled")
        hub: Hub = application.state.hub
        if hub.running_id == message_id:
            stop_local(hub)
            if hub.ws is not None:
                try:
                    await hub.ws.send_json({"type": "cancel", "message_id": message_id})
                except Exception:
                    pass
            hub.running_id = None
        return db.get_message(database, message_id) or message

    @application.post("/v1/workspace/bundle")
    async def receive_bundle(request: Request) -> dict[str, bool]:
        require_worker(request)
        data = await request.body()
        if not data:
            raise HTTPException(status_code=400, detail="bundle trống")
        if len(data) > 50 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="bundle quá lớn")
        bare = bare_path()
        bare.parent.mkdir(parents=True, exist_ok=True)
        if not (bare / "HEAD").exists():
            subprocess.run(["git", "init", "--bare", str(bare)], check=True)
            subprocess.run(
                ["git", "--git-dir", str(bare), "symbolic-ref", "HEAD", "refs/heads/main"],
                check=True,
            )
        handle, name = tempfile.mkstemp(suffix=".bundle")
        try:
            os.write(handle, data)
            os.close(handle)
            handle = -1
            subprocess.run(
                ["git", "--git-dir", str(bare), "fetch", name, "main:main"],
                check=True,
                capture_output=True,
            )
        finally:
            if handle >= 0:
                os.close(handle)
            os.unlink(name)
        return {"ok": True}

    @application.websocket("/v1/workers/connect")
    async def worker_socket(socket: WebSocket) -> None:
        await socket.accept()
        hub: Hub = application.state.hub
        hostname = ""
        try:
            hello = await socket.receive_json()
            expected = os.environ.get("WORKER_TOKEN", "")
            if hello.get("type") != "hello" or not expected or hello.get("token") != expected:
                await socket.send_json({"type": "reject", "reason": "unauthorized"})
                await socket.close()
                return
            hostname = str(hello.get("hostname") or "").strip().replace("\n", "")[:200]
            if not hostname:
                await socket.send_json({"type": "reject", "reason": "hostname"})
                await socket.close()
                return
            async with hub.lock:
                if hub.ws is not None:
                    await socket.send_json({"type": "reject", "reason": "already-attached"})
                    await socket.close()
                    return
                hub.ws = socket
                hub.hostname = hostname
            db.upsert_worker(
                database,
                hostname,
                int(hello.get("cpu") or 0),
                int(hello.get("ram") or 0),
                int(hello.get("ram_free") or 0),
                True,
            )
            await socket.send_json({"type": "hello_ok"})
            await hub.dispatch()
            while True:
                incoming = await socket.receive_json()
                kind = incoming.get("type")
                if kind == "heartbeat":
                    db.upsert_worker(
                        database,
                        hostname,
                        int(incoming.get("cpu") or 0),
                        int(incoming.get("ram") or 0),
                        int(incoming.get("ram_free") or 0),
                        True,
                    )
                elif kind == "event":
                    event_kind = str(incoming.get("kind") or "")
                    if event_kind not in EVENT_KINDS:
                        continue
                    await hub.finish(
                        str(incoming.get("message_id") or ""),
                        event_kind,
                        str(incoming.get("payload") or ""),
                    )
        except Exception:
            pass
        finally:
            await hub.detach(socket)

    @application.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    return application


app = create_app()
