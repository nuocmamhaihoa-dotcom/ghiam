#!/usr/bin/env bash
# Cài fb-poller hub trên VPS (Ubuntu). Chạy với root.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/fb-poller}"
PORT="${CONTROL_PORT:-8088}"
TOKEN="${CONTROL_TOKEN:-}"
BIND="${CONTROL_HOST:-0.0.0.0}"

if [[ ! -d "$APP_DIR" ]]; then
  echo "APP_DIR missing: $APP_DIR (rsync/clone code first)"
  exit 1
fi

export PATH="${HOME}/.local/bin:${PATH}"
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
if [[ -f "${HOME}/.local/bin/env" ]]; then
  # shellcheck disable=SC1090
  source "${HOME}/.local/bin/env"
fi
export PATH="${HOME}/.local/bin:${PATH}"

uv python install 3.12
cd "$APP_DIR"
uv venv --python 3.12 .venv
# shellcheck disable=SC1091
source .venv/bin/activate
uv pip install -e ".[control]"

if ! command -v tesseract >/dev/null 2>&1 || ! command -v ffmpeg >/dev/null 2>&1 || ! command -v 7z >/dev/null 2>&1; then
  apt-get update -y
  apt-get install -y tesseract-ocr tesseract-ocr-vie ffmpeg p7zip-full
fi
# Bộ chữ lớn đọc số và dấu tiếng Việt đúng hơn bộ chữ đi kèm Ubuntu.
mkdir -p "$APP_DIR/tessdata_best"
for lang in eng vie; do
  if [[ ! -s "$APP_DIR/tessdata_best/$lang.traineddata" ]]; then
    if curl -fsSL -m 300 -o "$APP_DIR/tessdata_best/$lang.traineddata.part" \
      "https://github.com/tesseract-ocr/tessdata_best/raw/main/$lang.traineddata"; then
      mv "$APP_DIR/tessdata_best/$lang.traineddata.part" "$APP_DIR/tessdata_best/$lang.traineddata"
    else
      rm -f "$APP_DIR/tessdata_best/$lang.traineddata.part"
      echo "Không tải được bộ chữ lớn $lang. Bộ đọc sẽ dùng bộ chữ đi kèm Ubuntu."
    fi
  fi
done
# VietOCR đọc dấu tiếng Việt chuẩn hơn. Không cài được thì bộ đọc chỉ dùng tesseract.
if uv pip install torch --index-url https://download.pytorch.org/whl/cpu && uv pip install vietocr; then
  mkdir -p "$APP_DIR/models"
  if [[ ! -s "$APP_DIR/models/vgg_transformer.pth" ]]; then
    if curl -fsSL -m 600 -o "$APP_DIR/models/vgg_transformer.pth.part" "https://vocr.vn/data/vietocr/vgg_transformer.pth"; then
      mv "$APP_DIR/models/vgg_transformer.pth.part" "$APP_DIR/models/vgg_transformer.pth"
    else
      rm -f "$APP_DIR/models/vgg_transformer.pth.part"
      echo "Không tải được trọng số VietOCR. Bộ đọc sẽ chỉ dùng tesseract."
    fi
  fi
else
  echo "Không cài được VietOCR. Bộ đọc sẽ chỉ dùng tesseract."
fi

mkdir -p "$APP_DIR/control_data/packages" "$APP_DIR/control_data/sync" "$APP_DIR/control_data/pc-tools" "$APP_DIR/logs"

# Bộ cài Windows: PC chỉ tải từ máy chủ. Trang video báo nếu còn thiếu.
export CONTROL_DATA_DIR="$APP_DIR/control_data"
if ! uv run python -m control_plane.pc_pack; then
  echo "Chưa đóng gói xong bộ cài PC. Sau khi hub chạy: cd $APP_DIR && .venv/bin/python -m control_plane.pc_pack"
fi

if [[ -z "$TOKEN" ]]; then
  if [[ -f "$APP_DIR/control_data/server.env" ]]; then
    # keep existing token
    # shellcheck disable=SC1090
    source "$APP_DIR/control_data/server.env"
    TOKEN="${CONTROL_TOKEN:-}"
  fi
fi
if [[ -z "${TOKEN:-}" ]]; then
  TOKEN="$(uv run python -c 'import secrets; print(secrets.token_urlsafe(24))')"
fi

# Seed static proxies for live/die monitoring
if [[ -f "$APP_DIR/deploy/vps/proxies_static.txt" ]]; then
  cp -f "$APP_DIR/deploy/vps/proxies_static.txt" "$APP_DIR/control_data/proxies_static.txt"
elif [[ -f "$APP_DIR/data/proxies_static.txt" ]]; then
  grep -v '^#' "$APP_DIR/data/proxies_static.txt" | grep -v '^$' > "$APP_DIR/control_data/proxies_static.txt" || true
fi

cat > "$APP_DIR/control_data/server.env" <<EOF
CONTROL_HOST=$BIND
CONTROL_PORT=$PORT
CONTROL_TOKEN=$TOKEN
CONTROL_DATA_DIR=$APP_DIR/control_data
CONTROL_PACKAGES_DIR=$APP_DIR/control_data/packages
CONTROL_DB=$APP_DIR/control_data/server.db
CONTROL_PROXIES_FILE=$APP_DIR/control_data/proxies_static.txt
CONTROL_MAX_UPLOAD_MB=4096
CONTROL_VIDEO_DISK_PERCENT=80
CONTROL_UVICORN_WORKERS=1
CONTROL_LIMIT_CONCURRENCY=200
CONTROL_BACKLOG=2048
CONTROL_KEEPALIVE=75
CONTROL_PROXY_CHECK_SEC=0
CONTROL_PROXY_CHECK_CONCURRENCY=40
CONTROL_PROXY_CHECK_TIMEOUT=8
EOF
chmod 600 "$APP_DIR/control_data/server.env"

cp -f "$APP_DIR/deploy/vps/fb-poller-hub.service" /etc/systemd/system/fb-poller-hub.service
cp -f "$APP_DIR/deploy/vps/fb-poller-video.service" /etc/systemd/system/fb-poller-video.service
systemctl daemon-reload
systemctl enable fb-poller-hub fb-poller-video
systemctl restart fb-poller-hub fb-poller-video

if command -v ufw >/dev/null 2>&1; then
  ufw allow "${PORT}/tcp" || true
  ufw allow OpenSSH || true
  # Do not force-enable ufw if admin left it inactive
fi

sleep 2
systemctl --no-pager --full status fb-poller-hub | head -25 || true
curl -sS "http://127.0.0.1:${PORT}/health" || true
echo ""
echo "=== DONE ==="
echo "Dashboard : http://$(curl -s ifconfig.me 2>/dev/null || hostname -I | awk '{print $1}'):${PORT}/"
echo "Health    : http://IP:${PORT}/health"
echo "Token     : ${TOKEN}"
echo "Agent PC  : Install-Agent.ps1 -ControlUrl \"http://IP:${PORT}\" -ControlToken \"${TOKEN}\" -StartNow"
