#!/usr/bin/env bash
# Parameterized Cloudflare Tunnel starter template for Termux Gembridge gateway.
# Usage:
#   Quick tunnel (ephemeral URL, dev only):
#     GEMBRIDGE_PORT=8765 bash _ai-ops/templates/termux-tunnel.example.sh
#   Named tunnel (stable domain, token passed via TUNNEL_TOKEN env — never CLI --token):
#     CF_TUNNEL_TOKEN="<your-token>" bash _ai-ops/templates/termux-tunnel.example.sh
set -euo pipefail

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "ERROR: cloudflared not found. Install via: pkg install cloudflared" >&2
  exit 1
fi

if [[ -n "${CF_TUNNEL_TOKEN:-}" ]]; then
  export TUNNEL_TOKEN="$CF_TUNNEL_TOKEN"
  exec cloudflared tunnel --no-autoupdate --protocol http2 run
fi

PORT="${GEMBRIDGE_PORT:-8765}"
exec cloudflared tunnel --no-autoupdate --protocol http2 --url "http://127.0.0.1:${PORT}"
