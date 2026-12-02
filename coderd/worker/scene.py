from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from worker.commands import GROUPS, SEED, _GLOSS, _read_group, gloss, group_of, seed_commands
from worker.use import _how, _match_skills, _stems

_WRITE = re.compile(
    r"tạo\s+\S+\.py|hello\.py|ghi file|viết file|tạo file|in\s*2\s*\+\s*2|\bsleep\b",
    re.I,
)
_COUNT = re.compile(r"bao nhiêu|đếm|how many", re.I)
_INDEX = re.compile(r"mục lục|muc-luc|những nhóm|các nhóm|dung\.md", re.I)
_HELP = re.compile(
    r"^/help\b|làm được gì|giúp gì|hướng dẫn dùng|hoạt động độc lập|không cần pc|chạy độc lập|dùng như nào",
    re.I,
)
_STATUS = re.compile(r"^/status\b|tình trạng máy|máy sẵn sàng|model còn không|độc lập không", re.I)
_SAFE_HEADS = (
    "git status",
    "git diff",
    "git log",
    "git fetch",
    "git branch",
    "git show",
    "git remote",
    "ls",
    "pwd",
    "docker ps",
    "df",
    "du ",
    "free",
    "uname",
    "ps ",
    "python3 -m pytest",
    "python3 --version",
    "pytest",
    "date",
    "whoami",
)
_CHAINS = (
    (
        ("file đã đổi", "những file đã đổi", "chỗ đã sửa", "đã sửa gì", "xem git", "git status"),
        ("git status --short", "git diff --stat"),
        "Xem chỗ đã đổi",
    ),
    (
        ("ghi một mốc", "tạo commit", "commit thay đổi"),
        ("git status --short",),
        "Xem trước khi commit — dùng `/commit <tin nhắn> --confirm` để commit thật.",
    ),
    (
        ("đẩy lên", "git push", "đẩy commit", "đã đẩy lên vps"),
        ("git status --short", "git log -1 --oneline"),
        "Xem git trước khi đẩy. Đẩy thật không tự chạy.",
    ),
    (
        ("kéo về", "git pull", "kéo commit"),
        ("git fetch", "git status --short"),
        "Lấy thông tin từ remote. git pull không tự chạy.",
    ),
    (
        ("kiểm thử", "chạy pytest", "chạy test", "pytest"),
        ("python3 -m pytest",),
        "Chạy bài kiểm thử",
    ),
    (
        ("môi trường python", "tạo venv", "venv"),
        ("python3 -m venv .venv", "python3 -m pip install -r requirements.txt"),
        "Tạo môi trường Python",
    ),
    (
        ("cài gói python", "pip install", "cài pip"),
        ("python3 -m pip install -r requirements.txt", "pip freeze"),
        "Cài gói Python",
    ),
    (
        ("docker ps", "liệt kê container", "xem container", "dùng docker"),
        ("docker ps",),
        "Liệt kê container",
    ),
    (
        ("liệt kê file", "liệt kê thư mục", "xem thư mục", "ls -la"),
        ("ls -la", "pwd"),
        "Liệt kê file",
    ),
    (
        ("phiên bản python", "python --version", "python version"),
        ("python3 --version",),
        "Xem phiên bản Python",
    ),
    (
        ("dung lượng đĩa", "còn trống đĩa", "xem đĩa", "df -h"),
        ("df -h",),
        "Xem dung lượng đĩa",
    ),
    (
        ("bộ nhớ ram", "còn ram", "xem ram", "free -h"),
        ("free -h",),
        "Xem bộ nhớ",
    ),
)


@dataclass
class Step:
    command: str
    meaning: str
    group: str
    run: bool
    skill: str = ""


@dataclass
class Scene:
    title: str
    steps: list[Step]
    extra: str = ""
    kind: str = ""


def needs_model_tools(question: str) -> bool:
    text = question or ""
    if _WRITE.search(text):
        return True
    low = text.lower()
    return bool(re.search(r"tạo |viết |ghi file|hello|\.py|làm |sửa |chạy ", low))


def is_safe(command: str, root: Path | None = None) -> bool:
    from worker.adopt import denied, extra_safe  # circular: adopt imports is_safe

    low = " ".join((command or "").strip().lower().split())
    if not low or denied(command):
        return False
    # shell=True: từ chối nối lệnh, thay thế và chuyển hướng.
    if any(ch in low for ch in ";|&`$<>()\n"):
        return False
    for head in _SAFE_HEADS:
        if head == "ls":
            if low == "ls" or low.startswith("ls ") or low.startswith("ls-"):
                return True
            continue
        head_s = head.strip()
        if low == head_s or low.startswith(head_s + " "):
            return True
    return extra_safe(command, root)


def _has_term(text: str, term: str) -> bool:
    if not term:
        return False
    if len(term) <= 3:
        return re.search(rf"(^|\s){re.escape(term)}(\s|$)", text) is not None
    return term in text


def _load_groups(root: Path) -> dict[str, list[tuple[str, str, str]]]:
    folder = root / "learn" / "lenh"
    return {name: _read_group(folder / f"{name}.md") for name, _title in GROUPS}


def _ensure_store(root: Path) -> None:
    if not (root / "learn" / "lenh" / "muc-luc.md").is_file():
        seed_commands(root)


def command_counts(root: Path) -> list[tuple[str, str, int]]:
    rows: list[tuple[str, str, int]] = []
    folder = root / "learn" / "lenh"
    for name, title in GROUPS:
        rows.append((name, title, len(_read_group(folder / f"{name}.md"))))
    return rows


def _usable(command: str) -> bool:
    if not command:
        return False
    return len(command) <= 120


def _pick(prefix: str, groups: dict[str, list[tuple[str, str, str]]]) -> tuple[str, str, str]:
    meaning = gloss(prefix)
    group = group_of(prefix) or group_of(prefix + " x")
    if group_of(prefix) and _usable(prefix):
        return prefix, meaning, group
    low = prefix.lower()
    best = ""
    best_text = ""
    if group:
        for command, text, _src in groups.get(group) or []:
            if not _usable(command) or not command.lower().startswith(low):
                continue
            if not best or len(command) < len(best):
                best = command
                best_text = text
    if best:
        return best, best_text or meaning, group
    for item in SEED:
        if item.lower().startswith(low) and _usable(item):
            return item, gloss(item) or meaning, group_of(item) or group
    return prefix, meaning, group


def _score_gloss(text: str) -> list[tuple[int, str, str]]:
    scored: list[tuple[int, str, str]] = []
    for prefix, meaning in _GLOSS:
        score = 0
        low_meaning = meaning.lower()
        low_prefix = prefix.strip().lower()
        if low_meaning and low_meaning in text:
            score += 6
        if low_prefix and low_prefix in text:
            score += 5
        for word in re.findall(
            r"[a-zàáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]{4,}",
            low_meaning,
        ):
            if word in text:
                score += 1
        if score:
            scored.append((score, prefix, meaning))
    scored.sort(key=lambda item: (-item[0], item[2]))
    return scored


def _count_scene(root: Path) -> Scene:
    rows = command_counts(root)
    total = sum(count for _name, _title, count in rows)
    lines = [f"Hiện có {total} câu lệnh đã gom, chia theo nhóm:"]
    for name, title, count in rows:
        lines.append(f"- {title}: {count} — `learn/lenh/{name}.md`")
    lines.append("Nói việc cần làm bằng tiếng Việt, tôi tự tìm lệnh và ghép kịch bản.")
    return Scene(title="Kho câu lệnh", steps=[], extra="\n".join(lines))


def _help_scene() -> Scene:
    lines = [
        "Máy này chạy độc lập: hub, kho lệnh và kịch bản tiếng Việt trên cùng một máy.",
        "Không cần PC, không cần API thuê. Model local chỉ dùng khi ghi file hoặc việc chưa có kịch bản.",
        "Nói việc lập trình bằng tiếng Việt, tôi tự tìm lệnh trong learn/lenh/ và ghép kịch bản.",
        "Lấy cách Aider/Goose/navi/Cody: `/map`, `/tim git commit`, `/grep tên`, `/cong-cu`, `/thi-truong`, `/test`, `/doc`.",
        "`/plan` `/lam` `/undo` `/tiep` `/giai` `/tom-tat`; `/anh` vẽ hình; `/commit` git thật; `/ghim`; `/model`.",
        "Nhân bản đoạn: nút trên menu. Công cụ khác trỏ `POST /v1/chat/completions`. CLI: `python -m worker.ask`.",
    ]
    return Scene(title="Chạy độc lập", steps=[], extra="\n".join(lines))


def _status_scene(root: Path) -> Scene:
    rows = command_counts(root)
    total = sum(count for _name, _title, count in rows)
    lines = [
        "Hub trả lời trên máy này, không chờ PC.",
        f"Kho lệnh local: {total} câu, {len(rows)} nhóm.",
        "Model local chỉ cần khi việc chưa có kịch bản hoặc khi ghi file.",
    ]
    return Scene(title="Tình trạng máy", steps=[], extra="\n".join(lines))


def _index_scene(root: Path) -> Scene:
    rows = command_counts(root)
    total = sum(count for _name, _title, count in rows)
    lines = [f"Mục lục {len(rows)} nhóm, {total} lệnh. Mở đúng một file nhóm khi cần."]
    for name, title, count in rows:
        lines.append(f"- `{name}.md` — {title} ({count})")
    return Scene(title="Mục lục lệnh", steps=[], extra="\n".join(lines))


def _steps_for(
    prefixes: list[str],
    groups: dict[str, list[tuple[str, str, str]]],
    stems: list[str],
    run_ok: bool,
    root: Path | None = None,
    question: str = "",
) -> list[Step]:
    from worker.adopt import fill_placeholders  # circular: adopt imports Step

    steps: list[Step] = []
    seen: set[str] = set()
    for prefix in prefixes:
        command, meaning, group = _pick(prefix, groups)
        if root is not None:
            command = fill_placeholders(command, root, question)
        key = command.lower()
        if not command or key in seen:
            continue
        seen.add(key)
        leftover = any(mark in command for mark in ("{{", "<file", "<path"))
        skills = _match_skills(" ".join(command.split()[:2]), stems)
        steps.append(
            Step(
                command=command,
                meaning=meaning,
                group=group,
                run=run_ok and (not leftover) and is_safe(command, root),
                skill=skills[0] if skills else "",
            )
        )
    return steps


def _plan_core(root: Path, question: str) -> Scene | None:
    text = (question or "").strip()
    if not text or _WRITE.search(text):
        return None
    from worker.page import wants_demo
    from worker.picture import wants_picture

    if re.search(r"^/kho\b|kho đã học|những gói đã học", text, re.I):
        return _count_scene(root)
    if wants_demo(text):
        return Scene(title="Tạo giao diện", steps=[], extra=text, kind="page")
    if wants_picture(text):
        return Scene(title="Tạo ảnh", steps=[], extra=text, kind="image")
    from worker.market import plan_market

    market = plan_market(root, text)
    if market is not None:
        return market
    low = text.lower()
    short = len(low) < 8 and not text.startswith("/")
    if short and not any(meaning.lower() == low for _prefix, meaning in _GLOSS):
        return None
    _ensure_store(root)
    groups = _load_groups(root)
    stems = _stems(root)
    if _HELP.search(low):
        return _help_scene()
    if _STATUS.search(low):
        return _status_scene(root)
    if _COUNT.search(low) and ("lệnh" in low or "command" in low):
        return _count_scene(root)
    if _INDEX.search(low):
        return _index_scene(root)
    for keys, prefixes, title in _CHAINS:
        if any(key in low for key in keys):
            return Scene(title=title, steps=_steps_for(list(prefixes), groups, stems, True, root, text))
    scored = _score_gloss(low)
    prefixes: list[str] = []
    seen: set[str] = set()
    for score, prefix, _meaning in scored:
        if score < 6 and not (score >= 5 and prefix.strip().lower() in low):
            continue
        key = prefix.strip().lower()
        if key in seen:
            continue
        seen.add(key)
        prefixes.append(prefix)
        if len(prefixes) >= 6:
            break
    if prefixes:
        title = scored[0][2] if scored else "Kịch bản lệnh"
        return Scene(title=title, steps=_steps_for(prefixes, groups, stems, True, root, text))
    group_hits: list[str] = []
    for name, title in GROUPS:
        label = title.split("—")[0].strip().lower()
        if _has_term(low, name) or (len(label) >= 4 and label in low):
            group_hits.append(name)
    if len(group_hits) == 1:
        name = group_hits[0]
        title = dict(GROUPS)[name]
        rows = groups.get(name) or []
        steps: list[Step] = []
        for command, meaning, _src in rows[:5]:
            skills = _match_skills(command, stems)
            steps.append(
                Step(
                    command=command,
                    meaning=meaning,
                    group=name,
                    run=is_safe(command, root),
                    skill=skills[0] if skills else "",
                )
            )
        if steps:
            return Scene(title=title.split("—")[0].strip(), steps=steps)
    return None


def plan_scene(root: Path, question: str) -> Scene | None:
    from worker.adopt import wrap_plan  # circular: adopt imports Scene

    return wrap_plan(root, question, _plan_core)


def render_scene(scene: Scene, root: Path | None = None) -> str:
    parts: list[str] = []
    if scene.title:
        parts.append("Kịch bản: " + scene.title)
    if scene.extra:
        parts.append(scene.extra.strip())
    if root is not None and (scene.steps or scene.kind in {"plan", "act"}):
        from worker.adopt import project_rules  # circular: adopt imports Scene

        rules = project_rules(root, 400)
        if rules:
            parts.append("Quy tắc dự án:\n" + rules)
    if scene.steps:
        numbered: list[str] = []
        for index, step in enumerate(scene.steps, 1):
            bit = f"{index}. `{step.command}`"
            if step.meaning:
                bit += f" — {step.meaning}"
            if step.group:
                bit += f" — learn/lenh/{step.group}.md"
            if step.skill:
                bit += f" — learn/the/{step.skill}.md"
                how = _how(root, step.skill) if root is not None else ""
                tokens = step.command.lower().split()[:2]
                if how and any(token in how.lower() for token in tokens if len(token) >= 3):
                    bit += f" — {how}"
            numbered.append(bit)
        parts.append("\n".join(numbered))
        if any(step.run for step in scene.steps):
            parts.append("Tôi chạy bước an toàn.")
    return "\n\n".join(parts).rstrip() + "\n"
