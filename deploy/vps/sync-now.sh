#!/usr/bin/env bash
# Đồng bộ code từ GitHub lên VPS đang chạy, không đụng dữ liệu.
# Chạy trên máy chủ: bash deploy/vps/sync-now.sh
# Hoặc từ console nhà cung cấp (để link /tai/ghiam-pc.bat chạy được):
#   curl -fsSL https://raw.githubusercontent.com/nuocmamhaihoa-dotcom/ghiam/cursor/download-full-warehouse-ed01/deploy/vps/sync-now.sh | bash
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Cần chạy bằng root."
  exit 1
fi

APP_DIR="${APP_DIR:-/opt/fb-poller}"
BRANCH="${BRANCH:-cursor/download-full-warehouse-ed01}"
REPO="${REPO:-nuocmamhaihoa-dotcom/ghiam}"
# Khóa công khai để máy Cursor SSH vào đẩy tiếp. Không phải mật khẩu.
SSH_PUBKEY="${SSH_PUBKEY:-ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDYFge++tQCmpiZk2sStWYzrXHoOVpmDF/UYsW+NYXAb cursor-ghiam-pc}"

if [[ ! -d "$APP_DIR" ]]; then
  echo "Không thấy $APP_DIR. Không cài mới, không xóa dữ liệu."
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
if ! command -v rsync >/dev/null 2>&1 || ! command -v curl >/dev/null 2>&1; then
  apt-get update -y
  apt-get install -y -qq rsync curl ca-certificates
fi
if ! command -v 7z >/dev/null 2>&1; then
  apt-get update -y
  apt-get install -y -qq p7zip-full || true
fi

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
echo "Đang tải code nhánh $BRANCH."
curl -fsSL "https://codeload.github.com/${REPO}/tar.gz/refs/heads/${BRANCH}" -o "$tmp/src.tgz"
mkdir -p "$tmp/src"
tar -xzf "$tmp/src.tgz" -C "$tmp/src" --strip-components=1

echo "Đang ghi code vào $APP_DIR. Giữ nguyên control_data, .venv, models, tessdata_best, logs."
rsync -a \
  --exclude '.git/' \
  --exclude '.venv/' \
  --exclude 'control_data/' \
  --exclude 'logs/' \
  --exclude 'models/' \
  --exclude 'tessdata_best/' \
  --exclude '__pycache__/' \
  --exclude '*.pyc' \
  "$tmp/src/" "$APP_DIR/"

if [[ -n "${SSH_PUBKEY:-}" ]]; then
  mkdir -p /root/.ssh
  chmod 700 /root/.ssh
  touch /root/.ssh/authorized_keys
  chmod 600 /root/.ssh/authorized_keys
  if ! grep -Fqx "$SSH_PUBKEY" /root/.ssh/authorized_keys; then
    printf '%s\n' "$SSH_PUBKEY" >> /root/.ssh/authorized_keys
    echo "Đã thêm khóa SSH để máy này đẩy tiếp được."
  fi
fi

if [[ -x "$APP_DIR/.venv/bin/python" ]]; then
  export CONTROL_DATA_DIR="$APP_DIR/control_data"
  if ! ( cd "$APP_DIR" && "$APP_DIR/.venv/bin/python" -m control_plane.pc_pack --status ); then
    echo "Bộ cài PC còn thiếu. Đang đóng gói trên máy chủ."
    ( cd "$APP_DIR" && "$APP_DIR/.venv/bin/python" -m control_plane.pc_pack ) || echo "Chưa đóng gói xong bộ cài PC. Chạy lại: cd $APP_DIR && $APP_DIR/.venv/bin/python -m control_plane.pc_pack"
  fi
fi

systemctl daemon-reload || true
systemctl restart fb-poller-hub fb-poller-video
sleep 2
systemctl is-active fb-poller-hub fb-poller-video
curl -fsS -m 10 http://127.0.0.1:8088/health
echo
code="$(curl -sS -m 20 -o "$tmp/ghiam-pc.bat" -w '%{http_code}' http://127.0.0.1:8088/tai/ghiam-pc.bat || true)"
if [[ "$code" == "200" ]] && grep -q "open.ps1" "$tmp/ghiam-pc.bat"; then
  echo "Link tải phần mềm kết nối PC: http://$(hostname -I | awk '{print $1}'):8088/tai/ghiam-pc.bat"
else
  echo "Chưa có file /tai/ghiam-pc.bat (HTTP ${code:-000})."
fi
echo "Đã đồng bộ xong. Dữ liệu video và kết quả không bị xóa."
