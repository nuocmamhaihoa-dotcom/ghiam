from __future__ import annotations

import os
import sys
from pathlib import Path

from worker.agent import collect_turn, fallback_complete
from worker.workspace import Workspace


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    text = " ".join(args).strip()
    if not text:
        print("nói việc bằng tiếng Việt, ví dụ: python -m worker.ask /map", file=sys.stderr)
        return 2
    raw = os.environ.get("WORKSPACE_ROOT")
    root = Path(raw) if raw else Path.cwd()
    print(collect_turn(Workspace(root), text, fallback_complete()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
