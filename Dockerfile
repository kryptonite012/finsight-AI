# FinSight AI — single-service image: the API also serves the built website (one URL, same-origin cookies).
# Used by render.yaml and any "deploy a Dockerfile" host (Render, Railway, Fly.io, a VPS with `docker run`).
# For a multi-container setup with nginx, PostgreSQL, Redis and a dedicated worker use docker-compose.yml.

FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 finsight
WORKDIR /app/backend
# RL (torch + stable-baselines3) needs ~1 GB more RAM; off by default so the app fits small/free instances.
# PPO/DQN strategies then report "unavailable" honestly. Build with --build-arg INSTALL_RL=1 to enable.
ARG INSTALL_RL=0
COPY backend/pyproject.toml backend/uv.lock ./
RUN pip install uv==0.5.11 \
 && if [ "$INSTALL_RL" = "1" ]; then \
      uv pip install --system --index-strategy unsafe-best-match --extra-index-url https://download.pytorch.org/whl/cpu "torch>=2.5" && \
      uv pip install --system -r pyproject.toml --extra providers --extra rl ; \
    else uv pip install --system -r pyproject.toml --extra providers ; fi
COPY backend/ ./
COPY configs/ /app/configs/
COPY scripts/ /app/scripts/
COPY ml/ /app/ml/
COPY --from=web /web/dist /app/frontend/dist
RUN mkdir -p /app/backend/data /app/ml/artifacts /app/ml/model_cache && chmod +x /app/scripts/start_backend.sh \
 && chown -R finsight /app
USER finsight
ENV APP_ENV=production COOKIE_SECURE=true LOG_JSON=true PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=5 \
  CMD curl -fsS "http://localhost:${PORT}/api/v1/health" || exit 1
CMD ["/app/scripts/start_backend.sh"]
