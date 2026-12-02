from __future__ import annotations

import re
from pathlib import Path

from worker.adopt import fill_placeholders
from worker.commands import GROUPS, _read_group
from worker.scene import Scene, Step, _ensure_store, _load_groups, _steps_for, _stems, is_safe
from worker.use import _match_skills

_SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", "cache"}
_SKIP_FILES = {".gguf", ".pyc", ".png", ".jpg", ".jpeg", ".webp", ".mp4", ".zip"}
_SLASH = re.compile(r"^/([a-z0-9-]+)(?:\s+(.*))?$", re.I | re.S)
_GREP = re.compile(r"^(/grep|/search|tìm trong code|tìm trong file|search codebase)\s*", re.I)
_MAP = re.compile(
    r"^/(map|files)\b|bản đồ repo|cây thư mục|repo map|liệt kê workspace|danh sách file workspace",
    re.I,
)
_FIND = re.compile(r"^/(tim|lenh|ask)\b|tìm lệnh|làm sao để|howdoi|cheat\.sh|\bnavi\b", re.I)
_TOOLS = re.compile(
    r"^/(cong-cu|tools|thi-truong)\b|công cụ tương tự|các công cụ trên thị trường|"
    r"phần mềm có tính năng tương tự|liệt kê các tính năng|học tập họ|"
    r"so với aider|so với cline|open interpreter|goose recipe",
    re.I,
)

TOOLS_TEXT = """\
Coderd lấy cách làm của các công cụ độc lập trên thị trường, chạy trên máy này, không cần API thuê.

Đã học:
- Aider: `/map`, git status/diff, `/test`.
- Goose / Continue: recipe gạch chéo `/cong-cu`, `/tim`, `/grep`, `/diff`.
- Cline: kịch bản trước, chỉ chạy lệnh an toàn.
- navi / tldr / cheat.sh / howdoi: `/tim git commit` hoặc «làm sao để …».
- Cody: `/grep tên_hàm`.
- Open Interpreter / sgpt: nói tiếng Việt → ghép lệnh.
- Open WebUI / Cline: `POST /v1/chat/completions`. CLI: `python -m worker.ask`.

Đã học thêm (vừa 1.9 GB RAM):
- `/plan` rồi `/lam` (Cline / Claude).
- `/undo` mốc shadow git trước khi ghi file (Aider / Cline).
- Đọc `AGENTS.md` / `.coderd/memory.md`.
- `/tiep` việc trước; nhân bản đoạn chat (`POST /v1/sessions/{id}/fork`).
- `/giai git status --short` (explainshell local).
- Điền `{{file}}` như navi.
- `/tom-tat` ghi nhớ ngắn; lịch sử chat được rút trước khi gọi 0.5B.
- `/commit … --confirm` commit git thật (không `.coderd/`); lint trước `write_file`.
- `/ghim`, chip menu; `/model`; `/doc`; đổi tên & xuất đoạn JSON.

Không làm: Tabby/Copilot Tab (GPU), OpenHands/Devin browser-agent, MCP nặng, fine-tune 0.5B, khóa API thuê.

Chi tiết: learn/thi-truong.md. Gõ `/thi-truong`.
"""


def repo_map(root: Path, limit: int = 80) -> list[str]:
    rows: list[str] = []
    base = root.resolve()
    if not base.is_dir():
        return rows
    for path in sorted(base.rglob("*")):
        if len(rows) >= limit:
            break
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        if path.suffix.lower() in _SKIP_FILES:
            continue
        try:
            rel = path.relative_to(base).as_posix()
        except ValueError:
            continue
        rows.append(rel)
    return rows


def search_files(root: Path, query: str, limit: int = 12) -> list[tuple[str, int, str]]:
    needle = (query or "").strip()
    if len(needle) < 2:
        return []
    low = needle.lower()
    hits: list[tuple[str, int, str]] = []
    base = root.resolve()
    if not base.is_dir():
        return []
    for path in base.rglob("*"):
        if len(hits) >= limit:
            break
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file() or path.suffix.lower() in _SKIP_FILES:
            continue
        try:
            if path.stat().st_size > 200_000:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = path.relative_to(base).as_posix()
        for index, line in enumerate(text.splitlines(), 1):
            if low in line.lower():
                hits.append((rel, index, line.strip()[:120]))
                if len(hits) >= limit:
                    break
    return hits


_ROW_CACHE: dict[str, tuple[float, list[tuple[str, str, str]]]] = {}


def _command_rows(root: Path) -> list[tuple[str, str, str]]:
    folder = root / "learn" / "lenh"
    stamp = 0.0
    if folder.is_dir():
        for path in folder.glob("*.md"):
            try:
                stamp = max(stamp, path.stat().st_mtime)
            except OSError:
                continue
    key = str(folder)
    hit = _ROW_CACHE.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    rows: list[tuple[str, str, str]] = []
    for name, _title in GROUPS:
        for command, meaning, _src in _read_group(folder / f"{name}.md"):
            rows.append((name, command, meaning))
    _ROW_CACHE[key] = (stamp, rows)
    return rows


def search_commands(root: Path, query: str, limit: int = 8) -> list[tuple[int, str, str, str]]:
    needle = (query or "").strip().lower()
    if len(needle) < 2:
        return []
    _ensure_store(root)
    stop = {"làm", "sao", "để", "lệnh", "tim", "cho", "tôi", "bạn", "một", "các", "này", "phần", "mềm", "phần mềm"}
    words = [word for word in re.findall(r"[a-z0-9à-ỹ]{3,}", needle) if word not in stop]
    scored: list[tuple[int, str, str, str]] = []
    for name, command, meaning in _command_rows(root):
        blob = f"{command} {meaning}".lower()
        score = 0
        if needle and needle in blob:
            score += 10
        if command.lower().startswith(needle):
            score += 8
        for word in words:
            if word in blob:
                score += 2
        if any(ch in command for ch in ";|&`$<>()\n"):
            score -= 40
        if score > 0:
            scored.append((score, command, meaning, name))
    scored.sort(key=lambda item: (-item[0], len(item[1]), item[1]))
    seen: set[str] = set()
    rows: list[tuple[int, str, str, str]] = []
    for item in scored:
        key = item[1].lower()
        if key in seen:
            continue
        seen.add(key)
        rows.append(item)
        if len(rows) >= limit:
            break
    return rows


def _slash(text: str) -> tuple[str, str]:
    match = _SLASH.match((text or "").strip())
    if not match:
        return "", ""
    return "/" + match.group(1).lower(), (match.group(2) or "").strip()


def _find_query(text: str, rest: str) -> str:
    if rest:
        return rest
    cleaned = re.sub(
        r"^(/tim|/lenh|/ask|tìm lệnh|làm sao để|howdoi|cheat\.sh|navi)\s*",
        "",
        (text or "").strip(),
        flags=re.I,
    )
    return cleaned.strip()


def _grep_query(text: str, rest: str) -> str:
    if rest:
        return rest
    return _GREP.sub("", (text or "").strip()).strip()


def _map_scene(root: Path) -> Scene:
    files = repo_map(root)
    extra = "Bản đồ workspace (kiểu Aider), tối đa 80 file, bỏ .git/.venv:"
    if files:
        extra += "\n" + "\n".join(f"- `{name}`" for name in files)
    else:
        extra += "\n(trống)"
    extra += "\nGõ `/tim git status` để tìm lệnh, `/grep tên` để tìm trong code."
    return Scene(title="Bản đồ repo", steps=[], extra=extra)


def _search_scene(root: Path, query: str) -> Scene:
    if len(query) < 2:
        return Scene(
            title="Tìm lệnh",
            steps=[],
            extra="Gõ `/tim git commit` hoặc «làm sao để ghi commit». Kho lệnh local, kiểu navi/tldr/howdoi.",
        )
    hits = search_commands(root, query)
    groups = _load_groups(root)
    stems = _stems(root)
    steps: list[Step] = []
    lines = [f"Kết quả cho «{query}» (navi / tldr / howdoi trên kho local):"]
    for _score, command, meaning, group in hits:
        skills = _match_skills(" ".join(command.split()[:2]), stems)
        command = fill_placeholders(command, root, query)
        leftover = any(mark in command for mark in ("{{", "<file", "<path"))
        steps.append(
            Step(
                command=command,
                meaning=meaning,
                group=group,
                run=(not leftover) and is_safe(command, root),
                skill=skills[0] if skills else "",
            )
        )
        lines.append(f"- `{command}` — {meaning} — learn/lenh/{group}.md")
    if not hits:
        prefixes = [query]
        steps = _steps_for(prefixes, groups, stems, True, root, query)
        if not steps:
            lines.append("Không thấy lệnh khớp. Nói việc cụ thể hơn, ví dụ «làm sao để git pull».")
    return Scene(title="Tìm lệnh", steps=steps, extra="\n".join(lines))


def _grep_scene(root: Path, query: str) -> Scene:
    if len(query) < 2:
        return Scene(
            title="Tìm trong code",
            steps=[],
            extra="Gõ `/grep tên_hàm` — tìm chữ trong workspace, kiểu Cody, không cần GPU.",
        )
    hits = search_files(root, query)
    lines = [f"Tìm «{query}» trong workspace:"]
    if hits:
        for path, line, preview in hits:
            lines.append(f"- `{path}:{line}` — {preview}")
    else:
        lines.append("Không thấy dòng khớp.")
    return Scene(title="Tìm trong code", steps=[], extra="\n".join(lines))


def _tools_scene() -> Scene:
    return Scene(title="Công cụ trên thị trường", steps=[], extra=TOOLS_TEXT.strip())


def _thi_truong_scene(root: Path) -> Scene:
    path = root / "learn" / "thi-truong.md"
    if not path.is_file():
        return _tools_scene()
    body = path.read_text(encoding="utf-8").strip()
    cap = 12000
    if len(body) > cap:
        body = body[:cap].rstrip() + "\n\n… (đầy đủ trong `learn/thi-truong.md`)"
    return Scene(title="Phần mềm cùng kiểu — tính năng học được", steps=[], extra=body)


def plan_market(root: Path, question: str) -> Scene | None:
    text = (question or "").strip()
    if not text:
        return None
    cmd, rest = _slash(text)
    low = text.lower()
    if cmd in {"/map", "/files"} or (_MAP.search(low) and cmd not in {"/tim", "/lenh", "/ask", "/grep"}):
        _ensure_store(root)
        return _map_scene(root)
    if cmd in {"/tim", "/lenh", "/ask"} or _FIND.search(low):
        return _search_scene(root, _find_query(text, rest))
    if cmd in {"/grep", "/search"} or _GREP.search(low):
        return _grep_scene(root, _grep_query(text, rest))
    if cmd == "/thi-truong":
        return _thi_truong_scene(root)
    if cmd in {"/cong-cu", "/tools"} or (
        _TOOLS.search(low) and cmd not in {"/thi-truong"}
    ):
        return _tools_scene()
    if cmd == "/test":
        _ensure_store(root)
        groups = _load_groups(root)
        stems = _stems(root)
        return Scene(title="Chạy bài kiểm thử", steps=_steps_for(["python3 -m pytest"], groups, stems, True, root))
    if cmd == "/diff":
        _ensure_store(root)
        groups = _load_groups(root)
        stems = _stems(root)
        return Scene(
            title="Xem chỗ đã đổi",
            steps=_steps_for(["git status --short", "git diff --stat"], groups, stems, True, root),
        )
    return None
