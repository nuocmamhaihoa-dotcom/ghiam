#!/usr/bin/env bash
# Một lệnh: cài nếu cần, rồi tự mở phần mềm đọc Page.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ ! -x "$ROOT/.venv/bin/fb-poller" ]]; then
  python3 -m venv "$ROOT/.venv"
  "$ROOT/.venv/bin/pip" install -e "$ROOT"
fi

export PATH="$ROOT/.venv/bin:$PATH"
exec fb-poller meta start "$@"
