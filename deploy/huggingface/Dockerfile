# FinSight AI on Hugging Face Spaces (Docker SDK, free CPU tier: 2 vCPU, 16 GB RAM).
# The GitHub workflow .github/workflows/deploy-huggingface.yml copies this file to the Space root as `Dockerfile`.
# Differences from the root Dockerfile: Spaces run the container as uid 1000 and route traffic to port 7860;
# the free tier has enough memory for the RL libraries, so PPO/DQN are installed.

FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 user
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN pip install uv==0.5.11 \
 && uv pip install --system --index-strategy unsafe-best-match --extra-index-url https://download.pytorch.org/whl/cpu "torch>=2.5" \
 && uv pip install --system -r pyproject.toml --extra providers --extra rl
COPY backend/ ./
COPY configs/ /app/configs/
COPY scripts/ /app/scripts/
COPY ml/ /app/ml/
COPY deploy/huggingface/start.sh /app/start_space.sh
COPY --from=web /web/dist /app/frontend/dist
RUN mkdir -p /app/backend/data /app/ml/artifacts /app/ml/model_cache \
 && chmod +x /app/scripts/start_backend.sh /app/start_space.sh && chown -R user /app
USER user
ENV HOME=/home/user APP_ENV=production COOKIE_SECURE=true LOG_JSON=true PORT=7860 \
    EMBEDDED_WORKER=true ALLOW_EMBEDDED_WORKER_IN_PRODUCTION=true WORKER_CONCURRENCY=1 SEED_DEMO_ON_START=true
EXPOSE 7860
CMD ["/app/start_space.sh"]
