#!/usr/bin/env bash
# One-time local setup for Linux/macOS: Python env, frontend deps, database migrations and demo seed.
# Usage: scripts/bootstrap.sh [--no-rl] [--no-seed]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RL=1; SEED=1
for a in "$@"; do case "$a" in --no-rl) RL=0;; --no-seed) SEED=0;; esac; done

command -v uv >/dev/null || { echo "Installing uv (Python package manager)…"; curl -LsSf https://astral.sh/uv/install.sh | sh; export PATH="$HOME/.local/bin:$PATH"; }
command -v node >/dev/null || { echo "Node.js 20+ is required: https://nodejs.org"; exit 1; }

[ -f "$ROOT/.env" ] || { cp "$ROOT/.env.example" "$ROOT/.env"; echo "Created .env from .env.example"; }

cd "$ROOT/backend"
uv venv --python 3.12 .venv
if [ "$RL" = 1 ]; then
  # CPU-only torch keeps the install small; drop --extra-index-url to use CUDA builds.
  uv pip install --python .venv/bin/python --index-strategy unsafe-best-match --extra-index-url https://download.pytorch.org/whl/cpu "torch>=2.5" || true
  uv pip install --python .venv/bin/python -r pyproject.toml --extra dev --extra providers --extra rl
else
  uv pip install --python .venv/bin/python -r pyproject.toml --extra dev --extra providers
fi
.venv/bin/alembic upgrade head

cd "$ROOT/frontend" && npm install --no-audit --no-fund

if [ "$SEED" = 1 ]; then "$ROOT/backend/.venv/bin/python" "$ROOT/scripts/seed_demo_data.py"; fi

cat <<MSG

Setup complete. Start the app in two terminals:
  1) cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000   (also starts a worker subprocess)
  2) cd frontend && npm run dev
Open http://127.0.0.1:5173 and sign in with demo@finsight.example / DemoPass123! (development seed only).
MSG
