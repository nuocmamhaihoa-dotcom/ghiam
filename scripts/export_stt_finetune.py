#!/usr/bin/env python3
"""Xuất cặp máy nghe / người sửa để fine-tune ASR trên PC. Không gửi ra ngoài."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from control_plane.call_store import init_db, list_recordings  # noqa: E402
from control_plane.pc_voice_lab import load_config  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=ROOT / "pc-call-lab.json")
    args = parser.parse_args()
    cfg = load_config(args.config)
    output = Path(str(cfg.get("outputDir") or "data/pc-voice-lab"))
    db_path = output / "calls.db"
    init_db(db_path)
    dest = output / "finetune"
    dest.mkdir(parents=True, exist_ok=True)
    rows = []
    for rec in list_recordings(db_path, limit=5000):
        text = str(rec.get("transcript") or "").strip()
        if not text:
            continue
        rows.append({"audio": rec.get("storedName") or rec.get("originalName"), "text": text, "id": rec.get("id")})
    csv_path = dest / "metadata.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["audio", "text", "id"])
        writer.writeheader()
        writer.writerows(rows)
    recipe = {
        "engine": "faster-whisper",
        "language": "vi",
        "pairs": len(rows),
        "note": "Fine-tune trên GPU PC khi có đủ bản người sửa. Không tải dữ liệu lên cloud.",
        "piper": "Thu bảng đọc voice_ops.reading_script rồi fine-tune Piper nếu NV đã đồng ý.",
    }
    (dest / "recipe.json").write_text(json.dumps(recipe, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Đã xuất {len(rows)} cặp vào {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
