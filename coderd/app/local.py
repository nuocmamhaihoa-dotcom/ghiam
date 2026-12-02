from __future__ import annotations

import asyncio
import os
import signal
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from app import db

if TYPE_CHECKING:
    from app.hub import Hub

def local_enabled() -> bool:
    return os.environ.get("CODERD_LOCAL") == "1"


def workspace_root(prefix: Path) -> Path:
    raw = os.environ.get("WORKSPACE_ROOT")
    if raw:
        return Path(raw)
    return prefix / "var" / "workspace"


def attach_workspace(hub: "Hub", prefix: Path) -> None:
    from worker.commands import seed_commands
    from worker.workspace import Workspace

    hub.workspace = Workspace(workspace_root(prefix))
    hub.workspace.ensure()
    seed_commands(hub.workspace.root)
    if hub.local_cancel is None:
        hub.local_cancel = threading.Event()
    if hub.local_procs is None:
        hub.local_procs = {"proc": None}


def configure(hub: "Hub", prefix: Path) -> None:
    attach_workspace(hub, prefix)
    hub.local = True


def pick_complete():
    from worker.agent import openai_complete, standalone_complete as worker_standalone

    if os.environ.get("MODEL_BASE_URL"):
        return openai_complete
    return worker_standalone


def model_up() -> bool:
    import urllib.error
    import urllib.request

    raw = os.environ.get("MODEL_BASE_URL")
    if not raw:
        return False
    base = raw.rstrip("/")
    try:
        request = urllib.request.Request(base + "/models", method="GET")
        with urllib.request.urlopen(request, timeout=0.4) as response:
            return 200 <= int(response.status) < 300
    except (OSError, urllib.error.URLError, ValueError, TimeoutError):
        return False


def command_total(root: Path) -> int:
    try:
        from worker.scene import command_counts

        return sum(count for _name, _title, count in command_counts(root))
    except Exception:
        return 0


def status_payload(hub: "Hub") -> dict:
    from worker.extras import active_model
    workers = db.list_workers(hub.database)
    online = any(item.get("status") == "online" for item in workers)
    local = bool(hub.local)
    model = model_up()
    total = 0
    if hub.workspace is not None:
        total = command_total(hub.workspace.root)
    ready = local or online
    if local:
        label = "Máy chủ độc lập · sẵn sàng"
        if model:
            label += " · model local"
        if total:
            label += f" · {total} lệnh"
    elif online:
        worker = workers[0]
        ram = round(int(worker.get("ram_bytes") or 0) / 1024 / 1024 / 1024)
        label = f"Máy online · {worker.get('cpu_count') or 0} CPU · {ram} GB"
    else:
        label = "Máy đang khởi động"
    _base, model_name = active_model(hub.workspace.root if hub.workspace is not None else None)
    return {
        "ok": True,
        "ready": ready,
        "local": local,
        "worker_online": online,
        "model": model,
        "model_name": model_name,
        "commands": total,
        "label": label,
    }


def stop_local(hub: "Hub") -> None:
    if hub.local_cancel is not None:
        hub.local_cancel.set()
    procs = hub.local_procs or {}
    proc = procs.get("proc")
    if proc is not None and proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass


async def run_local(hub: "Hub", payload: dict) -> None:
    from worker.agent import run_turn

    if hub.workspace is None or hub.local_cancel is None or hub.local_procs is None:
        db.set_message_state(hub.database, payload["message_id"], "queued")
        async with hub.lock:
            if hub.running_id == payload["message_id"]:
                hub.running_id = None
        return
    loop = asyncio.get_running_loop()
    message_id = str(payload["message_id"])
    cancel = hub.local_cancel
    procs = hub.local_procs
    workspace = hub.workspace
    history = payload.get("history") if isinstance(payload.get("history"), list) else []

    def emit(kind: str, text: str) -> None:
        future = asyncio.run_coroutine_threadsafe(hub.finish(message_id, kind, text), loop)
        future.result(timeout=30)

    def turn() -> None:
        try:
            run_turn(
                workspace,
                str(payload.get("text") or ""),
                pick_complete(),
                emit,
                cancel,
                procs,
                None,
                history,
            )
        except Exception as exc:
            emit("error", str(exc)[:500])

    try:
        await asyncio.to_thread(turn)
    except Exception as exc:
        db.add_event(hub.database, message_id, "error", str(exc)[:500])
        db.set_message_state(hub.database, message_id, "error")
        async with hub.lock:
            if hub.running_id == message_id:
                hub.running_id = None
        await hub.dispatch()
