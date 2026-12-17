#!/usr/bin/env bash
set -euo pipefail

# Turn-1 Cloud Sandbox Bootstrap & Probe (Universal v7.0)
# Safe against BASH_ENV side effects, reads .nvmrc -> package.json engines.node -> profile,
# verifies full semver & tarball SHA-256, tracks degradedTools (including chromium/visual),
# supports --strict-tools fail-fast, x86_64 + arm64, venv-safe pip, and $HOME/.local/env.sh.
# Usage:
#   python3 _ai-ops/scripts/bootstrap.py \
#     [--repo <dir>] [--profile <ts-node|python|web-ui|fullstack-api|monorepo-ts|go|rust|auto|generic>] \
#     [--node-major <20|22>] [--pkg-manager <auto|npm|pnpm|bun>] [--ensure-tools] [--strict-tools] \
#     [--install "<cmd>"] [--check "<cmd>"] [--json-out <file>]

unset BASH_ENV || true
export PATH="$HOME/.local/node/bin:$HOME/.local/go/bin:$HOME/.local/bin:$HOME/.bun/bin:$HOME/.cargo/bin:/usr/local/go/bin:$HOME/go/bin:$PATH"

UA='Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)'
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROFILES_DIR="$(cd "$SCRIPT_DIR/../profiles" && pwd)"

REPO_DIR=""
PROFILE="auto"
NODE_REQ=""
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
    --node-major) NODE_REQ="$2"; shift 2 ;;
    --pkg-manager) PKG_MANAGER="$2"; shift 2 ;;
    --ensure-tools) ENSURE_TOOLS=1; shift 1 ;;
    --strict-tools) STRICT_TOOLS=1; shift 1 ;;
    --install) INSTALL_CMD="$2"; shift 2 ;;
    --check) CHECK_CMD="$2"; shift 2 ;;
    --json-out) JSON_OUT="$2"; shift 2 ;;
    -h|--help)
      echo "Usage: $0 [--repo <dir>] [--profile <name>] [--node-major <N|X.Y.Z>] [--pkg-manager <auto|npm|pnpm|bun>] [--ensure-tools] [--strict-tools] [--install \"<cmd>\"] [--check \"<cmd>\"] [--json-out <file>]"
      exit 0
      ;;
    *) echo "Unknown arg: $1" >&2; exit 2 ;;
  esac
done

# Prefer a larger tmp directory under repo parent / working_dir when / overlay is small
TMP_BASE="${TMPDIR:-/tmp}"
if [[ -n "$REPO_DIR" && -d "$REPO_DIR" ]]; then
  PARENT_TMP="$(cd "$REPO_DIR/.." && pwd)/.tmp-ai-ops"
  ROOT_AVAIL_KB="$(df -Pk /tmp 2>/dev/null | awk 'NR==2{print $4}' || echo 0)"
  PARENT_AVAIL_KB="$(df -Pk "$(cd "$REPO_DIR/.." && pwd)" 2>/dev/null | awk 'NR==2{print $4}' || echo 0)"
  if [[ "$PARENT_AVAIL_KB" -gt "$ROOT_AVAIL_KB" && "$ROOT_AVAIL_KB" -lt 4194304 ]]; then
    mkdir -p "$PARENT_TMP"
    TMP_BASE="$PARENT_TMP"
    export TMPDIR="$TMP_BASE"
  fi
fi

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
  if [[ -z "$NODE_REQ" ]]; then
    NODE_REQ="$(python3 - "$REPO_DIR" "$PROFILES_DIR/$PROFILE.json" << 'EOF'
import json, pathlib, re, sys

repo = pathlib.Path(sys.argv[1])
profile_file = pathlib.Path(sys.argv[2])

def parse_ver_tuple(s: str):
    m = re.search(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", s)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))

# 1. .nvmrc is the highest-precedence Single Source of Truth
nvmrc = repo / ".nvmrc"
if nvmrc.is_file():
    raw = nvmrc.read_text(encoding="utf-8", errors="ignore").strip()
    if raw.lower().startswith("lts"):
        print("22.12.0")
        sys.exit(0)
    vt = parse_ver_tuple(raw)
    if vt:
        print(f"{vt[0]}.{vt[1]}.{vt[2]}")
        sys.exit(0)

# 2. package.json engines.node (take highest lower-bound across || alternatives)
pkg = repo / "package.json"
if pkg.is_file():
    try:
        data = json.loads(pkg.read_text(encoding="utf-8"))
        eng = str(data.get("engines", {}).get("node", ""))
        candidates = []
        for alt in eng.split("||"):
            vt = parse_ver_tuple(alt)
            if vt:
                candidates.append(vt)
        if candidates:
            best = max(candidates)
            print(f"{best[0]}.{best[1]}.{best[2]}")
            sys.exit(0)
    except Exception:
        pass

# 3. Fallback to profile minNodeMajor
if profile_file.is_file():
    try:
        pdata = json.loads(profile_file.read_text(encoding="utf-8"))
        mn = pdata.get("runtime", {}).get("minNodeMajor")
        if isinstance(mn, int):
            print(f"{mn}.0.0")
            sys.exit(0)
    except Exception:
        pass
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

node_meets_req() {
  local req="$1"
  local cur
  cur="$(node -v 2>/dev/null || echo '')"
  python3 - "$cur" "$req" << 'EOF'
import re, sys
cur_s, req_s = sys.argv[1], sys.argv[2]
def parse(s):
    m = re.search(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", s or "")
    return (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0)) if m else (0, 0, 0)
c, r = parse(cur_s), parse(req_s)
sys.exit(0 if c >= r and r[0] > 0 else 1)
EOF
}

write_local_env() {
  mkdir -p "$HOME/.local"
  cat > "$HOME/.local/env.sh" << 'EOF'
export PATH="$HOME/.local/node/bin:$HOME/.local/go/bin:$HOME/.local/bin:$HOME/.bun/bin:$HOME/.cargo/bin:/usr/local/go/bin:$HOME/go/bin:$PATH"
EOF
  grep -q '\.local/env\.sh' "$HOME/.bashrc" 2>/dev/null || echo '[ -f "$HOME/.local/env.sh" ] && . "$HOME/.local/env.sh"' >> "$HOME/.bashrc"
}

pip_install_pkgs() {
  if [[ -n "${VIRTUAL_ENV:-}" ]]; then
    pip3 install --quiet "$@" >/dev/null 2>&1
  else
    pip3 install --user --quiet "$@" >/dev/null 2>&1 \
      || pip3 install --user --break-system-packages --quiet "$@" >/dev/null 2>&1
  fi
}

ensure_userspace_node() {
  local req="$1"
  if node_meets_req "$req"; then
    return 0
  fi
  local target_major
  target_major="$(echo "$req" | sed -E 's/^v?([0-9]+).*/\1/')"
  local arch node_arch
  arch="$(uname -m)"
  case "$arch" in
    x86_64) node_arch="linux-x64" ;;
    aarch64|arm64) node_arch="linux-arm64" ;;
    *)
      DEGRADED_TOOLS+=("node-${target_major}-unsupported-arch")
      return 0
      ;;
  esac
  local ver=""
  case "$target_major" in
    20) ver="v20.19.0" ;;
    22) ver="v22.14.0" ;;
    *)
      DEGRADED_TOOLS+=("node-${target_major}-unsupported-major")
      return 0
      ;;
  esac
  local filename="node-${ver}-${node_arch}.tar.xz"
  local url="https://nodejs.org/dist/${ver}/${filename}"
  local shasums_url="https://nodejs.org/dist/${ver}/SHASUMS256.txt"
  local tmp_tar="${TMP_BASE}/${filename}"
  local tmp_sha="${TMP_BASE}/node-${ver}-SHASUMS256.txt"
  echo "INFO: installing user-space Node ${ver} (${node_arch}) into $HOME/.local/node ..." >&2
  if curl -fsSL --connect-timeout 10 --max-time 60 -A "$UA" "$url" -o "$tmp_tar" \
     && curl -fsSL --connect-timeout 10 --max-time 30 -A "$UA" "$shasums_url" -o "$tmp_sha"; then
    local expected_sha actual_sha
    expected_sha="$(awk -v f="$filename" '$2 == f {print $1}' "$tmp_sha")"
    actual_sha="$(sha256sum "$tmp_tar" | awk '{print $1}')"
    if [[ -n "$expected_sha" && "$expected_sha" == "$actual_sha" ]]; then
      rm -rf "$HOME/.local/node"
      mkdir -p "$HOME/.local/node"
      tar -xJf "$tmp_tar" -C "$HOME/.local/node" --strip-components=1
      rm -f "$tmp_tar" "$tmp_sha"
      export PATH="$HOME/.local/node/bin:$PATH"
      write_local_env
      if ! node_meets_req "$req"; then
        DEGRADED_TOOLS+=("node-${req}-unsatisfied")
      fi
    else
      echo "ERROR: SHA-256 mismatch for ${filename}" >&2
      rm -f "$tmp_tar" "$tmp_sha"
      DEGRADED_TOOLS+=("node-${target_major}-checksum")
    fi
  else
    rm -f "$tmp_tar" "$tmp_sha"
    DEGRADED_TOOLS+=("node-${target_major}")
  fi
}

ensure_userspace_go() {
  if command -v go >/dev/null 2>&1; then
    return 0
  fi
  local arch go_arch
  arch="$(uname -m)"
  case "$arch" in
    x86_64) go_arch="linux-amd64" ;;
    aarch64|arm64) go_arch="linux-arm64" ;;
    *)
      DEGRADED_TOOLS+=("go-unsupported-arch")
      return 0
      ;;
  esac
  local ver="1.22.12"
  local url="https://go.dev/dl/go${ver}.${go_arch}.tar.gz"
  local tmp_tar="${TMP_BASE}/go${ver}.${go_arch}.tar.gz"
  echo "INFO: installing user-space Go ${ver} (${go_arch}) into $HOME/.local/go ..." >&2
  if curl -fsSL --connect-timeout 10 --max-time 60 -A "$UA" "$url" -o "$tmp_tar"; then
    rm -rf "$HOME/.local/go"
    mkdir -p "$HOME/.local"
    tar -xzf "$tmp_tar" -C "$HOME/.local"
    rm -f "$tmp_tar"
    export PATH="$HOME/.local/go/bin:$PATH"
    write_local_env
  else
    rm -f "$tmp_tar"
    DEGRADED_TOOLS+=("go")
  fi
}

if [[ "$ENSURE_TOOLS" -eq 1 ]]; then
  mkdir -p "$HOME/.local/bin"
  write_local_env
  if [[ -n "$NODE_REQ" ]] && [[ "$PROFILE" == "ts-node" || "$PROFILE" == "fullstack-api" || "$PROFILE" == "monorepo-ts" || "$PROFILE" == "web-ui" || "$PROFILE" == "generic" ]]; then
    ensure_userspace_node "$NODE_REQ"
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
      if ! pip_install_pkgs "${MISSING_PY_TOOLS[@]}"; then
        DEGRADED_TOOLS+=("python-tools")
      fi
    fi
  fi
  if [[ "$PROFILE" == "web-ui" || "$PROFILE" == "fullstack-api" ]]; then
    MISSING_VIS_PY=()
    for pair in "PIL:pillow" "numpy:numpy" "websockets:websockets" "requests:requests"; do
      mod="${pair%%:*}"
      pkg="${pair##*:}"
      if ! python3 -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('${mod}') else 1)" 2>/dev/null; then
        MISSING_VIS_PY+=("$pkg")
      fi
    done
    if [[ ${#MISSING_VIS_PY[@]} -gt 0 ]]; then
      if ! pip_install_pkgs "${MISSING_VIS_PY[@]}"; then
        DEGRADED_TOOLS+=("python-visual")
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
  if [[ -n "$NODE_REQ" ]] && ! node_meets_req "$NODE_REQ"; then
    DEGRADED_TOOLS+=("node-${NODE_REQ}")
  fi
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
PY_VISUAL_OK="$(python3 - << 'EOF'
import importlib.util
mods = ("PIL", "numpy", "websockets", "requests")
print("ok" if all(importlib.util.find_spec(m) is not None for m in mods) else "partial")
EOF
)"
if [[ -n "$CHROMIUM_BIN" ]]; then
  if [[ "$PY_VISUAL_OK" == "ok" ]]; then
    VISUAL_STATUS="chromium/cdp"
  else
    VISUAL_STATUS="chromium-only"
  fi
fi

if [[ "$PROFILE" == "web-ui" || "$PROFILE" == "fullstack-api" ]]; then
  [[ -n "$CHROMIUM_BIN" ]] || DEGRADED_TOOLS+=("chromium")
  [[ "$PY_VISUAL_OK" == "ok" ]] || DEGRADED_TOOLS+=("python-visual")
fi

BASELINE="SKIPPED"
if [[ -n "$REPO_DIR" && -n "$INSTALL_CMD" ]]; then
  (cd "$REPO_DIR" && bash -c "$INSTALL_CMD")
fi

if [[ -n "$REPO_DIR" && -n "$CHECK_CMD" ]]; then
  if (cd "$REPO_DIR" && bash -c "$CHECK_CMD"); then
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
  "schemaVersion": 7,
  "repo": "$REPO_NAME",
  "branch": "$BRANCH",
  "profile": "$PROFILE",
  "pkgManager": "$PKG_MANAGER",
  "nodeRequired": "$NODE_REQ",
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
echo "[Sandbox Ready v7.0] repo=$REPO_NAME | branch=$BRANCH | profile=$PROFILE | runtime=node $NODE_VER / py $PY_VER / go $GO_VER | visual=$VISUAL_STATUS | degraded=${#DEGRADED_TOOLS[@]} | baseline=$BASELINE"

if [[ "$STRICT_TOOLS" -eq 1 && ${#DEGRADED_TOOLS[@]} -gt 0 ]]; then
  echo "ERROR: --strict-tools enabled and degradedTools is non-empty: $DEGRADED_JSON" >&2
  exit 1
fi

if [[ "$BASELINE" == "FAIL" ]]; then
  exit 1
fi
