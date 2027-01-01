#!/bin/bash
# Tạo user fb-poller và cài service hệ thống. Không bật poller.
set -euo pipefail

ROOT="${1:-/opt/fb-poller}"
UNIT_SRC="$ROOT/deploy/vps/fb-poller.service"

if [[ ! -f "$UNIT_SRC" ]]; then
  echo "Không thấy $UNIT_SRC" >&2
  exit 1
fi

if ! id fb-poller >/dev/null 2>&1; then
  useradd --system --create-home --home-dir /var/lib/fb-poller --shell /sbin/nologin fb-poller
fi
install -d -o fb-poller -g fb-poller -m 755 /var/lib/fb-poller
install -d -o fb-poller -g fb-poller -m 775 "$ROOT/data" "$ROOT/logs"

if [[ -d "$ROOT/.venv" ]]; then
  chown -R fb-poller:fb-poller "$ROOT/.venv"
fi
if [[ -d "$ROOT/data" ]]; then
  chown -R fb-poller:fb-poller "$ROOT/data"
fi
if [[ -d "$ROOT/logs" ]]; then
  chown -R fb-poller:fb-poller "$ROOT/logs"
fi
if [[ -d "$ROOT/fb_poller" ]]; then
  chmod -R a+rX "$ROOT/fb_poller"
fi

install -m 644 "$UNIT_SRC" /etc/systemd/system/fb-poller.service
systemctl daemon-reload
echo "Đã cài fb-poller.service với user fb-poller. Service chưa được bật."
