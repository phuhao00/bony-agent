#!/usr/bin/env bash
# Start the vendored FreeLLMAPI proxy on 127.0.0.1:3001.
# Does not kill other node/python processes. Data stays in storage/temp/freellmapi.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VENDOR="$ROOT/vendor/freellmapi"
DATA="$ROOT/storage/temp/freellmapi"
ENV_FILE="$DATA/.env"
DB="$DATA/data/freeapi.db"

if [[ ! -f "$VENDOR/server/dist/index.js" ]]; then
  echo "缺少 $VENDOR/server/dist/index.js。先在 vendor/freellmapi 执行 npm install && npm run build" >&2
  exit 1
fi
if [[ ! -f "$ENV_FILE" ]]; then
  echo "缺少本地加密配置 $ENV_FILE（不要把密钥写进 git）" >&2
  exit 1
fi
if [[ ! -f "$DB" ]]; then
  echo "缺少数据库 $DB" >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

export HOST=127.0.0.1
export PORT="${PORT:-3001}"
export FREEAPI_ENV_PATH="$ENV_FILE"
export FREEAPI_DB_PATH="$DB"
export NODE_ENV="${NODE_ENV:-production}"
export FREELLMAPI_SERVE_DASHBOARD=0

cd "$VENDOR"
exec node server/dist/index.js
