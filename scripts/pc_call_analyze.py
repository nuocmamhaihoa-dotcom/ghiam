#!/usr/bin/env python3
"""Chạy phân tích ghi âm bằng tài nguyên PC. Đọc pc-call-lab.json."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from control_plane.pc_voice_lab import (  # noqa: E402
    DEFAULT_CONFIG,
    load_config,
    probe_pc,
    run_lab,
    sync_reports_to_hub,
)


def _maybe_import_ity(recordings_dir: Path, cfg: dict) -> None:
    if not cfg.get("autoDownload", True) and not cfg.get("ityImport"):
        return
    user = os.environ.get("ITY_USERNAME") or os.environ.get("ITY_USER") or ""
    password = os.environ.get("ITY_PASSWORD") or os.environ.get("ITY_PASS") or ""
    if not user or not password:
        print("Tự tải ITY: thiếu ITY_USERNAME / ITY_PASSWORD trên máy.", file=sys.stderr)
        return
    recordings_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("ITY_DOWNLOAD_DIR", str(recordings_dir))
    print("Tải ghi âm ITY trên PC vào", recordings_dir)
    script = ROOT / "scripts" / "import_ity_recordings.py"
    spec = importlib.util.spec_from_file_location("import_ity_recordings", script)
    if spec is None or spec.loader is None:
        raise RuntimeError("Không đọc được scripts/import_ity_recordings.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.download_ity_to_folder(
        recordings_dir,
        direction=str(cfg.get("ityDirection") or "all"),
        workers=int(cfg.get("ityWorkers") or 4),
        page_size=int(cfg.get("ityPageSize") or 200),
        sleep_ms=int(cfg.get("itySleepMs") or 0),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Phân tích ghi âm trên PC và lưu kho giọng")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--recordings-dir", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--sync-hub", action="store_true")
    args = parser.parse_args()

    cfg = load_config(args.config)
    if args.limit:
        cfg["analyzeLimit"] = args.limit
    recordings_dir = Path(args.recordings_dir or cfg.get("recordingsDir") or "data/recordings-in")
    output_dir = Path(args.output_dir or cfg.get("outputDir") or "data/pc-voice-lab")
    if not recordings_dir.is_absolute():
        recordings_dir = ROOT / recordings_dir
    if not output_dir.is_absolute():
        output_dir = ROOT / output_dir

    pc = probe_pc()
    print(json.dumps({"pc": pc, "recordingsDir": str(recordings_dir), "outputDir": str(output_dir)}, ensure_ascii=False, indent=2))
    if not pc.get("ffmpeg"):
        print("Chưa thấy ffmpeg. Cài ffmpeg rồi chạy lại.", file=sys.stderr)
        return 2

    recordings_dir.mkdir(parents=True, exist_ok=True)
    try:
        _maybe_import_ity(recordings_dir, cfg)
    except Exception as exc:  # noqa: BLE001
        print(f"Tải ITY lỗi: {exc}", file=sys.stderr)

    summary = run_lab(cfg, recordings_dir=recordings_dir, output_dir=output_dir)
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    hub = str(cfg.get("hubUrl") or os.environ.get("GHIAM_HUB_URL") or "")
    token = str(cfg.get("hubToken") or os.environ.get("GHIAM_TOKEN") or os.environ.get("CONTROL_TOKEN") or "")
    want_sync = bool(args.sync_hub or hub or cfg.get("syncToHub"))
    if want_sync and not hub:
        print("Chưa có hubUrl — PC chỉ phân tích, kết quả chưa lên VPS.", file=sys.stderr)
    elif hub:
        pushed = sync_reports_to_hub(output_dir, hub, token)
        print(json.dumps(pushed, ensure_ascii=False, indent=2))
        if pushed.get("failed"):
            return 1
    print("Xong. Mở", output_dir / "summary.json")
    html = output_dir / "bao-cao.html"
    if html.is_file():
        print("Báo cáo:", html)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
