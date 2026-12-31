#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"

echo "=== BrachyMold Launcher ==="

# 1. Backend virtualenv check
if [ ! -d "$BACKEND_DIR/.venv" ]; then
  echo "[backend] Creating Python virtual environment..."
  python3 -m venv "$BACKEND_DIR/.venv"
  "$BACKEND_DIR/.venv/bin/pip" install --upgrade pip
  "$BACKEND_DIR/.venv/bin/pip" install -r "$BACKEND_DIR/requirements.txt"
fi

# 2. Frontend dependencies check
if [ ! -d "$FRONTEND_DIR/node_modules" ]; then
  echo "[frontend] Installing Node dependencies..."
  (cd "$FRONTEND_DIR" && npm install)
fi

cleanup() {
  echo ""
  echo "Shutting down BrachyMold servers..."
  [ -n "${BACKEND_PID:-}" ] && kill "$BACKEND_PID" 2>/dev/null || true
  [ -n "${FRONTEND_PID:-}" ] && kill "$FRONTEND_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# 3. Start FastAPI backend on port 8000
echo "[backend] Starting FastAPI on http://127.0.0.1:8000 ..."
(
  cd "$BACKEND_DIR"
  exec "$BACKEND_DIR/.venv/bin/uvicorn" app.main:app --host 127.0.0.1 --port 8000 --reload
) &
BACKEND_PID=$!

# 4. Start Vite frontend on port 5173
echo "[frontend] Starting Vite on http://127.0.0.1:5173 ..."
(
  cd "$FRONTEND_DIR"
  exec npm run dev -- --host 127.0.0.1 --port 5173
) &
FRONTEND_PID=$!

echo ""
echo "BrachyMold is running:"
echo "  Frontend UI : http://127.0.0.1:5173"
echo "  Backend API : http://127.0.0.1:8000/docs"
echo "Press Ctrl+C to stop both servers."
wait
