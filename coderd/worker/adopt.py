from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Callable

from worker.commands import GROUPS, _read_group
from worker.extras import (
    clear_model_config,
    format_model_status,
    lint_workspace_file,
    pin_add,
    pin_remove,
    render_doc_search,
    set_model_config,
)
from worker.scene import Scene, Step, is_safe

Planner = Callable[[Path, str], Scene | None]

_SLASH = re.compile(r"^/([a-z0-9-]+)(?:\s+(.*))?$", re.I | re.S)
_PLAN_LEAD = re.compile(r"^(lập kế hoạch|chỉ lập kế hoạch|đừng chạy)\s+", re.I)
_EXPLAIN_LEAD = re.compile(r"^(giải thích lệnh|giải thích cờ)\s+", re.I)
_PLACE = re.compile(r"\{\{[^}]+\}\}|<(?:file|path|filename|dir|thư mục|tên file)[^>]*>", re.I)
_RULE_FILES = (
    "AGENTS.md",
    "CLAUDE.md",
    ".goosehints",
    ".coderd/memory.md",
    ".coderd/hints.md",
)
_DENY = (
    "rm -rf",
    "rm -r ",
    "sudo ",
    "mkfs",
    "dd if=",
    "wget ",
    "curl ",
    "chmod 777",
    "shutdown",
    "reboot",
    "mkfs.",
    ":(){",
    "drop table",
    "> /dev/",
    "format ",
)
_FLAGS = {
    ("git", "--short"): "gọn, một dòng mỗi file",
    ("git", "--stat"): "thống kê số dòng đổi",
    ("git", "-m"): "tin nhắn commit",
    ("git", "-am"): "add file đã theo dõi rồi commit với tin nhắn",
    ("git", "-a"): "đưa mọi file đã theo dõi vào commit",
    ("git", "--hard"): "đưa working tree về đúng commit",
    ("ls", "-l"): "chi tiết quyền, kích thước, ngày",
    ("ls", "-a"): "gồm file ẩn",
    ("ls", "-la"): "chi tiết và file ẩn",
    ("df", "-h"): "dung lượng đọc được (K/M/G)",
    ("free", "-h"): "RAM đọc được",
    ("python3", "-m"): "chạy module",
    ("head", "-n"): "in N dòng đầu",
    ("wc", "-l"): "đếm dòng",
}


def _slash(text: str) -> tuple[str, str]:
    match = _SLASH.match((text or "").strip())
    if not match:
        return "", ""
    return "/" + match.group(1).lower(), (match.group(2) or "").strip()


def _coderd(root: Path) -> Path:
    folder = root / ".coderd"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def denied(command: str) -> bool:
    low = " ".join((command or "").strip().lower().split())
    if not low:
        return True
    return any(token in low for token in _DENY)


def extra_safe(command: str, root: Path | None) -> bool:
    if root is None:
        return False
    allow = root / ".coderd" / "allow.txt"
    if not allow.is_file():
        return False
    low = " ".join((command or "").strip().lower().split())
    for raw in allow.read_text(encoding="utf-8", errors="replace").splitlines():
        prefix = raw.strip().lower()
        if not prefix or prefix.startswith("#"):
            continue
        if low == prefix or low.startswith(prefix + " "):
            return True
    return False


def project_rules(root: Path, limit: int = 700) -> str:
    parts: list[str] = []
    used = 0
    for rel in _RULE_FILES:
        if used >= limit:
            break
        path = root / rel
        if not path.is_file():
            continue
        body = path.read_text(encoding="utf-8", errors="replace").strip()
        if not body:
            continue
        chunk = f"{rel}:\n{body}"[: max(80, limit - used)]
        parts.append(chunk)
        used += len(chunk)
    return "\n\n".join(parts).strip()[:limit]


def pick_file(root: Path, question: str = "") -> str:
    from worker.market import repo_map

    files = repo_map(root, limit=40)
    low = (question or "").lower()
    for name in files:
        base = Path(name).name.lower()
        if base and base in low:
            return name
        if name.lower() in low:
            return name
    for name in files:
        if name.endswith(".py") and not name.startswith("learn/"):
            return name
    if files:
        return files[0]
    return ""


def fill_placeholders(command: str, root: Path, question: str = "") -> str:
    text = command or ""
    if not _PLACE.search(text):
        return text
    chosen = pick_file(root, question)

    def repl(match: re.Match[str]) -> str:
        token = match.group(0).lower()
        if "dir" in token or "thư mục" in token:
            return "."
        return chosen or match.group(0)

    return _PLACE.sub(repl, text)


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")


def _read_json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def scene_to_data(question: str, scene: Scene) -> dict:
    return {
        "question": question,
        "title": scene.title,
        "extra": scene.extra,
        "kind": scene.kind,
        "steps": [
            {
                "command": step.command,
                "meaning": step.meaning,
                "group": step.group,
                "skill": step.skill,
            }
            for step in scene.steps
        ],
    }


def data_to_scene(data: dict, root: Path | None = None, run: bool = False) -> Scene:
    steps: list[Step] = []
    for item in data.get("steps") or []:
        command = str(item.get("command") or "")
        if root is not None:
            command = fill_placeholders(command, root, str(data.get("question") or ""))
        steps.append(
            Step(
                command=command,
                meaning=str(item.get("meaning") or ""),
                group=str(item.get("group") or ""),
                run=bool(run) and is_safe(command, root),
                skill=str(item.get("skill") or ""),
            )
        )
    return Scene(
        title=str(data.get("title") or "Kịch bản"),
        steps=steps,
        extra=str(data.get("extra") or ""),
        kind=str(data.get("kind") or ""),
    )


_SKIP_LAST = {
    "commit",
    "commit_preview",
    "pin",
    "unpin",
    "model",
    "doc",
    "lint",
    "rename_hint",
    "export_hint",
    "fork_hint",
}


def remember(root: Path, question: str, scene: Scene) -> None:
    folder = _coderd(root)
    payload = scene_to_data(question, scene)
    if scene.kind not in _SKIP_LAST:
        _write_json(folder / "last.json", payload)
    if scene.kind == "plan" or scene.steps:
        _write_json(folder / "plan.json", payload)


def load_last(root: Path) -> dict | None:
    return _read_json(_coderd(root) / "last.json")


def load_plan(root: Path) -> dict | None:
    return _read_json(_coderd(root) / "plan.json")


def _shadow_env(root: Path) -> dict[str, str]:
    gitdir = root / ".coderd" / "git"
    env = os.environ.copy()
    env["GIT_DIR"] = str(gitdir)
    env["GIT_WORK_TREE"] = str(root.resolve())
    return env


def _ensure_shadow(root: Path) -> dict[str, str]:
    gitdir = root / ".coderd" / "git"
    env = _shadow_env(root)
    if not (gitdir / "HEAD").exists():
        gitdir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "--bare", str(gitdir)], check=True, capture_output=True)
        exclude = gitdir / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        extra = exclude.read_text(encoding="utf-8", errors="replace") if exclude.is_file() else ""
        if ".coderd/git/" not in extra:
            exclude.write_text(extra + ".coderd/git/\nlearn/cache/\n", encoding="utf-8")
        subprocess.run(
            ["git", "config", "user.email", "coderd@localhost"],
            cwd=str(root),
            env=env,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "coderd"],
            cwd=str(root),
            env=env,
            check=True,
            capture_output=True,
        )
    return env


def snapshot(root: Path) -> str:
    try:
        env = _ensure_shadow(root)
        subprocess.run(["git", "add", "-A"], cwd=str(root), env=env, check=False, capture_output=True)
        result = subprocess.run(
            ["git", "commit", "-m", "coderd checkpoint", "--allow-empty"],
            cwd=str(root),
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            return ""
        return "đã lưu mốc"
    except OSError:
        return ""


def undo_last(root: Path) -> str:
    gitdir = root / ".coderd" / "git"
    if not (gitdir / "HEAD").exists():
        return "Chưa có mốc để hoàn tác. Máy tự lưu mốc trước khi ghi file."
    env = _shadow_env(root)
    head = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD"],
        cwd=str(root),
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    if head.returncode != 0:
        return "Chưa có mốc để hoàn tác."
    result = subprocess.run(
        ["git", "reset", "--hard", "HEAD"],
        cwd=str(root),
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()[:200]
        return "Không hoàn tác được" + (": " + err if err else ".")
    return "Đã hoàn tác về mốc gần nhất (shadow git, không đụng lịch sử git của bạn)."


def explain_command(root: Path, command: str) -> str:
    text = " ".join((command or "").split())
    if len(text) < 2:
        return "Gõ `/giai git status --short` — giải thích cờ từ kho local, không gọi mạng."
    tokens = text.split()
    head = tokens[0].lower()
    flags = [token for token in tokens[1:] if token.startswith("-")]
    lines = [f"Lệnh: `{text}`"]
    folder = root / "learn" / "lenh"
    blob = ""
    if folder.is_dir():
        for name, _title in GROUPS:
            for stored, meaning, _src in _read_group(folder / f"{name}.md"):
                if stored.lower().startswith(head):
                    blob += f" {stored} {meaning}"
                    if stored.lower() == text.lower() and meaning:
                        lines.append("Kho lệnh: " + meaning)
    for flag in flags:
        key = (head, flag)
        note = _FLAGS.get(key)
        if not note:
            for (prog, known), meaning in _FLAGS.items():
                if prog == head and (flag == known or flag.startswith(known)):
                    note = meaning
                    break
        if not note and blob:
            low = blob.lower()
            if flag.lower() in low:
                note = "có trong kho lệnh local"
        lines.append(f"- `{flag}` — {note or 'không thấy trong kho local'}")
    if not flags:
        lines.append("Không có cờ. Dùng `/tim " + head + "` để xem biến thể.")
    return "\n".join(lines)


def compact_history(history: list[dict] | None) -> list[dict]:
    items = [
        item
        for item in (history or [])
        if item.get("role") in {"user", "assistant"} and str(item.get("content") or "").strip()
    ]
    trimmed = [{"role": str(item["role"]), "content": str(item.get("content") or "")[:400]} for item in items]
    if len(trimmed) <= 4:
        return trimmed
    older = trimmed[:-4]
    blob = " | ".join(item["content"][:80] for item in older)[:400]
    return [{"role": "user", "content": "Tóm tắt trước: " + blob}] + trimmed[-4:]


def compact_memory(root: Path, history: list[dict] | None = None) -> str:
    last = load_last(root) or {}
    lines = ["# Nhớ ngắn"]
    question = str(last.get("question") or "").strip()
    title = str(last.get("title") or "").strip()
    if question:
        lines.append("- Việc trước: " + question[:160])
    if title:
        lines.append("- Kịch bản: " + title[:80])
    for item in compact_history(history)[-6:]:
        role = "Người" if item.get("role") == "user" else "Máy"
        lines.append(f"- {role}: {str(item.get('content') or '')[:120]}")
    rules = project_rules(root, 400)
    if rules:
        lines.append("- Quy tắc còn hiệu lực, xem AGENTS.md / .coderd/memory.md.")
    text = "\n".join(lines).strip()[:1800] + "\n"
    path = _coderd(root) / "memory.md"
    path.write_text(text, encoding="utf-8")
    return "Đã ghi nhớ ngắn vào `.coderd/memory.md` (cửa sổ 0.5B chỉ 2048 token):\n" + text


def _freeze_plan(scene: Scene) -> Scene:
    scene.kind = "plan"
    for step in scene.steps:
        step.run = False
    note = "Chưa chạy. Gõ `/lam` hoặc «làm» để chạy bước an toàn."
    scene.extra = (scene.extra.strip() + "\n" + note).strip() if scene.extra else note
    return scene


def task_question(text: str, scene: Scene, root: Path) -> str:
    raw = (text or "").strip()
    cmd, rest = _slash(raw)
    if scene.kind == "plan" and rest:
        return rest
    if scene.kind == "plan":
        stripped = _PLAN_LEAD.sub("", raw).strip()
        return stripped or raw
    if cmd in {"/lam", "/act", "/tiep", "/continue", "/undo", "/rewind", "/tom-tat", "/compact"}:
        last = load_last(root)
        if last and last.get("question"):
            return str(last["question"])
    if rest and cmd:
        return rest
    return raw


def wrap_plan(root: Path, question: str, core: Planner) -> Scene | None:
    text = (question or "").strip()
    if not text:
        return None
    cmd, rest = _slash(text)
    low = text.lower()
    if cmd in {"/plan", "/ke-hoach"} or _PLAN_LEAD.search(text):
        inner = rest if cmd else _PLAN_LEAD.sub("", text).strip()
        if not inner:
            return Scene(
                title="Lập kế hoạch",
                steps=[],
                extra="Gõ `/plan xem những file đã đổi` rồi `/lam`.",
                kind="plan",
            )
        scene = core(root, inner)
        if scene is None:
            return Scene(
                title="Lập kế hoạch",
                steps=[],
                extra="Chưa ghép được kịch bản cho: " + inner,
                kind="plan",
            )
        return _freeze_plan(scene)
    if cmd in {"/lam", "/act"} or low in {"làm", "làm đi", "chạy kịch bản"}:
        data = load_plan(root)
        if data is None:
            return Scene(
                title="Chạy kịch bản",
                steps=[],
                extra="Chưa có kịch bản. Gõ `/plan xem những file đã đổi` trước.",
                kind="act",
            )
        scene = data_to_scene(data, root, run=True)
        scene.kind = "act"
        leftover = (scene.extra or "").replace("Chưa chạy. Gõ `/lam` hoặc «làm» để chạy bước an toàn.", "").strip()
        scene.extra = "Chạy kịch bản đã lập." + (("\n" + leftover) if leftover else "")
        return scene
    if cmd in {"/undo", "/rewind"} or low in {"hoàn tác", "undo"}:
        return Scene(title="Hoàn tác", steps=[], extra="Đưa file về mốc trước lần ghi gần nhất.", kind="undo")
    if cmd in {"/moc", "/checkpoint"}:
        return Scene(title="Lưu mốc", steps=[], extra="Lưu snapshot shadow git.", kind="snapshot")
    if cmd in {"/tiep", "/continue"} or low in {"tiếp", "tiếp tục"}:
        last = load_last(root)
        inner = str((last or {}).get("question") or "").strip()
        if not inner:
            return Scene(
                title="Việc trước",
                steps=[],
                extra="Chưa có việc trước. Nói việc cần làm bằng tiếng Việt.",
                kind="",
            )
        scene = core(root, inner)
        if scene is None:
            return Scene(title="Việc trước", steps=[], extra="Không ghép lại được: " + inner)
        scene.extra = (("Tiếp: " + inner + "\n" + scene.extra).strip() if scene.extra else "Tiếp: " + inner)
        return scene
    if cmd in {"/giai", "/explain"} or _EXPLAIN_LEAD.search(text):
        query = rest if cmd else _EXPLAIN_LEAD.sub("", text).strip()
        return Scene(title="Giải thích lệnh", steps=[], extra=explain_command(root, query), kind="explain")
    if cmd in {"/tom-tat", "/compact"} or low in {"tóm tắt", "tóm tắt ngữ cảnh"}:
        return Scene(title="Tóm tắt", steps=[], extra="Ghi nhớ ngắn vào .coderd/memory.md.", kind="compact")
    if cmd in {"/nhan-ban", "/fork"}:
        return Scene(
            title="Nhân bản đoạn chat",
            steps=[],
            extra="Bấm «Nhân bản đoạn này» trên menu, hoặc POST /v1/sessions/{id}/fork.",
            kind="fork_hint",
        )
    if cmd in {"/commit", "/ghi-commit", "/luu-git"} or low in {"ghi commit git", "commit thật", "ghi commit"}:
        raw_msg = rest if cmd else ""
        if not raw_msg and low in {"ghi commit git", "commit thật", "ghi commit"}:
            raw_msg = ""
        msg = " ".join(raw_msg.split())[:200] or "coderd: thay đổi an toàn"
        confirm = "--confirm" in msg or "--xac-nhan" in msg
        msg = msg.replace("--confirm", "").replace("--xac-nhan", "").strip() or "coderd: thay đổi an toàn"
        if not confirm:
            return Scene(
                title="Commit git (cần xác nhận)",
                steps=[],
                extra=(
                    f"Tin nhắn dự kiến: `{msg}`\n"
                    f"Gõ lần 2: `/commit {msg} --confirm` để commit thật "
                    f"(không ghi `.coderd/`). Hoàn tác file: `/undo` (shadow git)."
                ),
                kind="commit_preview",
            )
        return Scene(title="Commit git", steps=[], extra=msg, kind="commit")
    if cmd in {"/ghim", "/pin"}:
        return Scene(title="Ghim lệnh", steps=[], extra=pin_add(root, rest), kind="pin")
    if cmd in {"/bo-ghim", "/unpin"}:
        return Scene(title="Bỏ ghim", steps=[], extra=pin_remove(root, rest), kind="unpin")
    model_pick = ""
    if cmd in {"/model"}:
        model_pick = rest
    elif re.match(r"^đổi model\s+\S+", low):
        model_pick = re.sub(r"^đổi model\s+", "", text, count=1, flags=re.I).strip()
    if cmd in {"/model"} or low.startswith("đổi model"):
        if not model_pick or model_pick.lower() in {"?", "mac-dinh", "default"}:
            if model_pick and model_pick.lower() in {"mac-dinh", "default"}:
                return Scene(title="Model", steps=[], extra=clear_model_config(root), kind="model")
            return Scene(title="Model", steps=[], extra=format_model_status(root), kind="model")
        return Scene(title="Model", steps=[], extra=set_model_config(root, model_pick), kind="model")
    if cmd in {"/doc", "/tim-tai-lieu", "/rag"} or low.startswith("tìm tài liệu"):
        query = rest if cmd else re.sub(r"^tìm tài liệu\s*", "", text, flags=re.I).strip()
        return Scene(
            title="Tài liệu learn/",
            steps=[],
            extra=render_doc_search(root, query),
            kind="doc",
        )
    if cmd in {"/lint", "/kiem-tra"}:
        path = rest or "."
        return Scene(
            title="Kiểm tra file",
            steps=[],
            extra=lint_workspace_file(root, path),
            kind="lint",
        )
    if cmd in {"/doi-ten"}:
        return Scene(
            title="Đổi tên đoạn chat",
            steps=[],
            extra="Bấm ✎ cạnh tên đoạn trên menu, hoặc PATCH /v1/sessions/{id} với {\"title\":\"…\"}.",
            kind="rename_hint",
        )
    if cmd in {"/xuat", "/export"}:
        return Scene(
            title="Xuất JSON",
            steps=[],
            extra="Bấm «Xuất đoạn» trên menu, hoặc GET /v1/sessions/{id}/export.",
            kind="export_hint",
        )
    return core(root, text)
