#!/usr/bin/env bash
# Start the website with its database.
#   scripts/web_demo.sh           on this computer only
#   scripts/web_demo.sh tunnel    reachable by another computer through a Cloudflare Quick Tunnel
# Ctrl+C stops the website and the tunnel. MongoDB keeps running: scripts/mongo_local.py stop
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${PORT:-8765}"
PY=.venv/bin/python

"$PY" scripts/mongo_local.py start
set -a; . ./.env; set +a

if [[ "${1:-}" != tunnel ]]; then
  exec .venv/bin/pyvault serve --web --stats --port "$PORT"
fi

if [[ -z "${PYVAULT_DEMO_SECRET:-}" ]]; then
  PYVAULT_DEMO_SECRET="$("$PY" -c 'import secrets; print(secrets.token_urlsafe(18))')"
  echo "PYVAULT_DEMO_SECRET=$PYVAULT_DEMO_SECRET" >> .env
  export PYVAULT_DEMO_SECRET
fi

LOG="$(mktemp)"
env -u PYVAULT_MONGO_URI -u PYVAULT_DEMO_SECRET cloudflared tunnel --no-autoupdate --url "http://127.0.0.1:$PORT" > "$LOG" 2>&1 &
TUNNEL=$!
trap 'kill "$TUNNEL" 2>/dev/null || true; rm -f -- "$LOG"' EXIT
ADDRESS=""
for _ in $(seq 60); do
  ADDRESS="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG" | head -1 || true)"
  [[ -n "$ADDRESS" ]] && break
  kill -0 "$TUNNEL" 2>/dev/null || break
  sleep 0.5
done
if [[ -z "$ADDRESS" ]]; then
  echo "The tunnel did not start:" >&2
  tail -5 "$LOG" >&2
  exit 1
fi
echo
echo "Open this on both computers:  $ADDRESS"
echo "Access secret: the PYVAULT_DEMO_SECRET line in .env. Share it privately."
echo
.venv/bin/pyvault serve --public-demo --behind-cloudflare --web --web-origin "$ADDRESS" --stats --port "$PORT"
