from __future__ import annotations

import hashlib
import os
import tarfile
from pathlib import Path


def bundle_path() -> Path:
    return Path(__file__).resolve().parents[1] / "learn" / "kho.tar.gz"


def install_knowledge(root: Path) -> bool:
    """Giải nén kho đã học vào workspace nếu bản lưu khác bản đang có."""
    if os.environ.get("CODERD_SKIP_KNOWLEDGE") == "1":
        return False
    bundle = bundle_path()
    if not bundle.is_file():
        return False
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
    folder = root / ".coderd"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = folder / "kho.sha"
    if stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == digest:
        return False
    learn = root / "learn"
    learn.mkdir(parents=True, exist_ok=True)
    with tarfile.open(bundle, "r:gz") as archive:
        archive.extractall(learn, filter="data")
    stamp.write_text(digest + "\n", encoding="utf-8")
    return True
