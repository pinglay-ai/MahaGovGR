#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [ -d ".git" ] && git remote get-url origin >/dev/null 2>&1; then
  echo "[start.sh] Pulling latest updates from git..."
  git pull --rebase --autostash || true
fi

find_python() {
  for candidate in python3.12 python3.11 "$HOME/.local/bin/python3.11" /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
      command -v "$candidate"
      return 0
    elif [ -x "$candidate" ]; then
      echo "$candidate"
      return 0
    fi
  done
  return 1
}

if [ ! -x ".venv/bin/python" ]; then
  PY_BIN="$(find_python)"
  echo "[start.sh] Creating virtual environment (.venv) with ${PY_BIN}..."
  "${PY_BIN}" -m venv .venv
fi

echo "[start.sh] Ensuring Python dependencies are installed..."
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt

if [ ! -f "dist/index.html" ]; then
  echo "[start.sh] Building React Vite frontend (dist/)..."
  if [ ! -d "node_modules" ]; then
    npm install
  fi
  npm run build
fi

export APP_MODE="${APP_MODE:-production}"
export PORT="${PORT:-3000}"

echo "[start.sh] Launching Kotak GBD Intelligence Server at http://localhost:${PORT} (APP_MODE=${APP_MODE})..."
exec .venv/bin/python app.py
