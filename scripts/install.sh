#!/usr/bin/env bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
command -v uv >/dev/null || { echo 'Установите uv: https://docs.astral.sh/uv/getting-started/installation/' >&2; exit 1; }
command -v npm >/dev/null || { echo 'Установите Node.js 22 LTS и npm.' >&2; exit 1; }
uv sync --project "$root/backend" --locked --python 3.12
cd "$root/frontend"
npm ci --no-audit --no-fund
npm run build
