#!/usr/bin/env python3
"""Mở phần mềm PC một cửa (phân tích, theo dõi, đồng bộ, cập nhật)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from control_plane.pc_app import main  # noqa: E402

if __name__ == "__main__":
    os.environ.setdefault("PC_SOFTWARE_AUTOSTART", "1")
    main()
