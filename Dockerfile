FROM node:22-bookworm-slim AS web
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=secret,id=proxy_ca \
    if [ -s /run/secrets/proxy_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/proxy_ca; fi; \
    npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/uv
RUN --mount=type=secret,id=proxy_ca,mode=0444 \
    set -eu; \
    if [ -s /run/secrets/proxy_ca ]; then \
        sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources; \
        printf 'Acquire::https::CaInfo "/run/secrets/proxy_ca";\n' > /etc/apt/apt.conf.d/99proxy-ca; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends ffmpeg poppler-utils tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus; \
    rm -rf /var/lib/apt/lists/* /etc/apt/apt.conf.d/99proxy-ca
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=secret,id=proxy_ca \
    if [ -s /run/secrets/proxy_ca ]; then export SSL_CERT_FILE=/run/secrets/proxy_ca; fi; \
    uv sync --locked --no-dev --no-cache
COPY backend/app ./app
COPY backend/migrations ./migrations
COPY --from=web /app/frontend/dist /app/frontend/dist
RUN chmod -R a+rX /app/backend/app /app/backend/migrations /app/frontend \
    && groupadd -g 10001 media && useradd -u 10001 -g media -M media \
    && install -d -m 700 -o media -g media /data
ENV TMB_DATA_DIR=/data PYTHONDONTWRITEBYTECODE=1
USER media
EXPOSE 4173
CMD ["/app/backend/.venv/bin/python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "4173", "--no-access-log"]
