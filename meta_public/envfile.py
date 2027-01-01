from __future__ import annotations

import os
from pathlib import Path

from fb_poller.config import ROOT

ENV_PATH = ROOT / ".env"
SECRET_KEYS = {
    "META_GRAPH_ACCESS_TOKEN",
    "META_GRAPH_APP_ID",
    "META_GRAPH_APP_SECRET",
    "META_GRAPH_UI_TOKEN",
}


def upsert_env(updates: dict[str, str], path: Path | None = None) -> Path:
    """Ghi hoặc cập nhật khóa trong .env. Không trả giá trị bí mật ra ngoài."""
    target = path or ENV_PATH
    existing = target.read_text(encoding="utf-8").splitlines() if target.exists() else []
    seen: set[str] = set()
    lines: list[str] = []
    for line in existing:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                lines.append(f"{key}={updates[key]}")
                seen.add(key)
                continue
        lines.append(line)
    for key, value in updates.items():
        if key not in seen:
            lines.append(f"{key}={value}")
        os.environ[key] = value
    target.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    target.chmod(0o600)
    return target
