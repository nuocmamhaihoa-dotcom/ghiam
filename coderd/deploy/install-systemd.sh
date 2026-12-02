#!/usr/bin/env bash
# Cài coderd độc lập: hub + worker trên máy + (nếu có) model local. Cổng mặc định 8090.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PREFIX="${CODERD_PREFIX:-/opt/coderd}"
PORT="${APP_PORT:-8090}"
HOST="${APP_HOST:-0.0.0.0}"

mkdir -p "$PREFIX/var/git" "$PREFIX/var/workspace" "$PREFIX/var/home" "$PREFIX/deploy"
if [[ "$(cd "$PREFIX" && pwd)" != "$ROOT" ]]; then
  mkdir -p "$PREFIX/learn"
  if [[ -f "$ROOT/learn/kho.tar.gz" ]]; then
    cp -a "$ROOT/learn/kho.tar.gz" "$PREFIX/learn/kho.tar.gz"
  fi
  rm -rf "$PREFIX/app" "$PREFIX/worker"
  cp -a "$ROOT/app" "$PREFIX/app"
  cp -a "$ROOT/worker" "$PREFIX/worker"
  cp -a "$ROOT/requirements.txt" "$PREFIX/requirements.txt"
  cp -a "$ROOT/deploy/watch-stack.sh" "$PREFIX/deploy/watch-stack.sh"
  cp -a "$ROOT/deploy/coderd-watch.service" "$PREFIX/deploy/coderd-watch.service"
  cp -a "$ROOT/deploy/coderd-watch.timer" "$PREFIX/deploy/coderd-watch.timer"
  chmod 755 "$PREFIX/deploy/watch-stack.sh"
fi

if [[ ! -x "$PREFIX/.venv/bin/python" ]]; then
  venv_ok=0
  if command -v python3.12 >/dev/null 2>&1; then
    if python3.12 -m venv "$PREFIX/.venv" >/dev/null 2>&1; then
      venv_ok=1
    else
      rm -rf "$PREFIX/.venv"
    fi
  fi
  if [[ "$venv_ok" -eq 0 ]]; then
    if python3 -m venv "$PREFIX/.venv" >/dev/null 2>&1; then
      venv_ok=1
    else
      rm -rf "$PREFIX/.venv"
    fi
  fi
  if [[ "$venv_ok" -eq 0 ]]; then
    mkdir -p "$PREFIX/.venv/bin"
    py="$(command -v python3)"
    ln -sf "$py" "$PREFIX/.venv/bin/python"
    ln -sf "$py" "$PREFIX/.venv/bin/python3"
    printf '%s\n' '#!/bin/sh' "exec \"$py\" -m pip \"\$@\"" > "$PREFIX/.venv/bin/pip"
    chmod 755 "$PREFIX/.venv/bin/pip"
  fi
fi
"$PREFIX/.venv/bin/pip" install -q -r "$PREFIX/requirements.txt"

ENV_FILE="$PREFIX/coderd.env"
if [[ ! -f "$ENV_FILE" ]]; then
  umask 077
  auth="$("$PREFIX/.venv/bin/python" -c 'import secrets; print(secrets.token_urlsafe(24))')"
  worker="$("$PREFIX/.venv/bin/python" -c 'import secrets; print(secrets.token_urlsafe(24))')"
  cat > "$ENV_FILE" <<EOF
APP_HOST=$HOST
APP_PORT=$PORT
AUTH_TOKEN=$auth
WORKER_TOKEN=$worker
CODERD_DB=$PREFIX/var/coderd.db
GIT_BARE=$PREFIX/var/git/workspace.git
CODERD_LOCAL=1
WORKSPACE_ROOT=$PREFIX/var/workspace
MODEL_BASE_URL=http://127.0.0.1:11434/v1
MODEL_NAME=coderd
PYTHONPATH=$PREFIX
EOF
else
  umask 077
  grep -q '^CODERD_LOCAL=' "$ENV_FILE" || printf '\nCODERD_LOCAL=1\n' >> "$ENV_FILE"
  grep -q '^WORKSPACE_ROOT=' "$ENV_FILE" || printf 'WORKSPACE_ROOT=%s/var/workspace\n' "$PREFIX" >> "$ENV_FILE"
  grep -q '^MODEL_BASE_URL=' "$ENV_FILE" || printf 'MODEL_BASE_URL=http://127.0.0.1:11434/v1\n' >> "$ENV_FILE"
  grep -q '^MODEL_NAME=' "$ENV_FILE" || printf 'MODEL_NAME=coderd\n' >> "$ENV_FILE"
  grep -q '^PYTHONPATH=' "$ENV_FILE" || printf 'PYTHONPATH=%s\n' "$PREFIX" >> "$ENV_FILE"
fi
chmod 600 "$ENV_FILE"

# shellcheck disable=SC1090
set -a
source "$ENV_FILE"
set +a
WORKER_ENV="$PREFIX/worker.env"
if [[ ! -f "$WORKER_ENV" ]]; then
  umask 077
  cat > "$WORKER_ENV" <<EOF
CODERD_URL=http://127.0.0.1:$PORT
WORKER_TOKEN=${WORKER_TOKEN}
WORKSPACE_ROOT=$PREFIX/var/workspace
MODEL_BASE_URL=http://127.0.0.1:11434/v1
MODEL_NAME=coderd
CODERD_HOSTNAME=may-chu
PYTHONPATH=$PREFIX
EOF
  chmod 600 "$WORKER_ENV"
fi

cat > "$PREFIX/run.sh" <<EOF
#!/bin/bash
set -a
source "$ENV_FILE"
set +a
cd "$PREFIX"
export PYTHONPATH="$PREFIX"
exec "$PREFIX/.venv/bin/python" -m app
EOF
chmod 750 "$PREFIX/run.sh"

if [[ "$(id -u)" -eq 0 ]]; then
  if ! id coder >/dev/null 2>&1; then
    useradd --system --no-create-home --shell /usr/sbin/nologin coder
  fi
  run_user=coder
  chown -R coder:coder "$PREFIX"
else
  run_user="$(id -un)"
fi

fill_unit() {
  sed -e "s|%CODERD_USER%|$run_user|g" -e "s|%CODERD_PREFIX%|$PREFIX|g" "$1"
}

if [[ "$(id -u)" -eq 0 && "${CODERD_SKIP_SYSTEMD:-0}" != "1" ]] && systemctl is-system-running >/dev/null 2>&1; then
  fill_unit "$ROOT/deploy/coderd.service" > /etc/systemd/system/coderd.service
  fill_unit "$ROOT/deploy/coderd-worker.service" > /etc/systemd/system/coderd-worker.service
  fill_unit "$ROOT/deploy/coderd-model.service" > /etc/systemd/system/coderd-model.service
  sed -e "s|/opt/coderd|$PREFIX|g" "$ROOT/deploy/coderd-watch.service" > /etc/systemd/system/coderd-watch.service
  cp "$ROOT/deploy/coderd-watch.timer" /etc/systemd/system/coderd-watch.timer
  systemctl daemon-reload
  systemctl enable --now coderd.service coderd-worker.service coderd-watch.timer
  if [[ -f "$ROOT/deploy/coderd-update.timer" ]]; then
    cp "$ROOT/deploy/coderd-update.service" /etc/systemd/system/coderd-update.service
    cp "$ROOT/deploy/coderd-update.timer" /etc/systemd/system/coderd-update.timer
    systemctl daemon-reload
    systemctl enable --now coderd-update.timer || true
  fi
  if [[ -x "$PREFIX/bin/llamafile" && -s "$PREFIX/models/qwen2.5-coder-0.5b-instruct-q4_k_m.gguf" ]]; then
    systemctl enable --now coderd-model.service || true
  fi
else
  fill_unit "$ROOT/deploy/coderd.service" > "$PREFIX/coderd.service"
  fill_unit "$ROOT/deploy/coderd-worker.service" > "$PREFIX/coderd-worker.service"
fi

echo "coderd độc lập đã cài tại $PREFIX cổng $PORT"
if [[ "${CODERD_START:-0}" == "1" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
  cd "$PREFIX"
  export PYTHONPATH="$PREFIX"
  exec "$PREFIX/.venv/bin/python" -m app
fi
