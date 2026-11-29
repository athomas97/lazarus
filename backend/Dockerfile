# Lazarus API (+ orchestrator). Build context: the repository root, because the API depends on
# ../orchestrator (and, for dev, ../parts-mcp) as path dependencies.
#
#   target "dev":  API with auto-reload; sources are bind-mounted by compose.dev.yaml
#   target "demo": API that also serves the built frontend on the same port

# ---------------------------------------------------------------- frontend build
FROM node:22-alpine AS frontend-build
WORKDIR /web
COPY frontend/lazarus-frontend/package.json frontend/lazarus-frontend/package-lock.json ./
RUN npm ci
COPY frontend/lazarus-frontend/ ./
RUN npm run build

# ---------------------------------------------------------------- python base
FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1 \
    PATH="/app/backend/.venv/bin:$PATH"
WORKDIR /app
COPY orchestrator/ orchestrator/
COPY parts-mcp/ parts-mcp/
COPY backend/ backend/
COPY parts-reuse/app/ parts-reuse/app/
WORKDIR /app/backend
EXPOSE 8000

# Seed a fresh demo database inside the build, separate from any local database.
FROM base AS demo-data
COPY parts-reuse/data/snapshot.json /app/parts-reuse/data/snapshot.json
RUN uv pip install --system -r requirements.txt "httpx>=0.27" && python seeds.py \
    && PYTHONPATH=/app/parts-reuse OFFLINE_MODE=1 python -c "from contextlib import closing; from app.db import connect, init; exec('with closing(connect()) as db: init(db)')"

# ---------------------------------------------------------------- dev
FROM base AS dev
# The seeded database lives in /data so compose can share it with parts-reuse through a named volume
# (Docker copies it into the empty volume on first start). Without compose, the image copy is used.
COPY --from=demo-data /app/backend/lazarus.db /data/lazarus.db
ENV DATABASE_URL=sqlite:////data/lazarus.db
RUN uv sync --frozen
ENV LAZARUS_ENV_FILE=/app/orchestrator/.env WATCHFILES_FORCE_POLLING=true
CMD ["uvicorn", "lazarus_api.app:app_from_env", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--reload", "--reload-dir", "/app/backend/lazarus_api", "--reload-dir", "/app/orchestrator/orchestrator"]

# ---------------------------------------------------------------- demo
FROM base AS demo
# The seeded database lives in /data so compose can share it with parts-reuse through a named volume
# (Docker copies it into the empty volume on first start). Without compose, the image copy is used.
COPY --from=demo-data /app/backend/lazarus.db /data/lazarus.db
ENV DATABASE_URL=sqlite:////data/lazarus.db
RUN uv sync --frozen --no-dev
COPY --from=frontend-build /web/dist /app/frontend
ENV LAZARUS_FRONTEND_DIST=/app/frontend LAZARUS_ENV_FILE=/app/orchestrator/.env
CMD ["uvicorn", "lazarus_api.app:app_from_env", "--factory", "--host", "0.0.0.0", "--port", "8000"]
