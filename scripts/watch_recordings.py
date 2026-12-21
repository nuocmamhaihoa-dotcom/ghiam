#!/usr/bin/env python3
"""Theo dõi thư mục ghi âm Zoiper/ITY, phân tích file mới, lưu kho độc lập."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from control_plane.pc_voice_lab import load_config, run_lab  # noqa: E402
from control_plane.voice_ops import scan_new_recordings  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Watcher ghi âm mới")
    parser.add_argument("--config", type=Path, default=ROOT / "pc-call-lab.json")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=float, default=8.0)
    args = parser.parse_args()
    cfg = load_config(args.config)
    recordings = Path(str(cfg.get("recordingsDir") or "data/recordings-in"))
    output = Path(str(cfg.get("outputDir") or "data/pc-voice-lab"))
    seen: set[str] = set()
    while True:
        fresh = scan_new_recordings(recordings, seen)
        if fresh:
            print(f"Có {len(fresh)} file mới, chạy lab.")
            run_lab(cfg, recordings_dir=recordings, output_dir=output)
            seen.update(item["sha256"] for item in fresh)
        elif args.once:
            print("Không có file mới.")
        if args.once:
            return 0
        time.sleep(max(2.0, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
