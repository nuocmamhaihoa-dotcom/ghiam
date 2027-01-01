#!/bin/sh
# Giữ hub, worker trên máy, và model local sống sau reboot. Không đụng phiên học 10 giờ.
set -eu
for unit in coderd.service coderd-worker.service coderd-model.service; do
  if systemctl is-enabled --quiet "$unit" 2>/dev/null; then
    if ! systemctl is-active --quiet "$unit"; then
      systemctl start "$unit" || true
    fi
  fi
done
port="${APP_PORT:-8090}"
curl -fsS --max-time 2 "http://127.0.0.1:${port}/health" >/dev/null 2>&1 || true
