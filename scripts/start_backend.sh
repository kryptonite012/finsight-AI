#!/bin/sh
# Container entrypoint for single-service deployments (see Dockerfile / render.yaml).
set -e
cd /app/backend 2>/dev/null || cd "$(dirname "$0")/../backend"
echo "[start] applying database migrations"
alembic upgrade head
if [ "${SEED_DEMO_ON_START:-false}" = "true" ]; then
  echo "[start] preparing the public demo (idempotent)"
  # Runs before the server (not alongside it) so peak memory stays within small 512 MB instances.
  # First boot: ~15 CPU-seconds; later boots only verify the data exists.
  python ../scripts/seed_demo_data.py --public || echo "[start] demo seeding failed; the app runs without demo data"
fi
echo "[start] starting web server on port ${PORT:-8000}"
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips="*"
