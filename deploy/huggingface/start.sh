#!/bin/sh
# Hugging Face Space entrypoint. Secrets (JWT_SECRET, ADMIN_EMAILS, optional DATABASE_URL) come from the
# Space settings → "Variables and secrets".
set -e
if [ -z "${JWT_SECRET:-}" ]; then
  echo "[space] WARNING: JWT_SECRET secret is not set; using a random one, so everyone is signed out on each restart"
  JWT_SECRET=$(python -c "import secrets; print(secrets.token_urlsafe(48))")
  export JWT_SECRET
fi
if [ -z "${DATABASE_URL:-}" ]; then
  echo "[space] DATABASE_URL not set: using SQLite on the container disk. Free Spaces reset their disk on restart,"
  echo "[space] so accounts and portfolios are lost then. Set DATABASE_URL to a PostgreSQL database to keep them."
fi
exec /app/scripts/start_backend.sh
