#!/bin/sh
# Kéo bản mới nhất của nhánh đang theo dõi rồi khởi động lại coderd.
set -eu
cd /opt/coderd
git fetch origin
branch="$(git rev-parse --abbrev-ref HEAD)"
git pull --ff-only origin "$branch"
systemctl restart coderd
curl -fsS "http://127.0.0.1:${APP_PORT:-8090}/health"
echo
