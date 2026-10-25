#!/usr/bin/env bash
# mac-demo.sh: run the free public NEXUS demo from this Mac, on the real MLX backend.
# Serves: plan section 6, ADR 0008. Every module is live; real QLoRA training runs on Apple
# Silicon, which no free cloud host can offer.
# Connects: `make demo-mac` runs this. `make demo-funnel` then puts Tailscale Funnel in front of
# port 8100, giving a fixed public https://<machine>.<tailnet>.ts.net address. The demo only
# answers while this script runs and the Mac is awake. docs/DEPLOYMENT.md has the full guide.
#
# Steps:
#   1. Create the demo's own data folder and, once, a random demo key (both git-ignored).
#   2. Build the web app into frontend/dist, so the API can serve it at / (one URL).
#   3. Start the API on 127.0.0.1:8100 with public-safe settings, keeping the Mac awake.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEMO_DIR="$ROOT/data/public-demo"     # separate from data/, so dev work and the demo never mix
KEY_FILE="$DEMO_DIR/demo-key.txt"
PORT="${NEXUS_DEMO_PORT:-8100}"       # not 8000, so `make dev` can run at the same time

# --- 1. data folder and demo key ------------------------------------------------------------
mkdir -p "$DEMO_DIR"
if [ ! -s "$KEY_FILE" ]; then
  openssl rand -hex 16 > "$KEY_FILE"   # the key friends need to make changes on the demo
fi
chmod 600 "$KEY_FILE"

# --- 2. web app -----------------------------------------------------------------------------
# An empty VITE_API_URL makes the app call the API on its own address, i.e. this server.
echo "› building the web app"
(cd "$ROOT/frontend" && VITE_API_URL="" VITE_DEMO_MODE=true npm run build --silent)

# --- 3. API with public-safe settings -------------------------------------------------------
export NEXUS_ENV=prod
export NEXUS_HOST=127.0.0.1                      # only Tailscale reaches it from outside
export NEXUS_PORT="$PORT"
export NEXUS_BACKEND="${NEXUS_BACKEND:-mlx}"
export NEXUS_MODEL="${NEXUS_MODEL:-qwen2.5-0.5b-4bit}"   # small and fast; M1 would pick 3B here
export NEXUS_DATA_DIR="$DEMO_DIR"
export NEXUS_FRONTEND_DIST="$ROOT/frontend/dist"
export NEXUS_DEMO_MODE=true                      # honest banner in the UI
export NEXUS_DEMO_API_KEY="$(cat "$KEY_FILE")"   # changes need X-API-Key; chat stays open
export NEXUS_SANDBOX_EXECUTION=false             # never run visitors' code on this laptop
export NEXUS_SEED_ON_EMPTY=true                  # sample task, adapter and dashboard data
export NEXUS_MAX_TRAIN_STEPS="${NEXUS_MAX_TRAIN_STEPS:-100}"
export NEXUS_CLOUD_PROVIDER=mock                 # escalation never spends real money
export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}"     # models come from the local cache (make setup-mlx)
export HF_HUB_DISABLE_TELEMETRY=1

cat <<MSG

  NEXUS public demo
  ─────────────────
  Local address : http://127.0.0.1:$PORT
  Backend       : $NEXUS_BACKEND on $NEXUS_MODEL
  Demo key      : $(cat "$KEY_FILE")
                  (share it only with friends; it is stored in data/public-demo/demo-key.txt)
  Go public     : make demo-funnel        (in another terminal)
  Stop          : Ctrl+C here, then make demo-funnel-off

MSG

# caffeinate keeps the Mac from sleeping while the demo runs (-s works on mains power only).
exec caffeinate -ims uv --directory "$ROOT/backend" run --no-sync \
  uvicorn nexus.main:app --host 127.0.0.1 --port "$PORT"
