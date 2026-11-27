#!/usr/bin/env bash
# Start the LangChain OpenWiki visualizer only.
# README: "Explore your wiki" → openwiki visualize openwiki --port <port> --no-open
# Does not call start_local.sh and does not stop other node/python processes.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VENDOR="$ROOT/vendor/openwiki-langchain"
CLI="$VENDOR/dist/cli/cli.js"
WIKI="$VENDOR/openwiki"
PORT="${OPENWIKI_PORT:-4321}"
LOG="$ROOT/logs/openwiki.log"
PID_FILE="$ROOT/storage/openwiki-langchain/visualize.pid"

if [[ ! -f "$CLI" ]]; then
  echo "缺少 $CLI。在 vendor/openwiki-langchain 执行 pnpm install && pnpm run build" >&2
  exit 1
fi
if [[ ! -d "$WIKI" ]]; then
  echo "缺少上游维基目录 $WIKI" >&2
  exit 1
fi

if curl -sf -o /dev/null "http://127.0.0.1:${PORT}/"; then
  echo "OpenWiki 可视化已在 http://127.0.0.1:${PORT}/ 运行"
  exit 0
fi

mkdir -p "$ROOT/logs" "$ROOT/storage/openwiki-langchain"
# New session so the visualizer survives the launcher exiting (macOS has no setsid binary).
"$ROOT/venv/bin/python" - "$CLI" "$WIKI" "$PORT" "$LOG" "$PID_FILE" "$VENDOR" <<'PY'
import subprocess
import sys
from pathlib import Path

cli, wiki, port, log_path, pid_file, vendor = sys.argv[1:7]
log_file = open(log_path, "a", encoding="utf-8")
proc = subprocess.Popen(
    ["node", cli, "visualize", wiki, "--port", port, "--no-open"],
    cwd=vendor,
    stdout=log_file,
    stderr=subprocess.STDOUT,
    stdin=subprocess.DEVNULL,
    start_new_session=True,
)
Path(pid_file).write_text(f"{proc.pid}\n", encoding="utf-8")
PY

for _ in $(seq 1 40); do
  if curl -sf -o /dev/null "http://127.0.0.1:${PORT}/"; then
    echo "OpenWiki 可视化已启动: http://127.0.0.1:${PORT}/"
    exit 0
  fi
  sleep 0.5
done

echo "启动后健康检查未通过，查看 $LOG" >&2
exit 1
