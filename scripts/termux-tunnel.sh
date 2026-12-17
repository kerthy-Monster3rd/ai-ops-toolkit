#!/usr/bin/env bash
# Termux Resilient Cloudflare Tunnel Supervisor for Gembridge (v7.0).
# Replaces fragile serveo SSH tunnels with HTTP/2 cloudflared + exponential backoff.
#
# Modes:
#   1) Quick Tunnel (zero config, ephemeral *.trycloudflare.com URL):
#        GEMBRIDGE_PORT=8765 bash _ai-ops/scripts/termux-tunnel.sh start
#   2) Named Tunnel (stable custom domain, recommended for zero-reconnect workflows):
#        CF_TOKEN_FILE="$HOME/.config/gembridge/cf-token" bash _ai-ops/scripts/termux-tunnel.sh start
#        # or: CF_TUNNEL_TOKEN="<token>" bash _ai-ops/scripts/termux-tunnel.sh start
#
# Subcommands: start | status | stop | doctor
# Flags: --once (no reconnect loop), --dry-run (print resolved command only)
set -euo pipefail

CMD="${1:-start}"
if [[ $# -gt 0 ]]; then
  shift
fi

ONCE=0
DRY_RUN=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --once) ONCE=1 ;;
    --dry-run) DRY_RUN=1 ;;
    -h|--help)
      sed -n '2,14p' "$0"
      exit 0
      ;;
    *)
      echo "ERROR: unknown argument: $1" >&2
      exit 2
      ;;
  esac
  shift
done

PORT="${GEMBRIDGE_PORT:-8765}"
HOST="${GEMBRIDGE_HOST:-127.0.0.1}"
PROTOCOL="${CF_PROTOCOL:-http2}"
LOG_DIR="${TUNNEL_LOG_DIR:-$HOME/.cache/gembridge-tunnel}"
PID_FILE="${LOG_DIR}/tunnel.pid"
LOG_FILE="${LOG_DIR}/tunnel.log"
TOKEN_FILE="${CF_TOKEN_FILE:-}"
TOKEN="${CF_TUNNEL_TOKEN:-}"
CLOUDFLARED_BIN="${CLOUDFLARED_BIN:-$(command -v cloudflared 2>/dev/null || true)}"

validate_port() {
  if ! [[ "$PORT" =~ ^[0-9]+$ ]] || (( PORT < 1024 || PORT > 65535 )); then
    echo "ERROR: GEMBRIDGE_PORT must be an integer in 1024..65535 (got: $PORT)" >&2
    exit 2
  fi
}

validate_protocol() {
  case "$PROTOCOL" in
    http2|quic|auto) ;;
    *)
      echo "ERROR: CF_PROTOCOL must be one of http2|quic|auto (got: $PROTOCOL)" >&2
      exit 2
      ;;
  esac
}

load_token() {
  if [[ -z "$TOKEN" && -n "$TOKEN_FILE" ]]; then
    if [[ ! -r "$TOKEN_FILE" ]]; then
      echo "ERROR: CF_TOKEN_FILE is not readable: $TOKEN_FILE" >&2
      exit 2
    fi
    TOKEN="$(tr -d '\r\n' < "$TOKEN_FILE")"
  fi
}

require_cloudflared() {
  if [[ -z "$CLOUDFLARED_BIN" || ! -x "$CLOUDFLARED_BIN" ]]; then
    echo "ERROR: cloudflared not found. Install in Termux via: pkg install cloudflared" >&2
    exit 127
  fi
}

check_local_port() {
  python3 - "$HOST" "$PORT" << 'PYEOF'
import socket, sys
host, port = sys.argv[1], int(sys.argv[2])
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(1.5)
try:
    s.connect((host, port))
    sys.exit(0)
except OSError:
    sys.exit(1)
finally:
    s.close()
PYEOF
}

acquire_wakelock() {
  if command -v termux-wake-lock >/dev/null 2>&1; then
    termux-wake-lock >/dev/null 2>&1 || true
  fi
}

release_wakelock() {
  if command -v termux-wake-unlock >/dev/null 2>&1; then
    termux-wake-unlock >/dev/null 2>&1 || true
  fi
}

cmd_doctor() {
  validate_port
  validate_protocol
  local cf_ver="missing"
  if [[ -n "$CLOUDFLARED_BIN" && -x "$CLOUDFLARED_BIN" ]]; then
    cf_ver="$("$CLOUDFLARED_BIN" --version 2>/dev/null | head -n 1 | tr -d '\r\n' || echo unknown)"
  fi
  local local_ok="false"
  if check_local_port; then
    local_ok="true"
  fi
  local wake_ok="false"
  if command -v termux-wake-lock >/dev/null 2>&1; then
    wake_ok="true"
  fi
  local mode="quick"
  load_token
  if [[ -n "$TOKEN" ]]; then
    mode="named"
  fi
  printf '{"passed":true,"mode":"%s","protocol":"%s","localTarget":"http://%s:%s","localListening":%s,"cloudflared":"%s","termuxWakeLock":%s}\n' \
    "$mode" "$PROTOCOL" "$HOST" "$PORT" "$local_ok" "$cf_ver" "$wake_ok"
}

cmd_status() {
  local running="false"
  local pid=""
  if [[ -f "$PID_FILE" ]]; then
    pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      running="true"
    fi
  fi
  printf '{"running":%s,"pid":"%s","logFile":"%s"}\n' "$running" "$pid" "$LOG_FILE"
}

cmd_stop() {
  if [[ -f "$PID_FILE" ]]; then
    local pid
    pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
    fi
    rm -f "$PID_FILE"
  fi
  release_wakelock
  echo '{"stopped":true}'
}

cmd_start() {
  validate_port
  validate_protocol
  load_token
  require_cloudflared

  local mode="quick"
  local -a cf_args=(tunnel --no-autoupdate --protocol "$PROTOCOL")
  if [[ -n "$TOKEN" ]]; then
    mode="named"
    cf_args+=(run)
  else
    cf_args+=(--url "http://${HOST}:${PORT}")
  fi

  if (( DRY_RUN == 1 )); then
    if [[ "$mode" == "named" ]]; then
      printf '{"dryRun":true,"mode":"named","protocol":"%s","tokenTransport":"env:TUNNEL_TOKEN","cmd":"TUNNEL_TOKEN=<REDACTED> %s tunnel --no-autoupdate --protocol %s run"}\n' \
        "$PROTOCOL" "$CLOUDFLARED_BIN" "$PROTOCOL"
    else
      printf '{"dryRun":true,"mode":"quick","protocol":"%s","target":"http://%s:%s","cmd":"%s tunnel --no-autoupdate --protocol %s --url http://%s:%s"}\n' \
        "$PROTOCOL" "$HOST" "$PORT" "$CLOUDFLARED_BIN" "$PROTOCOL" "$HOST" "$PORT"
    fi
    return 0
  fi

  mkdir -p "$LOG_DIR"
  echo "$$" > "$PID_FILE"
  acquire_wakelock

  CHILD_PID=""
  cleanup() {
    if [[ -n "${CHILD_PID:-}" ]] && kill -0 "${CHILD_PID}" 2>/dev/null; then
      kill "${CHILD_PID}" 2>/dev/null || true
    fi
    rm -f "$PID_FILE"
    release_wakelock
  }
  trap cleanup EXIT INT TERM

  if command -v termux-notification >/dev/null 2>&1; then
    termux-notification --id termux-tunnel --ongoing --title "Termux Tunnel (${mode})" --content "protocol=${PROTOCOL} target=${HOST}:${PORT}" >/dev/null 2>&1 || true
  fi
  local backoff=2
  while true; do
    if [[ -f "$LOG_FILE" ]] && [[ "$(wc -c < "$LOG_FILE" 2>/dev/null || echo 0)" -gt 5242880 ]]; then
      mv -f "$LOG_FILE" "${LOG_FILE}.1" 2>/dev/null || true
    fi
    echo "[termux-tunnel] starting mode=${mode} protocol=${PROTOCOL} target=http://${HOST}:${PORT}" | tee -a "$LOG_FILE"
    if [[ "$mode" == "named" ]]; then
      TUNNEL_TOKEN="$TOKEN" "$CLOUDFLARED_BIN" "${cf_args[@]}" 2>&1 | tee -a "$LOG_FILE" &
    else
      "$CLOUDFLARED_BIN" "${cf_args[@]}" 2>&1 | tee -a "$LOG_FILE" &
    fi
    CHILD_PID=$!
    set +e
    wait "${CHILD_PID}"
    local rc=$?
    set -e
    CHILD_PID=""
    if (( ONCE == 1 )); then
      return "$rc"
    fi
    echo "[termux-tunnel] exited rc=${rc}; reconnecting in ${backoff}s..." | tee -a "$LOG_FILE"
    sleep "$backoff"
    if (( backoff < 30 )); then
      backoff=$(( backoff * 2 ))
      if (( backoff > 30 )); then
        backoff=30
      fi
    fi
  done
}

case "$CMD" in
  start) cmd_start ;;
  status) cmd_status ;;
  stop) cmd_stop ;;
  doctor) cmd_doctor ;;
  *)
    echo "ERROR: unknown subcommand: $CMD (expected start|status|stop|doctor)" >&2
    exit 2
    ;;
esac
