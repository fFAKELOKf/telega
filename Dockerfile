# syntax=docker/dockerfile:1.7
# Pin the BuildKit frontend for secret/cache mounts and COPY permissions.

FROM node:22-bookworm-slim AS web
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=secret,id=proxy_ca \
    --mount=type=cache,target=/root/.npm \
    if [ -s /run/secrets/proxy_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/proxy_ca; fi; \
    npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
RUN --mount=type=secret,id=proxy_ca,mode=0444 \
    set -eu; \
    if [ -s /run/secrets/proxy_ca ]; then \
        sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources; \
        printf 'Acquire::https::CaInfo "/run/secrets/proxy_ca";\n' > /etc/apt/apt.conf.d/99proxy-ca; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends ffmpeg poppler-utils tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus; \
    rm -rf /var/lib/apt/lists/* /etc/apt/apt.conf.d/99proxy-ca; \
    groupadd -g 10001 media; \
    useradd -u 10001 -g media -M media; \
    install -d -m 700 -o media -g media /data
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/uv
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=secret,id=proxy_ca \
    --mount=type=cache,target=/root/.cache/uv \
    if [ -s /run/secrets/proxy_ca ]; then export SSL_CERT_FILE=/run/secrets/proxy_ca; fi; \
    UV_LINK_MODE=copy uv sync --locked --no-dev
COPY --chmod=0755 backend/migrations ./migrations
COPY --from=web --chmod=0755 /app/frontend/dist /app/frontend/dist
COPY --chmod=0755 backend/app ./app
ENV PATH="/app/backend/.venv/bin:$PATH" \
    TMB_DATA_DIR=/data \
    NO_PROXY=127.0.0.1,localhost \
    PYTHONDONTWRITEBYTECODE=1
USER media
EXPOSE 4173
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=5 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:4173/api/health', timeout=3).close()"]
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "4173", "--no-access-log"]
