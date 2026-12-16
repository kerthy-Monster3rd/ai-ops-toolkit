#!/usr/bin/env bash
set -euo pipefail

# Turn-1 Cloud Sandbox Bootstrap & Probe (Universal v6.4)
# Safe against BASH_ENV side effects, tracks degradedTools, supports --strict-tools fail-fast,
# user-space Node LTS, pnpm, Go 1.22, Python tools, and Rust runtime probing.
# Usage:
#   python3 _ai-ops/scripts/bootstrap.py \
#     [--repo <dir>] [--profile <ts-node|python|web-ui|fullstack-api|monorepo-ts|go|rust|auto|generic>] \
#     [--node-major <18|20|22>] [--pkg-manager <auto|npm|pnpm|bun>] [--ensure-tools] [--strict-tools] \
#     [--install "<cmd>"] [--check "<cmd>"] [--json-out <file>]

unset BASH_ENV || true
export PATH="$HOME/.local/node/bin:$HOME/.local/go/bin:$HOME/.local/bin:$HOME/.bun/bin:$HOME/.cargo/bin:/usr/local/go/bin:$HOME/go/bin:$PATH"

REPO_DIR=""
PROFILE="auto"
NODE_MAJOR_REQ=""
PKG_MANAGER="auto"
ENSURE_TOOLS=0
STRICT_TOOLS=0
INSTALL_CMD=""
CHECK_CMD=""
JSON_OUT=""
DEGRADED_TOOLS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo) REPO_DIR="$2"; shift 2 ;;
    --profile) PROFILE="$2"; shift 2 ;;
    --node-major) NODE_MAJOR_REQ="$2"; shift 2 ;;
    --pkg-manager) PKG_MANAGER="$2"; shift 2 ;;
    --ensure-tools) ENSURE_TOOLS=1; shift 1 ;;
    --strict-tools) STRICT_TOOLS=1; shift 1 ;;
    --install) INSTALL_CMD="$2"; shift 2 ;;
    --check) CHECK_CMD="$2"; shift 2 ;;
    --json-out) JSON_OUT="$2"; shift 2 ;;
    -h|--help)
      echo "Usage: $0 [--repo <dir>] [--profile <name>] [--node-major <N>] [--pkg-manager <auto|npm|pnpm|bun>] [--ensure-tools] [--strict-tools] [--install \"<cmd>\"] [--check \"<cmd>\"] [--json-out <file>]"
      exit 0
      ;;
    *) echo "Unknown arg: $1" >&2; exit 2 ;;
  esac
done

REPO_NAME="greenfield"
BRANCH="n/a"
if [[ -n "$REPO_DIR" ]]; then
  if [[ ! -d "$REPO_DIR" ]]; then
    echo "ERROR: repo directory not found: $REPO_DIR" >&2
    exit 1
  fi
  REPO_DIR="$(cd "$REPO_DIR" && pwd)"
  REPO_NAME="$(basename "$REPO_DIR")"
  if [[ -d "$REPO_DIR/.git" ]]; then
    BRANCH="$(git -C "$REPO_DIR" branch --show-current 2>/dev/null || echo detached)"
  fi
  if [[ "$PKG_MANAGER" == "auto" ]]; then
    if [[ -f "$REPO_DIR/pnpm-lock.yaml" || -f "$REPO_DIR/pnpm-workspace.yaml" ]]; then
      PKG_MANAGER="pnpm"
    elif [[ -f "$REPO_DIR/bun.lockb" || -f "$REPO_DIR/bun.lock" ]]; then
      PKG_MANAGER="bun"
    elif [[ -f "$REPO_DIR/package.json" ]]; then
      PKG_MANAGER="npm"
    fi
  fi
  if [[ "$PROFILE" == "auto" ]]; then
    if [[ -f "$REPO_DIR/Cargo.toml" ]]; then
      PROFILE="rust"
    elif [[ -f "$REPO_DIR/go.mod" ]]; then
      PROFILE="go"
    elif [[ -f "$REPO_DIR/pnpm-workspace.yaml" || -f "$REPO_DIR/turbo.json" ]]; then
      PROFILE="monorepo-ts"
    else
      HAS_PKG=0
      HAS_PY=0
      [[ -f "$REPO_DIR/package.json" ]] && HAS_PKG=1
      [[ -f "$REPO_DIR/pyproject.toml" || -f "$REPO_DIR/requirements.txt" ]] && HAS_PY=1
      if [[ "$HAS_PKG" -eq 1 && "$HAS_PY" -eq 1 ]]; then
        PROFILE="fullstack-api"
      elif [[ "$HAS_PKG" -eq 1 ]]; then
        PROFILE="ts-node"
      elif [[ "$HAS_PY" -eq 1 ]]; then
        PROFILE="python"
      else
        PROFILE="web-ui"
      fi
    fi
  fi
  if [[ -z "$NODE_MAJOR_REQ" && -f "$REPO_DIR/package.json" ]]; then
    NODE_MAJOR_REQ="$(python3 - "$REPO_DIR/package.json" << 'EOF'
import json, re, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    eng = str(data.get("engines", {}).get("node", ""))
    m = re.search(r"(\d+)", eng)
    print(m.group(1) if m else "")
except Exception:
    print("")
EOF
)"
  fi
elif [[ "$PROFILE" == "auto" ]]; then
  PROFILE="generic"
fi

if [[ "$PROFILE" == "monorepo-ts" && "$PKG_MANAGER" == "auto" ]]; then
  PKG_MANAGER="pnpm"
fi

ensure_userspace_node() {
  local target_major="$1"
  local cur_major
  cur_major="$(node -v 2>/dev/null | sed -E 's/^v([0-9]+).*/\1/' || echo 0)"
  if [[ "$cur_major" -ge "$target_major" ]]; then
    return 0
  fi
  local arch
  arch="$(uname -m)"
  if [[ "$arch" != "x86_64" ]]; then
    DEGRADED_TOOLS+=("node-${target_major}-unsupported-arch")
    return 0
  fi
  local ver=""
  case "$target_major" in
    20) ver="v20.19.0" ;;
    22) ver="v22.14.0" ;;
    *) ver="v20.19.0" ;;
  esac
  local url="https://nodejs.org/dist/${ver}/node-${ver}-linux-x64.tar.xz"
  local tmp_tar="/tmp/node-${ver}.tar.xz"
  echo "INFO: installing user-space Node ${ver} into $HOME/.local/node ..." >&2
  if curl -fsSL -A 'Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)' "$url" -o "$tmp_tar"; then
    rm -rf "$HOME/.local/node"
    mkdir -p "$HOME/.local/node"
    tar -xJf "$tmp_tar" -C "$HOME/.local/node" --strip-components=1
    rm -f "$tmp_tar"
    export PATH="$HOME/.local/node/bin:$PATH"
    grep -q '\.local/node/bin' "$HOME/.bashrc" 2>/dev/null || echo 'export PATH="$HOME/.local/node/bin:$PATH"' >> "$HOME/.bashrc"
  else
    DEGRADED_TOOLS+=("node-${target_major}")
  fi
}

ensure_userspace_go() {
  if command -v go >/dev/null 2>&1; then
    return 0
  fi
  local arch
  arch="$(uname -m)"
  if [[ "$arch" != "x86_64" ]]; then
    DEGRADED_TOOLS+=("go-unsupported-arch")
    return 0
  fi
  local ver="1.22.12"
  local url="https://go.dev/dl/go${ver}.linux-amd64.tar.gz"
  local tmp_tar="/tmp/go${ver}.linux-amd64.tar.gz"
  echo "INFO: installing user-space Go ${ver} into $HOME/.local/go ..." >&2
  if curl -fsSL -A 'Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)' "$url" -o "$tmp_tar"; then
    rm -rf "$HOME/.local/go"
    mkdir -p "$HOME/.local"
    tar -xzf "$tmp_tar" -C "$HOME/.local"
    rm -f "$tmp_tar"
    export PATH="$HOME/.local/go/bin:$PATH"
    grep -q '\.local/go/bin' "$HOME/.bashrc" 2>/dev/null || echo 'export PATH="$HOME/.local/go/bin:$PATH"' >> "$HOME/.bashrc"
  else
    rm -f "$tmp_tar"
    DEGRADED_TOOLS+=("go")
  fi
}

if [[ "$ENSURE_TOOLS" -eq 1 ]]; then
  mkdir -p "$HOME/.local/bin"
  grep -q '\.local/bin' "$HOME/.bashrc" 2>/dev/null || echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$HOME/.bashrc"
  if [[ -n "$NODE_MAJOR_REQ" ]] && [[ "$PROFILE" == "ts-node" || "$PROFILE" == "fullstack-api" || "$PROFILE" == "monorepo-ts" || "$PROFILE" == "generic" ]]; then
    ensure_userspace_node "$NODE_MAJOR_REQ"
  fi
  if [[ "$PROFILE" == "go" ]]; then
    ensure_userspace_go
  fi
  if [[ "$PKG_MANAGER" == "pnpm" || "$PROFILE" == "monorepo-ts" ]] && ! pnpm -v >/dev/null 2>&1; then
    rm -f "$HOME/.local/bin/pnpm" "$HOME/.local/bin/pnpx" 2>/dev/null || true
    if command -v npm >/dev/null 2>&1; then
      npm install -g --prefix "$HOME/.local" --silent pnpm >/dev/null 2>&1 || DEGRADED_TOOLS+=("pnpm")
    else
      DEGRADED_TOOLS+=("pnpm")
    fi
    pnpm -v >/dev/null 2>&1 || DEGRADED_TOOLS+=("pnpm")
  fi
  if [[ "$PROFILE" == "python" || "$PROFILE" == "fullstack-api" ]]; then
    MISSING_PY_TOOLS=()
    for t in ruff pyright pytest pip-audit; do
      command -v "$t" >/dev/null 2>&1 || MISSING_PY_TOOLS+=("$t")
    done
    if ! python3 -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('pytest_cov') else 1)" 2>/dev/null; then
      MISSING_PY_TOOLS+=("pytest-cov")
    fi
    if [[ ${#MISSING_PY_TOOLS[@]} -gt 0 ]]; then
      if ! pip3 install --user --quiet "${MISSING_PY_TOOLS[@]}" >/dev/null 2>&1 \
         && ! pip3 install --user --break-system-packages --quiet "${MISSING_PY_TOOLS[@]}" >/dev/null 2>&1; then
        DEGRADED_TOOLS+=("python-tools")
      fi
    fi
  fi
fi

# Profile-scoped required tool integrity check (populates degradedTools accurately)
if [[ "$PROFILE" == "go" ]] && ! command -v go >/dev/null 2>&1; then
  DEGRADED_TOOLS+=("go")
fi
if [[ "$PROFILE" == "rust" ]]; then
  command -v cargo >/dev/null 2>&1 || DEGRADED_TOOLS+=("cargo")
  command -v rustc >/dev/null 2>&1 || DEGRADED_TOOLS+=("rustc")
fi
if [[ "$PROFILE" == "ts-node" || "$PROFILE" == "monorepo-ts" ]]; then
  command -v node >/dev/null 2>&1 || DEGRADED_TOOLS+=("node")
  command -v npm >/dev/null 2>&1 || DEGRADED_TOOLS+=("npm")
fi

NODE_VER="$(node -v 2>/dev/null || echo missing)"
NPM_VER="$(npm -v 2>/dev/null || echo missing)"
PNPM_VER="$(pnpm -v 2>/dev/null || echo missing)"
PY_VER="$(python3 --version 2>/dev/null | awk '{print $2}' || echo missing)"
GO_VER="$(go version 2>/dev/null | awk '{print $3}' || echo missing)"
RUSTC_VER="$(rustc --version 2>/dev/null | awk '{print $2}' || echo missing)"
CARGO_VER="$(cargo --version 2>/dev/null | awk '{print $2}' || echo missing)"
GIT_VER="$(git --version 2>/dev/null | head -n 1 | awk '{print $3}' | tr -d '\r\n' || echo missing)"
RG_VER="$(rg --version 2>/dev/null | head -n 1 | awk '{print $2}' || echo missing)"
RUFF_VER="$(ruff --version 2>/dev/null | head -n 1 | awk '{print $2}' | tr -d '\r\n' || echo missing)"
PYRIGHT_VER="$(pyright --version 2>/dev/null | head -n 1 | awk '{print $2}' | tr -d '\r\n' || echo missing)"
PYTEST_VER="$(pytest --version 2>/dev/null | head -n 1 | awk '{print $2}' | tr -d '\r\n' || echo missing)"
PIP_AUDIT_VER="$(pip-audit --version 2>/dev/null | head -n 1 | awk '{print $2}' | tr -d '\r\n' || echo missing)"

CHROMIUM_BIN=""
for cand in chromium chromium-browser google-chrome; do
  if command -v "$cand" >/dev/null 2>&1; then
    CHROMIUM_BIN="$cand"
    break
  fi
done

VISUAL_STATUS="n/a"
if [[ -n "$CHROMIUM_BIN" ]]; then
  PY_VISUAL_OK="$(python3 - << 'EOF'
import importlib.util
mods = ("PIL", "numpy", "websockets", "requests")
print("ok" if all(importlib.util.find_spec(m) is not None for m in mods) else "partial")
EOF
)"
  if [[ "$PY_VISUAL_OK" == "ok" ]]; then
    VISUAL_STATUS="chromium/cdp"
  else
    VISUAL_STATUS="chromium-only"
  fi
fi

BASELINE="SKIPPED"
if [[ -n "$REPO_DIR" && -n "$INSTALL_CMD" ]]; then
  (cd "$REPO_DIR" && eval "$INSTALL_CMD")
fi

if [[ -n "$REPO_DIR" && -n "$CHECK_CMD" ]]; then
  if (cd "$REPO_DIR" && eval "$CHECK_CMD"); then
    BASELINE="PASS"
  else
    BASELINE="FAIL"
  fi
fi

DEGRADED_JSON="[]"
if [[ ${#DEGRADED_TOOLS[@]} -gt 0 ]]; then
  DEGRADED_JSON="$(printf '%s\n' "${DEGRADED_TOOLS[@]}" | python3 -c 'import json,sys; print(json.dumps(sorted(set(l.strip() for l in sys.stdin if l.strip()))))')"
fi

JSON_PAYLOAD="$(cat <<EOF
{
  "schemaVersion": 6,
  "repo": "$REPO_NAME",
  "branch": "$BRANCH",
  "profile": "$PROFILE",
  "pkgManager": "$PKG_MANAGER",
  "strictTools": $( [[ "$STRICT_TOOLS" -eq 1 ]] && echo "true" || echo "false" ),
  "runtime": {
    "node": "$NODE_VER",
    "npm": "$NPM_VER",
    "pnpm": "$PNPM_VER",
    "python": "$PY_VER",
    "go": "$GO_VER",
    "rustc": "$RUSTC_VER",
    "cargo": "$CARGO_VER",
    "git": "$GIT_VER",
    "rg": "$RG_VER",
    "ruff": "$RUFF_VER",
    "pyright": "$PYRIGHT_VER",
    "pytest": "$PYTEST_VER",
    "pipAudit": "$PIP_AUDIT_VER"
  },
  "visual": "$VISUAL_STATUS",
  "degradedTools": $DEGRADED_JSON,
  "baseline": "$BASELINE"
}
EOF
)"

if [[ -n "$JSON_OUT" ]]; then
  mkdir -p "$(dirname "$JSON_OUT")"
  printf '%s\n' "$JSON_PAYLOAD" > "$JSON_OUT"
fi

printf '%s\n' "$JSON_PAYLOAD"
echo "[Sandbox Ready v6.4] repo=$REPO_NAME | branch=$BRANCH | profile=$PROFILE | runtime=node $NODE_VER / py $PY_VER / go $GO_VER | visual=$VISUAL_STATUS | degraded=${#DEGRADED_TOOLS[@]} | baseline=$BASELINE"

if [[ "$STRICT_TOOLS" -eq 1 && ${#DEGRADED_TOOLS[@]} -gt 0 ]]; then
  echo "ERROR: --strict-tools enabled and degradedTools is non-empty: $DEGRADED_JSON" >&2
  exit 1
fi

if [[ "$BASELINE" == "FAIL" ]]; then
  exit 1
fi
