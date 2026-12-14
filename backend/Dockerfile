# Build from the repository root (the build context must include frontend/ and backend/):
#   docker build -f backend/Dockerfile .
# or use docker compose, which sets this context.

# ---- Stage 1: build the web app into backend/app/static (frontend/vite.config.ts sets outDir to ../backend/app/static)
FROM node:22-alpine AS frontend

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build
# Output is now at /build/backend/app/static

# ---- Stage 2: runtime
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN groupadd --system graveyard \
    && useradd --system --gid graveyard --home-dir /app --shell /usr/sbin/nologin graveyard

WORKDIR /app

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY backend/migrations ./migrations
COPY backend/alembic.ini backend/run.py ./
COPY --from=frontend /build/backend/app/static ./app/static

# The SQLite default (sqlite:///./data/graveyard.db) resolves to /app/data.
RUN mkdir -p /app/data && chown -R graveyard:graveyard /app/data

USER graveyard

# run.py binds GRAVEYARD_HOST; 0.0.0.0 makes the port reachable from outside the container.
ENV GRAVEYARD_HOST=0.0.0.0 \
    GRAVEYARD_PORT=8000

VOLUME ["/app/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/v1/health' % os.environ.get('GRAVEYARD_PORT', '8000'), timeout=4)"

CMD ["python", "run.py"]
