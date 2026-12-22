"""Làm sạch ghi âm trước khi chép lời và cắt giọng."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def clean_audio(src: Path, dest: Path) -> bool:
    if shutil.which("ffmpeg") is None or not src.is_file():
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-af",
            "highpass=f=80,afftdn=nf=-25,loudnorm=I=-16:LRA=11:TP=-1.5",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(dest),
        ],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    return done.returncode == 0 and dest.is_file() and dest.stat().st_size > 0
