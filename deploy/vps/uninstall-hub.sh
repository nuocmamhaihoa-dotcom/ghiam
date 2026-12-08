#!/usr/bin/env bash
# Gỡ fb-poller khỏi VPS này. Không đụng SSH, không cài lại hệ điều hành.
# Máy vẫn giữ Tesseract/ffmpeg hệ thống nếu đã có, để phần mềm khác dùng được.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/fb-poller}"
PORT="${CONTROL_PORT:-8088}"

if [[ "${1:-}" != "--yes" ]]; then
  echo "Gỡ hub đọc video khỏi máy này."
  echo "Xóa service fb-poller-hub, fb-poller-video và thư mục ${APP_DIR}."
  echo "Chạy: $0 --yes"
  exit 1
fi

systemctl stop ghiam-backup.service 2>/dev/null || true
systemctl reset-failed ghiam-backup.service 2>/dev/null || true
systemctl disable --now fb-poller-hub.service fb-poller-video.service 2>/dev/null || true
rm -f /etc/systemd/system/fb-poller-hub.service /etc/systemd/system/fb-poller-video.service
systemctl daemon-reload
systemctl reset-failed fb-poller-hub.service fb-poller-video.service 2>/dev/null || true

if [[ -d "$APP_DIR" ]]; then
  rm -rf "$APP_DIR"
fi

# Script chép dữ liệu từ máy cũ, chỉ còn trên máy đã từng nhận bản sao.
rm -f /root/copy_queue.py /root/catch_results.py /root/close_finished.py
rm -f /root/reconcile_results.py /root/sync_reader.py /root/build_he_thong.py
rm -f /root/copy_queue.log /root/sync_reader.log /root/pull_backup.py

if command -v ufw >/dev/null 2>&1; then
  ufw delete allow "${PORT}/tcp" 2>/dev/null || true
fi

echo "Đã gỡ fb-poller."
if ss -lntp 2>/dev/null | grep -q ":${PORT} "; then
  echo "Cổng ${PORT} vẫn mở bởi tiến trình khác. Kiểm tra trước khi cài phần mềm mới."
  ss -lntp | grep ":${PORT} " || true
else
  echo "Cổng ${PORT} đã trống."
fi
