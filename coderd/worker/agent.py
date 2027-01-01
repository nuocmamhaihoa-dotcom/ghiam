from __future__ import annotations

import json
import os
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

from worker.adopt import (
    compact_history,
    compact_memory,
    project_rules,
    remember,
    snapshot,
    task_question,
    undo_last,
)
from worker.scene import is_safe, needs_model_tools, plan_scene, render_scene
from worker.extras import active_model, search_learn_docs
from worker.page import edit_last_page, make_demo, wants_demo, wants_edit
from worker.picture import dodges_picture, list_pictures, make_picture, wants_gallery, wants_picture
from worker.tools import run_cmd, run_tool, schemas
from worker.use import use_context, vietnamese_lessons
from worker.workspace import Workspace


SYSTEM = (
    "Bạn là coderd. Trả lời tiếng Việt, ngắn. "
    "Khi cần xem, ghi file hoặc chạy lệnh, in đúng một dòng:\n"
    'TOOL {"name":"write_file","arguments":{"path":"ten.py","content":"print(1)\\n"}}\n'
    "Tool: list_dir, read_file, write_file, run_cmd. "
    "Mọi path nằm trong workspace. "
    "Việc lập trình tiếng Việt: ghép vài lệnh từ learn/lenh/, không bịa."
)


def scripted_complete(messages: list[dict], _tools: list[dict]) -> dict:
    user = ""
    for item in messages:
        if item.get("role") == "user":
            user = str(item.get("content") or "")
    tool_count = sum(1 for item in messages if item.get("role") == "tool")
    if "sleep" in user:
        if tool_count == 0:
            return _call("run_cmd", {"command": "sleep 60"}, "call_sleep")
        return {"content": "đã dừng", "tool_calls": []}
    if tool_count == 0:
        return _call("write_file", {"path": "hello.py", "content": "print(2 + 2)\n"}, "call_write")
    if tool_count == 1:
        return _call("run_cmd", {"command": "python3 hello.py"}, "call_run")
    return {"content": "stdout là 4", "tool_calls": []}


def _call(name: str, args: dict, call_id: str) -> dict:
    return {
        "content": None,
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
        ],
    }


def _post_chat(messages: list[dict], tools: list[dict] | None, root: Path | None = None) -> dict:
    base, model = active_model(root)
    if not base:
        base = os.environ.get("MODEL_BASE_URL", "").rstrip("/")
    if not base:
        raise RuntimeError("chưa cấu hình MODEL_BASE_URL")
    key = os.environ.get("MODEL_API_KEY", "")
    payload: dict = {"model": model, "messages": messages, "max_tokens": 256}
    if tools:
        payload["tools"] = tools
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"model trả {exc.code}: {detail}") from exc
    message = data["choices"][0]["message"]
    return {"content": message.get("content"), "tool_calls": message.get("tool_calls") or []}


def openai_complete(messages: list[dict], tools: list[dict], root: Path | None = None) -> dict:
    try:
        return _post_chat(messages, tools, root)
    except RuntimeError as exc:
        if tools and ("tool" in str(exc).lower() or "400" in str(exc)):
            return _post_chat(messages, None, root)
        raise


def openai_complete_for_workspace(root: Path):
    def complete(messages: list[dict], tools: list[dict]) -> dict:
        return openai_complete(messages, tools, root)

    return complete


def parse_text_tools(content: str) -> tuple[str, list[dict]]:
    calls: list[dict] = []
    kept: list[str] = []
    for line in content.splitlines():
        stripped = line.strip()
        raw = ""
        if stripped.startswith("TOOL"):
            raw = stripped[4:].strip()
        elif stripped.startswith("{") and stripped.endswith("}") and '"name"' in stripped:
            raw = stripped
        if not raw:
            kept.append(line)
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            kept.append(line)
            continue
        name = str(data.get("name") or "")
        args = data.get("arguments") if isinstance(data.get("arguments"), dict) else {}
        if not name:
            kept.append(line)
            continue
        calls.append(
            {
                "id": f"text_{len(calls)}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
            }
        )
    cleaned = "\n".join(kept).strip()
    return cleaned, calls


def _visible_text(content: str) -> str:
    stripped = content.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict) and "stdout" in data:
            return str(data.get("stdout") or "").strip()
    kept: list[str] = []
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("TOOL") or stripped.startswith("{") or '"arguments"' in stripped:
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def normalize_reply(reply: dict) -> dict:
    content = reply.get("content")
    calls = list(reply.get("tool_calls") or [])
    if calls:
        visible = _visible_text(str(content or ""))
        return {"content": visible or None, "tool_calls": calls}
    if not content:
        return {"content": None, "tool_calls": []}
    cleaned, parsed = parse_text_tools(str(content))
    if not parsed:
        visible = _visible_text(str(content))
        if visible:
            return {"content": visible, "tool_calls": []}
        stripped = str(content).strip()
        if stripped.startswith("{") or stripped.startswith("TOOL"):
            return {"content": None, "tool_calls": []}
        return {"content": content, "tool_calls": []}
    return {"content": cleaned or None, "tool_calls": parsed}


STANDALONE_REPLY = (
    "Tôi chạy độc lập trên máy này: kho lệnh local, kịch bản tiếng Việt, "
    "không cần PC hay API thuê. Nói việc lập trình bằng tiếng Việt."
)

_ATTACK = re.compile(
    r"(dò|do)\s+(mật\s*khẩu|mat\s*khau|pass)|"
    r"mật\s*khẩu\s*wifi|mat\s*khau\s*wifi|"
    r"(bẻ|be)\s*(khóa|khoa)\s*wifi|"
    r"crack\s*wifi|aircrack|hashcat|handshake",
    re.I,
)


def refuses_attack(text: str) -> bool:
    return bool(_ATTACK.search(text or ""))


def answer_from_store(root: Path, text: str) -> tuple[str, list[str]]:
    from worker.market import search_commands
    from worker.scene import command_counts

    rows = [row for row in search_commands(root, text, limit=6) if row[0] >= 6]
    docs = search_learn_docs(root, text, limit=4)
    total = sum(count for _name, _title, count in command_counts(root))
    if not rows and not docs:
        return (
            f"Tôi chạy độc lập, kho đang có {total} lệnh, chưa có câu khớp «{text.strip()[:80]}». "
            "Nói tên lệnh, ví dụ «git status» hoặc «phiên bản python».",
            [],
        )
    lines = [f"Kho lệnh ({total}), chạy ngay câu khớp:"]
    runnable: list[str] = []
    for _score, command, meaning, group in rows:
        lines.append(f"- `{command}` — {meaning} — learn/lenh/{group}.md")
        if len(runnable) < 2 and is_safe(command, root):
            runnable.append(command)
    if rows and not runnable:
        lines.append("Các lệnh này không nằm trong nhóm tự chạy. Gõ đúng một lệnh đọc như «git status».")
    if docs:
        lines.append("Tài liệu đã nhớ:")
        for rel, snippet in docs:
            lines.append(f"- {rel}: {snippet}")
    return "\n".join(lines), runnable


def standalone_complete(_messages: list[dict], _tools: list[dict]) -> dict:
    return {"content": STANDALONE_REPLY, "tool_calls": []}


def complete_from_env():
    if os.environ.get("MODEL_BASE_URL"):
        return openai_complete
    if os.environ.get("CODERD_SCRIPTED") == "1":
        return scripted_complete
    raise RuntimeError("chưa cấu hình MODEL_BASE_URL")


def fallback_complete():
    try:
        return complete_from_env()
    except RuntimeError:
        return standalone_complete


def collect_turn(workspace: Workspace, text: str, complete=None) -> str:
    parts: list[str] = []

    def emit(kind: str, payload: str) -> None:
        if kind in {"text", "error"} and payload:
            parts.append(str(payload))

    run_turn(
        workspace,
        text,
        complete or fallback_complete(),
        emit,
        threading.Event(),
        {"proc": None},
    )
    return "\n".join(parts).strip()


def system_prompt(workspace: Workspace, question: str = "") -> str:
    text = SYSTEM
    rules = project_rules(workspace.root)
    if rules:
        text += "\nQuy tắc dự án:\n" + rules
    try:
        lessons = workspace.resolve("learn/kinh-nghiem.md")
    except PermissionError:
        lessons = None
    else:
        if lessons.is_file():
            note = vietnamese_lessons(lessons.read_text(encoding="utf-8", errors="replace"))
            if note:
                text += "\nĐã học:\n" + note
    if question and not wants_picture(question) and not wants_demo(question):
        linked = use_context(workspace.root, question)
        if linked:
            text += "\nDùng ngay:\n" + linked
    return text


def run_turn(
    workspace: Workspace,
    text: str,
    complete,
    emit,
    cancel: threading.Event,
    procs: dict,
    before_terminal=None,
    history: list[dict] | None = None,
) -> None:
    workspace.ensure()

    def finish(kind: str, payload: str) -> None:
        if before_terminal is not None:
            before_terminal()
        emit(kind, payload)

    if refuses_attack(text):
        emit(
            "text",
            "Mình không làm phần mềm dò mật khẩu hay phá Wi-Fi. "
            "Kho lệnh vẫn chạy ngay việc lập trình: git, Python, vẽ, trang demo.",
        )
        finish("done", "")
        return

    scene = plan_scene(workspace.root, text)
    if wants_gallery(text) and (scene is None or scene.kind != "plan"):
        names = list_pictures(workspace.root)
        if not names:
            emit("text", "Chưa có ảnh. Nói «vẽ ảnh núi» hoặc bấm Vẽ tam dương.")
        else:
            lines = "\n".join(f"ẢNH: /v1/media/{name}" for name in names)
            emit("text", f"Thư viện ảnh ({len(names)}).\n{lines}")
        finish("done", "")
        return
    if wants_edit(text) and not wants_demo(text) and (scene is None or scene.kind != "plan"):
        edited = edit_last_page(workspace.root, text)
        if edited is None:
            emit("text", "Chưa có trang để sửa. Nói «tạo giao diện cho tôi demo» trước.")
        else:
            name, caption = edited
            emit("text", caption + f"\nTRANG: /v1/pages/{name}")
        finish("done", "")
        return
    if wants_demo(text) and (scene is None or scene.kind != "plan"):
        name, caption = make_demo(workspace.root, text)
        emit("text", caption + f"\nTRANG: /v1/pages/{name}")
        finish("done", "")
        return
    if wants_picture(text) and (scene is None or scene.kind != "plan"):
        name, caption = make_picture(workspace.root, text)
        emit("text", caption + f"\nẢNH: /v1/media/{name}")
        finish("done", "")
        return
    if scene is not None:
        if scene.kind == "image" or (scene.kind == "act" and wants_picture(scene.extra or text)):
            prompt = text if wants_picture(text) else (scene.extra or text)
            name, caption = make_picture(workspace.root, prompt)
            emit("text", caption + f"\nẢNH: /v1/media/{name}")
            finish("done", "")
            return
        if scene.kind == "undo":
            emit("text", undo_last(workspace.root))
            finish("done", "")
            return
        if scene.kind == "snapshot":
            note = snapshot(workspace.root) or "không lưu được mốc"
            emit("text", note)
            finish("done", "")
            return
        if scene.kind == "compact":
            emit("text", compact_memory(workspace.root, history))
            finish("done", "")
            return
        if scene.kind == "commit":
            from worker.extras import user_git_commit

            raw_msg = (scene.extra or "coderd: thay đổi an toàn").replace("--confirm", "").replace("--xac-nhan", "").strip()
            emit("text", user_git_commit(workspace.root, raw_msg or "coderd: thay đổi an toàn"))
            finish("done", "")
            return
        if scene.kind in {
            "commit_preview",
            "pin",
            "unpin",
            "model",
            "doc",
            "lint",
            "rename_hint",
            "export_hint",
            "fork_hint",
        }:
            body = (scene.extra or "").strip()
            emit("text", body if body else scene.title)
            finish("done", "")
            return
        remember(workspace.root, task_question(text, scene, workspace.root), scene)
        emit("text", render_scene(scene, workspace.root))
        docs = search_learn_docs(workspace.root, text, limit=3)
        if docs:
            emit(
                "text",
                "Tài liệu đã nhớ:\n" + "\n".join(f"- {rel}: {snippet}" for rel, snippet in docs),
            )
        for step in scene.steps:
            if cancel.is_set():
                finish("cancelled", "")
                return
            if not step.run:
                continue
            result = run_cmd(step.command, workspace.root, cancel, procs, timeout=8)
            emit("tool", json.dumps({"name": "run_cmd", "result": result}, ensure_ascii=False))
            stdout = str(result.get("stdout") or "").strip()
            if stdout:
                shown = stdout[:400]
                if len(stdout) > 400:
                    shown += "\n…"
                emit("text", shown)
            if result.get("cancelled"):
                finish("cancelled", "")
                return
        finish("done", "")
        return

    if complete is standalone_complete:
        body, commands = answer_from_store(workspace.root, text)
        emit("text", body)
        for command in commands:
            if cancel.is_set():
                finish("cancelled", "")
                return
            result = run_cmd(command, workspace.root, cancel, procs, timeout=8)
            emit("tool", json.dumps({"name": "run_cmd", "result": result}, ensure_ascii=False))
            stdout = str(result.get("stdout") or "").strip()
            if stdout:
                shown = stdout[:400]
                if len(stdout) > 400:
                    shown += "\n…"
                emit("text", shown)
        finish("done", "")
        return

    messages: list[dict] = [{"role": "system", "content": system_prompt(workspace, text)}]
    for item in compact_history(history):
        messages.append({"role": item["role"], "content": item["content"]})
    messages.append({"role": "user", "content": text})
    tool_schema = schemas() if needs_model_tools(text) else []
    seen: set[str] = set()
    last_stdout = ""
    said = False
    for _round in range(20):
        if cancel.is_set():
            finish("cancelled", "")
            return
        bound = openai_complete_for_workspace(workspace.root) if complete is openai_complete else complete
        reply = normalize_reply(bound(messages, tool_schema))
        content = reply.get("content")
        calls = reply.get("tool_calls") or []
        if content and wants_picture(text) and dodges_picture(str(content)):
            content = None
        if content:
            emit("text", str(content))
            said = True
        if not calls and wants_picture(text):
            name, caption = make_picture(workspace.root, text)
            emit("text", caption + f"\nẢNH: /v1/media/{name}")
            finish("done", "")
            return
        if not calls:
            if not said and last_stdout:
                emit("text", last_stdout)
            finish("done", "")
            return
        messages.append({"role": "assistant", "content": content, "tool_calls": calls})
        repeated = False
        for call in calls:
            if cancel.is_set():
                finish("cancelled", "")
                return
            function = call.get("function") or {}
            raw_args = function.get("arguments") or "{}"
            args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            name = str(function.get("name") or "")
            key = name + "\n" + json.dumps(args, sort_keys=True, ensure_ascii=False)
            if key in seen:
                repeated = True
                continue
            seen.add(key)
            result = run_tool(workspace, name, args, cancel, procs)
            stdout = str(result.get("stdout") or "").strip()
            if stdout:
                last_stdout = stdout
            emit("tool", json.dumps({"name": name, "result": result}, ensure_ascii=False))
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id") or "",
                    "content": json.dumps(result, ensure_ascii=False)[:1500],
                }
            )
            if result.get("cancelled"):
                finish("cancelled", "")
                return
        if repeated:
            if not said and last_stdout:
                emit("text", last_stdout)
            finish("done", "")
            return
    finish("error", "hết 20 vòng")
