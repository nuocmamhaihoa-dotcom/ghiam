from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

_PIN_CAP = 12
_MODEL_ALLOW = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,120}$")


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


def lint_before_write(root: Path, rel_path: str) -> str:
    path = root / rel_path
    if not path.is_file() and rel_path.endswith(".py"):
        path = root / rel_path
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
    if suffix in {".js", ".jsx", ".ts", ".tsx"} and shutil.which("eslint"):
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


def lint_workspace_file(root: Path, rel_path: str) -> str:
    try:
        target = (root / rel_path).resolve()
        if root.resolve() not in target.parents and target != root.resolve():
            return "ngoài workspace"
        if not target.is_file():
            return "không phải file"
        return lint_before_write(root, rel_path) or "Không báo lỗi (ruff/eslint tùy loại file)."
    except OSError as exc:
        return str(exc)[:200]


def user_git_commit(root: Path, message: str) -> str:
    msg = " ".join((message or "").split())[:200] or "coderd: thay đổi an toàn"
    if not (root / ".git").exists():
        return "Workspace chưa có git."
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
        ["git", "-C", str(root), "add", "-A"],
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


def save_pins(root: Path, pins: list[str]) -> list[str]:
    cleaned = []
    for item in pins:
        text = str(item or "").strip()
        if text and text not in cleaned:
            cleaned.append(text[:200])
        if len(cleaned) >= _PIN_CAP:
            break
    _write_json(_coderd(root) / "pins.json", cleaned)
    return cleaned


def pin_add(root: Path, phrase: str) -> str:
    text = str(phrase or "").strip()
    if not text:
        return "Gõ `/ghim /tim git status` để ghim lệnh hoặc câu hỏi."
    pins = load_pins(root)
    if text in pins:
        return f"Đã ghim sẵn: {text}"
    pins.insert(0, text)
    save_pins(root, pins)
    return f"Đã ghim ({len(pins)}/{_PIN_CAP}): {text}"


def pin_remove(root: Path, phrase: str) -> str:
    text = str(phrase or "").strip()
    pins = load_pins(root)
    if not pins:
        return "Chưa có ghim."
    if text.isdigit():
        index = int(text)
        if 0 <= index < len(pins):
            removed = pins.pop(index)
            save_pins(root, pins)
            return f"Đã bỏ ghim [{index}]: {removed}"
        return "Chỉ số ghim không hợp lệ."
    if not text:
        return "Liệt kê ghim:\n" + "\n".join(f"{i}. {p}" for i, p in enumerate(pins))
    if text in pins:
        pins = [p for p in pins if p != text]
        save_pins(root, pins)
        return f"Đã bỏ ghim: {text}"
    return "Không thấy trong danh sách ghim."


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


def set_model_config(root: Path, name: str, base_url: str = "") -> str:
    cleaned = name.strip()
    if not _MODEL_ALLOW.match(cleaned):
        return "Tên model không hợp lệ. Ví dụ: `qwen2.5:0.5b` hoặc `qwen2.5:7b` (chỉ khi RAM đủ)."
    base = base_url.strip().rstrip("/")
    payload: dict[str, str] = {"name": cleaned}
    if base:
        payload["base_url"] = base
    _write_json(model_config_path(root), payload)
    note = f"Đã chọn model `{cleaned}` trong `.coderd/model.json`."
    if cleaned.endswith(":7b") or "7b" in cleaned.lower():
        note += " Cảnh báo: 7B cần RAM lớn hơn 0.5B trên VPS này."
    allow = os.environ.get("CODERD_ALLOW_MODEL_SWITCH", "1") == "1"
    if not allow:
        note += " (Biến CODERD_ALLOW_MODEL_SWITCH=0 — chỉ xem, hub có thể bỏ qua file này.)"
    return note


def clear_model_config(root: Path) -> str:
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
    ]
    if cfg:
        lines.append("Ghi đè từ `.coderd/model.json`. Gõ `/model mac-dinh` để bỏ.")
    lines.append("Gõ `/model qwen2.5:0.5b` hoặc `/model qwen2.5:7b` (chỉ khi đủ RAM).")
    return "\n".join(lines)


def search_learn_docs(root: Path, query: str, limit: int = 8) -> list[tuple[str, str]]:
    q = (query or "").strip().lower()
    if len(q) < 2:
        return []
    tokens = [t for t in re.findall(r"[a-z0-9àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ._/-]{2,}", q)]
    if not tokens:
        return []
    folder = root / "learn"
    if not folder.is_dir():
        return []
    scored: list[tuple[int, str, str]] = []
    for path in folder.rglob("*.md"):
        if path.name.startswith("."):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = path.relative_to(root).as_posix()
        low = text.lower()
        score = sum(low.count(tok) for tok in tokens)
        if score <= 0 and not any(tok in rel.lower() for tok in tokens):
            continue
        for line in text.splitlines():
            line_stripped = line.strip()
            if len(line_stripped) < 4:
                continue
            line_low = line_stripped.lower()
            hit = sum(1 for tok in tokens if tok in line_low)
            if hit:
                score += hit * 2
                snippet = line_stripped[:160]
                scored.append((score, rel, snippet))
                break
        else:
            scored.append((score, rel, text.strip()[:160]))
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
    hits = search_learn_docs(root, query)
    if not hits:
        return "Không thấy trong `learn/*.md`. Thử `/tim " + query + "` hoặc `/grep`."
    lines = [f"Tìm trong tài liệu local ({len(hits)} kết quả):"]
    for rel, snippet in hits:
        lines.append(f"- `{rel}` — {snippet}")
    lines.append("Chỉ index markdown trong learn/ (nhẹ, không embed PDF).")
    return "\n".join(lines)