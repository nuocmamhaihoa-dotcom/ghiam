#!/usr/bin/env bash
# Cài độc lập trên VPS: systemd (hub + worker trên máy + model nếu có).
# Docker chỉ khi CODERD_DOCKER=1 — compose không có model/worker nên không độc lập.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "${CODERD_DOCKER:-0}" == "1" ]] && command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
  if [[ ! -f .env ]]; then
    cp .env.example .env
    python3 - <<'PY'
from pathlib import Path
import secrets
text = Path(".env").read_text()
text = text.replace("AUTH_TOKEN=", "AUTH_TOKEN=" + secrets.token_urlsafe(24), 1)
text = text.replace("WORKER_TOKEN=", "WORKER_TOKEN=" + secrets.token_urlsafe(24), 1)
Path(".env").write_text(text)
PY
  fi
  chmod 600 .env
  if command -v ufw >/dev/null 2>&1; then
    ufw allow 22/tcp || true
    ufw allow 80/tcp || true
    ufw allow 443/tcp || true
  fi
  docker compose up -d --build
  docker compose ps
  exit 0
fi
echo "Cài độc lập bằng systemd, cổng ${APP_PORT:-8090}, không dùng cổng 8088 của hub."
exec bash "$(dirname "$0")/install-systemd.sh"
