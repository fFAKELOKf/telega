#!/usr/bin/env bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root/backend"
if [[ ! -x .venv/bin/python || ! -f ../frontend/dist/index.html ]]; then
  echo 'Сначала запустите ./scripts/install.sh.' >&2
  exit 1
fi
exec .venv/bin/python -m app
