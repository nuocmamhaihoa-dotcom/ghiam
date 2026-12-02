from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

_PIN_CAP = 12
_MODEL_ALLOW = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,120}$")
_MODEL_HEAVY = re.compile(r"(?:^|:)7b(?:$|[-:._])", re.I)
_SLASH = re.compile(r"^/([a-z0-9-]+)(?:\s+(.*))?$", re.I | re.S)
_LEARN_INDEX: dict[str, tuple[float, list[tuple[str, float, str]]]] = {}


def _parse_slash(text: str) -> tuple[str, str]:
    match = _SLASH.match((text or "").strip())
    if not match:
        return "", ""
    return "/" + match.group(1).lower(), (match.group(2) or "").strip()


def _coderd(root: Path) -> Path:
    folder = root / ".coderd"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _read_json(path: Path) -> dict | list | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")


def _pin_lock(root: Path):
    lock_path = _coderd(root) / "pins.lock"
    handle = open(lock_path, "a+", encoding="utf-8")
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    return handle


def _release_pin_lock(handle) -> None:
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _lint_path(root: Path, path: Path) -> str:
    if not path.is_file():
        return ""
    suffix = path.suffix.lower()
    if suffix == ".py":
        if shutil.which("ruff"):
            proc = subprocess.run(
                ["ruff", "check", "--quiet", str(path)],
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=15,
            )
            if proc.returncode != 0 and (proc.stdout or proc.stderr):
                return (proc.stdout or proc.stderr).strip()[:800]
        proc = subprocess.run(
            ["python3", "-m", "py_compile", str(path)],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0:
            return (proc.stderr or proc.stdout or "lỗi cú pháp").strip()[:400]
        return ""
    if suffix in {".js", ".jsx", ".ts", ".tsx"}:
        if not shutil.which("eslint"):
            return ""
        proc = subprocess.run(
            ["eslint", "--max-warnings", "0", str(path)],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=20,
        )
        if proc.returncode != 0 and (proc.stdout or proc.stderr):
            return (proc.stdout or proc.stderr).strip()[:800]
        return ""
    return ""


def lint_before_write(root: Path, rel_path: str) -> str:
    path = root / rel_path
    return _lint_path(root, path)


def lint_content_before_write(root: Path, rel_path: str, content: str) -> str:
    suffix = Path(rel_path).suffix.lower()
    if suffix not in {".py", ".js", ".jsx", ".ts", ".tsx"}:
        return ""
    tmp_dir = _coderd(root) / "lint-tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(suffix=suffix or ".txt", dir=str(tmp_dir))
    tmp_path = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        return _lint_path(root, tmp_path)
    finally:
        tmp_path.unlink(missing_ok=True)


def lint_workspace_file(root: Path, rel_path: str) -> str:
    try:
        target = (root / rel_path).resolve()
        if root.resolve() not in target.parents and target != root.resolve():
            return "ngoài workspace"
        if not target.is_file():
            return "không phải file"
        issue = lint_before_write(root, rel_path)
        return issue or "Không báo lỗi (ruff/eslint/py_compile tùy loại file)."
    except OSError as exc:
        return str(exc)[:200]


def commit_allowed(root: Path) -> bool:
    from worker.adopt import extra_safe

    allow = root / ".coderd" / "allow.txt"
    if not allow.is_file():
        return True
    return extra_safe("git commit", root) or extra_safe("git", root)


def user_git_commit(root: Path, message: str) -> str:
    msg = " ".join((message or "").split())[:200] or "coderd: thay đổi an toàn"
    if not (root / ".git").exists():
        return "Workspace chưa có git."
    if not commit_allowed(root):
        return (
            "Commit bị chặn: thêm dòng `git commit` (hoặc tiền tố lệnh) vào `.coderd/allow.txt` "
            "hoặc xóa file allow để dùng mặc định."
        )
    status = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if status.returncode != 0:
        return (status.stderr or status.stdout or "git status lỗi").strip()[:300]
    if not (status.stdout or "").strip():
        return "Không có thay đổi để commit."
    add = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "add",
            "-A",
            "--",
            ".",
            ":(exclude).coderd",
            ":(exclude).coderd/**",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if add.returncode != 0:
        return (add.stderr or add.stdout or "git add lỗi").strip()[:300]
    commit = subprocess.run(
        ["git", "-C", str(root), "commit", "-m", msg],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if commit.returncode != 0:
        return (commit.stderr or commit.stdout or "git commit lỗi").strip()[:400]
    short = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    head = (short.stdout or "").strip() if short.returncode == 0 else "?"
    return f"Đã commit git thật: `{head}` — {msg}"


def load_pins(root: Path) -> list[str]:
    data = _read_json(_coderd(root) / "pins.json")
    if not isinstance(data, list):
        return []
    out: list[str] = []
    for item in data:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text[:200])
        if len(out) >= _PIN_CAP:
            break
    return out


def _save_pins_file(root: Path, pins: list[str]) -> list[str]:
    cleaned = []
    for item in pins:
        text = str(item or "").strip()
        if text and text not in cleaned:
            cleaned.append(text[:200])
        if len(cleaned) >= _PIN_CAP:
            break
    _write_json(_coderd(root) / "pins.json", cleaned)
    return cleaned


def save_pins(root: Path, pins: list[str]) -> list[str]:
    lock = _pin_lock(root)
    try:
        return _save_pins_file(root, pins)
    finally:
        _release_pin_lock(lock)


def pin_add(root: Path, phrase: str) -> str:
    text = str(phrase or "").strip()
    low_cmd, rest = _parse_slash(text) if text.startswith("/") else ("", text)
    if low_cmd in {"/ghim", "/pin"}:
        text = rest.strip()
    if low_cmd in {"/ghim", "/pin"} and not text:
        return "Gõ `/ghim /tim git status` để ghim lệnh hoặc câu hỏi (không ghim lệnh /ghim trống)."
    if not text:
        return "Gõ `/ghim /tim git status` để ghim lệnh hoặc câu hỏi."
    if len(text) > 200:
        text = text[:200]
    lock = _pin_lock(root)
    try:
        pins = load_pins(root)
        if text in pins:
            return f"Đã ghim sẵn: {text}"
        pins.insert(0, text)
        cleaned = _save_pins_file(root, pins)
        return f"Đã ghim ({len(cleaned)}/{_PIN_CAP}): {text}"
    finally:
        _release_pin_lock(lock)


def pin_remove(root: Path, phrase: str) -> str:
    text = str(phrase or "").strip()
    lock = _pin_lock(root)
    try:
        pins = load_pins(root)
        if not pins:
            return "Chưa có ghim."
        if text.isdigit():
            index = int(text)
            if 0 <= index < len(pins):
                removed = pins.pop(index)
                _save_pins_file(root, pins)
                return f"Đã bỏ ghim [{index}]: {removed}"
            return "Chỉ số ghim không hợp lệ."
        if not text:
            return "Liệt kê ghim:\n" + "\n".join(f"{i}. {p}" for i, p in enumerate(pins))
        if text in pins:
            pins = [p for p in pins if p != text]
            _save_pins_file(root, pins)
            return f"Đã bỏ ghim: {text}"
        return "Không thấy trong danh sách ghim."
    finally:
        _release_pin_lock(lock)


def model_config_path(root: Path) -> Path:
    return _coderd(root) / "model.json"


def load_model_config(root: Path | None) -> dict:
    if root is None:
        return {}
    data = _read_json(model_config_path(root))
    return data if isinstance(data, dict) else {}


def active_model(root: Path | None = None) -> tuple[str, str]:
    cfg = load_model_config(root) if root is not None else {}
    base = str(cfg.get("base_url") or os.environ.get("MODEL_BASE_URL") or "").rstrip("/")
    name = str(cfg.get("name") or os.environ.get("MODEL_NAME") or "coderd")
    return base, name


def model_reachable(root: Path | None = None) -> bool:
    import urllib.error
    import urllib.request

    base, _ = active_model(root)
    if not base:
        return False
    try:
        request = urllib.request.Request(base + "/models", method="GET")
        with urllib.request.urlopen(request, timeout=1.2) as response:
            return 200 <= int(response.status) < 300
    except (OSError, urllib.error.URLError, ValueError, TimeoutError):
        return False


def set_model_config(root: Path, name: str, base_url: str = "") -> str:
    if os.environ.get("CODERD_ALLOW_MODEL_SWITCH", "1") != "1":
        return "Đổi model bị tắt (CODERD_ALLOW_MODEL_SWITCH=0)."
    cleaned = name.strip()
    if not _MODEL_ALLOW.match(cleaned):
        return "Tên model không hợp lệ. Ví dụ: `qwen2.5:0.5b` hoặc `qwen2.5:7b` (chỉ khi RAM đủ)."
    base = base_url.strip().rstrip("/")
    if base and not base.startswith(("http://", "https://")):
        return "base_url phải là http:// hoặc https://"
    env_base = os.environ.get("MODEL_BASE_URL", "").rstrip("/")
    if base and env_base and not base.startswith(env_base.split("/")[0]):
        pass
    payload: dict[str, str] = {"name": cleaned}
    if base:
        payload["base_url"] = base
    _write_json(model_config_path(root), payload)
    note = f"Đã chọn model `{cleaned}` trong `.coderd/model.json`."
    if _MODEL_HEAVY.search(cleaned):
        note += " Cảnh báo: 7B cần RAM lớn hơn 0.5B trên VPS này."
    if not model_reachable(root):
        note += " (Chưa ping được endpoint — kiểm tra Ollama/model.)"
    return note


def clear_model_config(root: Path) -> str:
    if os.environ.get("CODERD_ALLOW_MODEL_SWITCH", "1") != "1":
        return "Đổi model bị tắt (CODERD_ALLOW_MODEL_SWITCH=0)."
    path = model_config_path(root)
    if path.is_file():
        path.unlink()
    return "Đã xóa chọn model — dùng lại MODEL_NAME mặc định của máy chủ."


def format_model_status(root: Path) -> str:
    cfg = load_model_config(root)
    base, name = active_model(root)
    lines = [
        f"Model đang dùng: `{name}`",
        f"Endpoint: `{base or '(chưa có MODEL_BASE_URL)'}`",
        f"Ping endpoint: {'OK' if model_reachable(root) else 'chưa phản hồi'}",
    ]
    if cfg:
        lines.append("Ghi đè từ `.coderd/model.json`. Gõ `/model mac-dinh` để bỏ.")
    lines.append("Gõ `/model qwen2.5:0.5b` hoặc «đổi model qwen2.5:0.5b».")
    return "\n".join(lines)


def _learn_stamp(folder: Path) -> float:
    if not folder.is_dir():
        return 0.0
    newest = 0.0
    for path in folder.rglob("*.md"):
        if path.name.startswith("."):
            continue
        try:
            newest = max(newest, path.stat().st_mtime)
        except OSError:
            continue
    return newest


def _learn_index(root: Path) -> list[tuple[str, float, str]]:
    folder = root / "learn"
    key = str(folder.resolve())
    stamp = _learn_stamp(folder)
    cached = _LEARN_INDEX.get(key)
    if cached and cached[0] == stamp:
        return cached[1]
    rows: list[tuple[str, float, str]] = []
    if folder.is_dir():
        skip = {"da-hoc.md", "dong-chay.md", "nhat-ky.md", "on-tap.md", "suy-ngam.md"}
        for path in folder.rglob("*.md"):
            if path.name.startswith(".") or path.name in skip:
                continue
            try:
                if path.stat().st_size > 80_000:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                rel = path.relative_to(root).as_posix()
                weight = 1.4 if "/the/" in f"/{rel}" else 1.0
                rows.append((rel, weight, text[:1200]))
            except OSError:
                continue
    _LEARN_INDEX[key] = (stamp, rows)
    return rows


def search_learn_docs(root: Path, query: str, limit: int = 8) -> list[tuple[str, str]]:
    q = (query or "").strip().lower()
    if len(q) < 2:
        return []
    tokens = [
        t
        for t in re.findall(
            r"[a-z0-9àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ._/-]{2,}",
            q,
        )
    ]
    if not tokens:
        return []
    index = _learn_index(root)
    if not index:
        return []
    scored: list[tuple[float, str, str]] = []
    for rel, weight, text in index:
        low = text.lower()
        rel_low = rel.lower()
        score = sum(min(low.count(tok), 8) for tok in tokens) * weight
        if score <= 0 and not any(tok in rel_low for tok in tokens):
            continue
        snippet = ""
        for line in text.splitlines():
            line_stripped = line.strip()
            if len(line_stripped) < 4 or line_stripped.startswith("#") or line_stripped.startswith("nguồn:"):
                continue
            line_low = line_stripped.lower()
            if any(tok in line_low for tok in tokens):
                snippet = line_stripped[:160]
                score += 2
                break
        if not snippet:
            snippet = text.strip()[:160]
        scored.append((score, rel, snippet))
    scored.sort(key=lambda item: (-item[0], item[1]))
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for _score, rel, snippet in scored:
        if rel in seen:
            continue
        seen.add(rel)
        out.append((rel, snippet))
        if len(out) >= limit:
            break
    return out


def render_doc_search(root: Path, query: str) -> str:
    cleaned = (query or "").strip()
    if cleaned.startswith("/"):
        cmd, rest = _parse_slash(cleaned)
        if cmd in {"/doc", "/tim-tai-lieu", "/rag"} and rest:
            cleaned = rest
        elif cmd in {"/doc", "/tim-tai-lieu", "/rag"}:
            return "Gõ `/doc git commit` hoặc `/doc plan` để tìm trong `learn/*.md`."
    if len(cleaned) < 2:
        return "Gõ từ khóa ≥2 ký tự. Ví dụ: `/doc undo`."
    hits = search_learn_docs(root, cleaned)
    if not hits:
        return f"Không thấy «{cleaned}» trong `learn/*.md`. Thử `/tim {cleaned}` hoặc `/grep`."
    lines = [f"Tìm trong tài liệu local ({len(hits)} kết quả):"]
    for rel, snippet in hits:
        lines.append(f"- `{rel}` — {snippet}")
    lines.append("Tìm trong learn/, gồm file kỹ năng learn/the/.")
    return "\n".join(lines)