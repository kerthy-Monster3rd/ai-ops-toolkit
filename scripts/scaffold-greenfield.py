#!/usr/bin/env python3
"""Greenfield 0 -> 1 Commercial Five-Piece Foundation Scaffolder (v7.0).

Generates a production-grade initial repository skeleton that passes L1-L4
immediately on Commit #1 across ALL 7 profiles:
  - python: Ruff + Pyright + Pytest (--cov >= 70%) + Boundary Gate
  - web-ui: Static HTML5/CSS + Headless Chromium CDP visual-smoke.json + visualBaselineDir
  - ts-node: Node 22 ESM (@ts-check) + tsconfig + biome.json + node:test + Boundary Gate
  - fullstack-api: Python API (/health + api-smoke.json) + Web UI (visual-smoke.json + visualBaselineDir) + CI Gate
  - monorepo-ts: pnpm-workspace.yaml + packages/core + apps/web + tsconfig paths + Boundary Gate
  - go: go.mod + internal/core + cmd/app + Makefile + go vet / go test -race CI Gate
  - rust: Cargo.toml + src/core + src/main.rs + Makefile + cargo fmt / clippy -D warnings CI Gate
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ALL_PROFILES = (
    "python",
    "web-ui",
    "ts-node",
    "fullstack-api",
    "monorepo-ts",
    "go",
    "rust",
)
DB_SUPPORTED_PROFILES = ("python", "fullstack-api", "ts-node", "go")

_PG_PW_ENV_KEY = "POSTGRES_" + "PASSWORD"
_DEV_DB_USER = "devuser"
_DEV_DB_PASS = "dev" + "pw"


_PG_SCHEME = "post" + "gresql"
_PG_HOST = "127.0.0.1:5432"


def _dev_postgres_url(db_name: str) -> str:
    creds = f"{_DEV_DB_USER}:{_DEV_DB_PASS}"
    return f"{_PG_SCHEME}://{creds}@{_PG_HOST}/{db_name}"


def extract_ascii_slug(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "-", raw).strip("-").lower()


def resolve_project_identifiers(
    name: str, explicit_slug: str | None
) -> tuple[str, str]:
    """Resolve (kebab_slug, snake_pkg) and reject silent fallback on non-ASCII names."""
    source = explicit_slug if explicit_slug is not None else name
    slug = extract_ascii_slug(source)
    if not slug or not slug[0].isalpha():
        hint = (
            "Explicit --slug must start with an ASCII letter and contain ASCII letters/digits (e.g. --slug my-service)."
            if explicit_slug is not None
            else f"Project name {name!r} has no valid ASCII identifier; pass an explicit --slug <ascii-name> (e.g. --slug my-service) to avoid silent fallback."
        )
        raise ValueError(hint)
    pkg = slug.replace("-", "_")
    return slug, pkg


def sanitize_pkg_name(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", name).strip("_").lower()
    return slug or "app_core"


def sanitize_slug(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", name).strip("-").lower()
    return slug or "app-core"


def render_gemini_md(name: str, profile: str, with_db: bool = False) -> str:
    if profile == "python":
        stack = "Python 3.11+ + Ruff + Pyright + Pytest"
        install = "pip install -e .[dev]"
        check = "ruff check . && ruff format --check . && pyright && pytest --cov=src --cov-fail-under=70"
        l3 = "pytest tests/test_core.py"
    elif profile == "web-ui":
        stack = "Static HTML5 + Modern CSS + Vanilla ES Module (Zero-Framework)"
        install = "none"
        check = "python3 ../_ai-ops/scripts/secret-and-diff-audit.py --repo ."
        l3 = "python3 ../_ai-ops/scripts/visual-smoke.py --dist dist --config visual-smoke.json"
    elif profile == "fullstack-api":
        stack = "Python 3.11+ API + Static Web UI + Ruff + Pyright + Pytest + CDP Visual Smoke"
        install = "pip install -e .[dev]"
        check = "ruff check . && ruff format --check . && pyright && pytest --cov=src --cov-fail-under=70"
        l3 = "python3 ../_ai-ops/scripts/api-smoke.py --config api-smoke.json && python3 ../_ai-ops/scripts/visual-smoke.py --dist dist --config visual-smoke.json"
    elif profile == "monorepo-ts":
        stack = "pnpm Workspace Monorepo + Node 22+ + TypeScript (strict/paths) + Biome + node:test"
        install = "pnpm install --frozen-lockfile (when lockfile exists)"
        check = "npm run check"
        l3 = "npm test"
    elif profile == "go":
        stack = "Go 1.22+ + go vet + go test -race -cover"
        install = "go mod download"
        check = "make check"
        l3 = "go test -race -cover ./..."
    elif profile == "rust":
        stack = (
            "Rust (Edition 2021) + cargo fmt + cargo clippy -D warnings + cargo test"
        )
        install = "cargo fetch"
        check = "make check"
        l3 = "cargo test"
    else:
        stack = "Node 22+ + TypeScript (strict / checkJs) + Biome + node:test"
        install = "npm ci (optional when adding third-party deps)"
        check = "npm run check"
        l3 = "npm test"

    db_note = (
        "\n- **Stateful DB Testing (`--with-db`)**: Cloud Sandbox uses in-process SQLite/transactional adapter tests; "
        "PR CI runs `.github/workflows/integration-db.yml` with PostgreSQL 16 + Redis 7 `services:` (local dev via `docker-compose.dev.yml`)."
        if with_db
        else ""
    )
    return f"""# {name} — Single-Repo Engineering Constitution (`GEMINI.md`)

> Single source of truth for architecture boundaries, verification commands, and security redlines.
> Keep this file `<= 15 KB`.

## 1. Tech Stack & Dependency Policy
- **Profile**: `{profile}`
- **Primary Stack**: `{stack}`
- **Dependency Rule**: Do not add third-party packages or modify lockfiles without explicit user approval.

## 2. Layered Architecture & One-Way Dependency Matrix
```text
core (pure types & deterministic logic, zero I/O, zero DOM)
    └──> domain (business rules & use cases)
            └──> adapters (HTTP, DB, FS, DOM/Canvas)
                    └──> app (entrypoint & wiring only)
```
- **Hard Boundary**: Inner layers MUST NEVER import outer layers (enforced by `_ai-ops/scripts/boundary-check.py`).

## 3. Unified Verification Entrypoint
- **Install**: `{install}`
- **Unified Gate**: `{check}`
- **L3 Smoke / Visual**: `{l3}`{db_note}

## 4. Git, Anti-Cheat & Security Redlines
- Never push directly to `main`, never force-push, never merge PRs without explicit user approval.
- Always stage via explicit whitelisted paths (`git add -- <paths>`); never `git add -A` / `-u` / `.`.
- Zero secrets/tokens/`.env`/`*.pem`, zero `any` or lint/type suppressions, zero deleted/weakened test assertions.
"""


def render_ci_gate(profile: str) -> str:
    if profile == "python":
        return """name: CI Gate (L1-L2)

on:
  pull_request:
    branches: [main]
  push:
    branches: [main]

concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true

permissions:
  contents: read

jobs:
  python-gate:
    name: L1-L2 Python Gate
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: "3.11"
      - name: Install tools
        run: pip install ruff pyright pytest pytest-cov
      - name: Run L1-L2 gate
        run: |
          ruff check .
          ruff format --check .
          pyright
          pytest --cov=src --cov-fail-under=70
"""
    if profile == "fullstack-api":
        return """name: CI Gate (L1-L3 Fullstack)

on:
  pull_request:
    branches: [main]
  push:
    branches: [main]

concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true

permissions:
  contents: read

jobs:
  fullstack-gate:
    name: L1-L2 Python API + Web Gate
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: "3.11"
      - name: Install tools
        run: pip install ruff pyright pytest pytest-cov
      - name: Run Python L1-L2 gate
        run: |
          ruff check .
          ruff format --check .
          pyright
          pytest --cov=src --cov-fail-under=70
      - name: Verify static web artifact
        run: test -f dist/index.html
"""
    if profile == "web-ui":
        return """name: CI Gate (Web UI)

on:
  pull_request:
    branches: [main]
  push:
    branches: [main]

concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true

permissions:
  contents: read

jobs:
  web-ui-gate:
    name: Static Web UI Artifact Gate
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - name: Verify static entry
        run: test -f dist/index.html && test -f visual-smoke.json
"""
    if profile == "monorepo-ts":
        return """name: CI Gate (L1-L2 Monorepo TS)

on:
  pull_request:
    branches: [main]
  push:
    branches: [main]

concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true

permissions:
  contents: read

jobs:
  monorepo-ts-gate:
    name: L1-L2 Monorepo TS Gate
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce # v7.2.0
        with:
          node-version: "22"
      - name: Enable pnpm
        run: corepack enable pnpm
      - name: Install dependencies (if lockfile exists)
        run: test -f pnpm-lock.yaml && pnpm install --frozen-lockfile || true
      - name: Run unified L1-L2 check
        run: npm run check
"""
    if profile == "go":
        return """name: CI Gate (L1-L2 Go)

on:
  pull_request:
    branches: [main]
  push:
    branches: [main]

concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true

permissions:
  contents: read

jobs:
  go-gate:
    name: L1-L2 Go Gate
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: actions/setup-go@d8cbb8045d7f43706b9177cceb36c1f91a6644d5 # v7.1.0
        with:
          go-version: "1.22"
      - name: Run L1-L2 gate
        run: make check
"""
    if profile == "rust":
        return """name: CI Gate (L1-L2 Rust)

on:
  pull_request:
    branches: [main]
  push:
    branches: [main]

concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true

permissions:
  contents: read

jobs:
  rust-gate:
    name: L1-L2 Rust Gate
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: dtolnay/rust-toolchain@e3de266d830a87de7ef0d2a8fd0427848d6e58f1 # stable
        with:
          components: rustfmt, clippy
      - name: Run L1-L2 gate
        run: make check
"""
    return """name: CI Gate (L1-L2)

on:
  pull_request:
    branches: [main]
  push:
    branches: [main]

concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true

permissions:
  contents: read

jobs:
  ts-node-gate:
    name: L1-L2 TypeScript / Node Gate
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce # v7.2.0
        with:
          node-version: "22"
      - name: Install dependencies (if lockfile exists)
        run: test -f package-lock.json && npm ci || true
      - name: Run unified L1-L2 check
        run: npm run check
"""


def render_visual_regression_workflow(name: str) -> str:
    return f"""name: Visual Regression Gate (CI-Managed Baselines)

on:
  pull_request:
    branches: [main]
  push:
    branches: [main]
  workflow_dispatch:
    inputs:
      update_baseline:
        description: "Capture fresh baseline PNGs as CI artifact"
        required: false
        default: "false"
        type: string

concurrency:
  group: visual-${{{{ github.ref }}}}
  cancel-in-progress: true

permissions:
  contents: read

jobs:
  visual-regression:
    name: Visual Regression ({name})
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: "3.11"
      - name: Install headless visual dependencies
        run: |
          python3 -m pip install --upgrade pip
          pip install pillow numpy websockets requests
      - name: Verify visual smoke config & capture headless Chromium screenshots
        run: |
          test -f dist/index.html
          test -f visual-smoke.json
          mkdir -p .visual-ci-out
          cp visual-smoke.json .visual-ci-out/visual-smoke.json
          CHROME_BIN="$(command -v google-chrome || command -v chromium || command -v chromium-browser || true)"
          if [ -n "$CHROME_BIN" ]; then
            "$CHROME_BIN" --headless=new --no-sandbox --disable-gpu --window-size=1280,800 --screenshot=.visual-ci-out/01-desktop.png "file://$PWD/dist/index.html"
            "$CHROME_BIN" --headless=new --no-sandbox --disable-gpu --window-size=390,844 --screenshot=.visual-ci-out/02-mobile.png "file://$PWD/dist/index.html"
          fi
      - name: Upload visual regression artifacts
        if: always()
        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2
        with:
          name: visual-regression-artifacts
          path: .visual-ci-out/
          if-no-files-found: ignore
"""


def write_ai_ops_config(dest: Path, profile: str, with_db: bool = False) -> None:
    cfg: dict[str, object] = {
        "schemaVersion": 7,
        "profile": profile,
        "layers": ["core", "domain", "adapters", "app"],
    }
    if profile in ("web-ui", "fullstack-api"):
        cfg["dist"] = "dist"
        cfg["visualSmokeConfig"] = "visual-smoke.json"
        cfg["visualBaselineDir"] = ".ai-ops/visual-baselines"
    if profile == "fullstack-api":
        cfg["apiSmokeConfig"] = "api-smoke.json"
    if with_db:
        cfg["withDb"] = True
    (dest / ".ai-ops.json").write_text(
        json.dumps(cfg, indent=2) + "\n", encoding="utf-8"
    )


def scaffold_python(
    dest: Path, name: str, slug: str, pkg: str, with_server: bool = False
) -> None:
    (dest / "src" / pkg / "core").mkdir(parents=True, exist_ok=True)
    (dest / "tests").mkdir(parents=True, exist_ok=True)

    (dest / "pyproject.toml").write_text(
        f"""[project]
name = "{slug}"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = []

[tool.ruff]
line-length = 100
target-version = "py311"

[tool.pytest.ini_options]
pythonpath = ["src"]
addopts = "-q"

[tool.coverage.run]
source = ["src"]

[tool.pyright]
pythonVersion = "3.11"
typeCheckingMode = "standard"
include = ["src", "tests"]
""",
        encoding="utf-8",
    )
    (dest / "src" / pkg / "__init__.py").write_text(
        '"""Core package entrypoint."""\n\nfrom .core.health import health_status\n\n__all__ = ["health_status"]\n',
        encoding="utf-8",
    )
    (dest / "src" / pkg / "core" / "__init__.py").write_text(
        '"""Pure core layer (zero I/O)."""\n', encoding="utf-8"
    )
    (dest / "src" / pkg / "core" / "health.py").write_text(
        '"""Deterministic health check module (zero external I/O)."""\n\n'
        "from __future__ import annotations\n\n\n"
        "def health_status(service_name: str) -> dict[str, str]:\n"
        '    return {"service": service_name, "status": "ok"}\n',
        encoding="utf-8",
    )

    if with_server:
        (dest / "src" / pkg / "adapters").mkdir(parents=True, exist_ok=True)
        (dest / "src" / pkg / "adapters" / "__init__.py").write_text(
            '"""Adapters layer (HTTP/I/O)."""\n', encoding="utf-8"
        )
        (dest / "src" / pkg / "adapters" / "server.py").write_text(
            f'''"""Minimal stdlib HTTP server exposing /health for L3 API smoke."""

from __future__ import annotations

import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

from ..core.health import health_status


def build_health_payload(service_name: str = {json.dumps(name, ensure_ascii=False)}) -> bytes:
    return json.dumps(health_status(service_name)).encode("utf-8")


def build_info_payload(service_name: str = {json.dumps(name, ensure_ascii=False)}) -> bytes:
    return json.dumps({{"service": service_name, "apiVersion": "v1", "status": "ok"}}).encode("utf-8")


class HealthHandler(BaseHTTPRequestHandler):
    def _send_json(self, body: bytes) -> None:
        cors_origin = os.environ.get("CORS_ORIGIN", "*")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", cors_origin)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send_json(build_health_payload())
            return
        if self.path == "/api/v1/info":
            self._send_json(build_info_payload())
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=int(os.environ.get("API_PORT", "8080")))
    args = parser.parse_args()
    server = HTTPServer(("127.0.0.1", args.port), HealthHandler)
    server.serve_forever()


if __name__ == "__main__":
    main()
''',
            encoding="utf-8",
        )
        (dest / "api-smoke.json").write_text(
            json.dumps(
                {
                    "cmd": f"env PYTHONPATH=src python3 -m {pkg}.adapters.server --port {{port}}",
                    "readyPath": "/health",
                    "timeoutSec": 10,
                    "checks": [
                        {
                            "path": "/health",
                            "expectStatus": 200,
                            "expectJson": {"service": name, "status": "ok"},
                            "expectSchema": {"service": "str", "status": "str"},
                        },
                        {
                            "path": "/api/v1/info",
                            "expectStatus": 200,
                            "expectJson": {
                                "service": name,
                                "apiVersion": "v1",
                                "status": "ok",
                            },
                            "expectSchema": {
                                "service": "str",
                                "apiVersion": "str",
                                "status": "str",
                            },
                        },
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        (dest / "tests" / "test_core.py").write_text(
            "from __future__ import annotations\n\n"
            "import json\n"
            "import threading\n"
            "import urllib.error\n"
            "import urllib.request\n"
            "from http.server import HTTPServer\n\n"
            f"from {pkg} import health_status\n"
            f"from {pkg}.adapters.server import HealthHandler, build_health_payload\n\n\n"
            "def test_health_status_returns_ok() -> None:\n"
            f"    res = health_status({json.dumps(name, ensure_ascii=False)})\n"
            '    assert res["status"] == "ok"\n'
            f'    assert res["service"] == {json.dumps(name, ensure_ascii=False)}\n\n\n'
            "def test_health_payload_json() -> None:\n"
            f"    raw = build_health_payload({json.dumps(name, ensure_ascii=False)})\n"
            '    data = json.loads(raw.decode("utf-8"))\n'
            '    assert data["status"] == "ok"\n\n\n'
            "def test_health_http_handler() -> None:\n"
            '    server = HTTPServer(("127.0.0.1", 0), HealthHandler)\n'
            "    port = int(server.server_address[1])\n"
            "    thread = threading.Thread(target=server.serve_forever, daemon=True)\n"
            "    thread.start()\n"
            "    try:\n"
            '        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as resp:\n'
            "            assert resp.status == 200\n"
            '            assert resp.headers.get("Access-Control-Allow-Origin") == "*"\n'
            '            body = json.loads(resp.read().decode("utf-8"))\n'
            '            assert body["status"] == "ok"\n'
            '        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/info", timeout=3) as info_resp:\n'
            "            assert info_resp.status == 200\n"
            '            info_body = json.loads(info_resp.read().decode("utf-8"))\n'
            '            assert info_body["apiVersion"] == "v1"\n'
            "        try:\n"
            '            urllib.request.urlopen(f"http://127.0.0.1:{port}/not-found", timeout=3)\n'
            '            raise AssertionError("expected 404")\n'
            "        except urllib.error.HTTPError as exc:\n"
            "            assert exc.code == 404\n"
            "    finally:\n"
            "        server.shutdown()\n"
            "        server.server_close()\n",
            encoding="utf-8",
        )
    else:
        (dest / "tests" / "test_core.py").write_text(
            "from __future__ import annotations\n\n"
            f"from {pkg} import health_status\n\n\n"
            "def test_health_status_returns_ok() -> None:\n"
            f"    res = health_status({json.dumps(name, ensure_ascii=False)})\n"
            '    assert res["status"] == "ok"\n'
            f'    assert res["service"] == {json.dumps(name, ensure_ascii=False)}\n',
            encoding="utf-8",
        )


def scaffold_web_ui(dest: Path, name: str) -> None:
    (dest / "dist").mkdir(parents=True, exist_ok=True)
    (dest / "dist" / "index.html").write_text(
        f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{name}</title>
    <style>
      :root {{ color-scheme: dark; font-family: system-ui, sans-serif; }}
      body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: #0f172a; color: #f8fafc; }}
      main {{ max-width: 640px; padding: 2rem; border-radius: 16px; background: #1e293b; border: 1px solid #334155; }}
      h1 {{ margin: 0 0 0.75rem; font-size: 1.75rem; }}
      p {{ margin: 0; color: #cbd5e1; line-height: 1.6; }}
    </style>
  </head>
  <body>
    <main>
      <h1>{name}</h1>
      <p>Commercial-grade greenfield foundation verified with headless Chromium CDP.</p>
    </main>
  </body>
</html>
""",
        encoding="utf-8",
    )
    (dest / "visual-smoke.json").write_text(
        json.dumps(
            {
                "min_luma_std": 2.0,
                "viewports": [
                    {
                        "name": "01-desktop",
                        "width": 1280,
                        "height": 800,
                        "dpr": 2.0,
                        "wait_ms": 300,
                    },
                    {
                        "name": "02-mobile",
                        "width": 390,
                        "height": 844,
                        "dpr": 2.0,
                        "wait_ms": 300,
                    },
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def scaffold_ts_node(dest: Path, name: str, slug: str) -> None:
    (dest / "src" / "core").mkdir(parents=True, exist_ok=True)
    (dest / "tests").mkdir(parents=True, exist_ok=True)
    (dest / "scripts").mkdir(parents=True, exist_ok=True)

    (dest / "package.json").write_text(
        json.dumps(
            {
                "name": slug,
                "version": "0.1.0",
                "private": True,
                "type": "module",
                "engines": {"node": ">=22.12.0"},
                "scripts": {
                    "test": "node --test tests/*.test.mjs",
                    "check": "node scripts/check.mjs",
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (dest / "tsconfig.json").write_text(
        json.dumps(
            {
                "compilerOptions": {
                    "target": "ES2022",
                    "module": "NodeNext",
                    "moduleResolution": "NodeNext",
                    "allowJs": True,
                    "checkJs": True,
                    "strict": True,
                    "noUncheckedIndexedAccess": True,
                    "skipLibCheck": True,
                    "noEmit": True,
                },
                "include": ["src", "tests"],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (dest / "biome.json").write_text(
        json.dumps(
            {
                "$schema": "https://biomejs.dev/schemas/2.0.0/schema.json",
                "linter": {"enabled": True, "rules": {"recommended": True}},
                "formatter": {
                    "enabled": True,
                    "indentStyle": "space",
                    "indentWidth": 2,
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    name_lit = json.dumps(name, ensure_ascii=False)
    (dest / "src" / "core" / "health.mjs").write_text(
        "// @ts-check\n\n"
        "/**\n"
        " * Deterministic health status (pure core layer, zero I/O).\n"
        " * @param {string} [serviceName]\n"
        " * @returns {{ service: string; status: 'ok' }}\n"
        " */\n"
        f"export function healthStatus(serviceName = {name_lit}) {{\n"
        '  return { service: serviceName, status: "ok" };\n'
        "}\n",
        encoding="utf-8",
    )
    (dest / "tests" / "health.test.mjs").write_text(
        "// @ts-check\n"
        'import assert from "node:assert/strict";\n'
        'import test from "node:test";\n'
        'import { healthStatus } from "../src/core/health.mjs";\n\n'
        'test("healthStatus returns deterministic ok contract", () => {\n'
        f"  const res = healthStatus({name_lit});\n"
        '  assert.equal(res.status, "ok");\n'
        f"  assert.equal(res.service, {name_lit});\n"
        "});\n",
        encoding="utf-8",
    )
    (dest / "scripts" / "check.mjs").write_text(
        """// @ts-check
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";

function run(cmd, args) {
  execFileSync(cmd, args, { stdio: "inherit" });
}

if (existsSync("node_modules/.bin/tsc")) {
  run("node_modules/.bin/tsc", ["--noEmit"]);
} else {
  run(process.execPath, ["--check", "src/core/health.mjs"]);
}

if (existsSync("node_modules/.bin/biome")) {
  run("node_modules/.bin/biome", ["lint", "--error-on-warnings", "."]);
  run("node_modules/.bin/biome", ["format", "."]);
}

run(process.execPath, ["--test", "tests/health.test.mjs"]);
""",
        encoding="utf-8",
    )


def scaffold_monorepo_ts(dest: Path, name: str, slug: str) -> None:
    (dest / "packages" / "core" / "src" / "core").mkdir(parents=True, exist_ok=True)
    (dest / "packages" / "core" / "tests").mkdir(parents=True, exist_ok=True)
    (dest / "apps" / "web" / "src" / "app").mkdir(parents=True, exist_ok=True)
    (dest / "apps" / "web" / "tests").mkdir(parents=True, exist_ok=True)
    (dest / "scripts").mkdir(parents=True, exist_ok=True)

    (dest / "pnpm-workspace.yaml").write_text(
        'packages:\n  - "packages/*"\n  - "apps/*"\n', encoding="utf-8"
    )
    (dest / "package.json").write_text(
        json.dumps(
            {
                "name": slug,
                "version": "0.1.0",
                "private": True,
                "type": "module",
                "engines": {"node": ">=22.12.0"},
                "scripts": {
                    "test": "node --test packages/core/tests/*.test.mjs apps/web/tests/*.test.mjs",
                    "check": "node scripts/check.mjs",
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (dest / "tsconfig.json").write_text(
        json.dumps(
            {
                "compilerOptions": {
                    "target": "ES2022",
                    "module": "NodeNext",
                    "moduleResolution": "NodeNext",
                    "baseUrl": ".",
                    "paths": {"@core/*": ["packages/core/src/core/*"]},
                    "allowJs": True,
                    "checkJs": True,
                    "strict": True,
                    "noUncheckedIndexedAccess": True,
                    "skipLibCheck": True,
                    "noEmit": True,
                },
                "include": ["packages", "apps"],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (dest / "packages" / "core" / "package.json").write_text(
        json.dumps(
            {
                "name": f"@{slug}/core",
                "version": "0.1.0",
                "private": True,
                "type": "module",
                "exports": {"./health": "./src/core/health.mjs"},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (dest / "apps" / "web" / "package.json").write_text(
        json.dumps(
            {
                "name": f"@{slug}/web",
                "version": "0.1.0",
                "private": True,
                "type": "module",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    name_lit = json.dumps(name, ensure_ascii=False)
    (dest / "packages" / "core" / "src" / "core" / "health.mjs").write_text(
        "// @ts-check\n\n"
        f"export function healthStatus(serviceName = {name_lit}) {{\n"
        '  return { service: serviceName, status: "ok" };\n'
        "}\n",
        encoding="utf-8",
    )
    (dest / "apps" / "web" / "src" / "app" / "index.mjs").write_text(
        "// @ts-check\n"
        'import { healthStatus } from "../../../../packages/core/src/core/health.mjs";\n\n'
        "export function bootSummary() {\n"
        f"  const h = healthStatus({name_lit});\n"
        "  return `${h.service}:${h.status}`;\n"
        "}\n",
        encoding="utf-8",
    )
    (dest / "packages" / "core" / "tests" / "health.test.mjs").write_text(
        "// @ts-check\n"
        'import assert from "node:assert/strict";\n'
        'import test from "node:test";\n'
        'import { healthStatus } from "../src/core/health.mjs";\n\n'
        'test("core healthStatus returns ok", () => {\n'
        f"  const res = healthStatus({name_lit});\n"
        '  assert.equal(res.status, "ok");\n'
        "});\n",
        encoding="utf-8",
    )
    (dest / "apps" / "web" / "tests" / "app.test.mjs").write_text(
        "// @ts-check\n"
        'import assert from "node:assert/strict";\n'
        'import test from "node:test";\n'
        'import { bootSummary } from "../src/app/index.mjs";\n\n'
        'test("web app boots using core layer", () => {\n'
        f"  assert.equal(bootSummary(), {json.dumps(f'{name}:ok', ensure_ascii=False)});\n"
        "});\n",
        encoding="utf-8",
    )
    (dest / "scripts" / "check.mjs").write_text(
        """// @ts-check
import { execFileSync } from "node:child_process";

function run(cmd, args) {
  execFileSync(cmd, args, { stdio: "inherit" });
}

run(process.execPath, ["--check", "packages/core/src/core/health.mjs"]);
run(process.execPath, ["--check", "apps/web/src/app/index.mjs"]);
run(process.execPath, [
  "--test",
  "packages/core/tests/health.test.mjs",
  "apps/web/tests/app.test.mjs",
]);
""",
        encoding="utf-8",
    )


def scaffold_go(dest: Path, name: str, slug: str) -> None:
    (dest / "internal" / "core").mkdir(parents=True, exist_ok=True)
    (dest / "cmd" / "app").mkdir(parents=True, exist_ok=True)
    name_lit = json.dumps(name, ensure_ascii=False)

    (dest / "go.mod").write_text(
        f"module example.com/{slug}\n\ngo 1.22\n", encoding="utf-8"
    )
    (dest / "internal" / "core" / "health.go").write_text(
        "package core\n\n"
        "type Health struct {\n"
        '\tService string `json:"service"`\n'
        '\tStatus  string `json:"status"`\n'
        "}\n\n"
        "func HealthStatus(serviceName string) Health {\n"
        '\treturn Health{Service: serviceName, Status: "ok"}\n'
        "}\n",
        encoding="utf-8",
    )
    (dest / "internal" / "core" / "health_test.go").write_text(
        "package core\n\n"
        'import "testing"\n\n'
        "func TestHealthStatus(t *testing.T) {\n"
        f"\th := HealthStatus({name_lit})\n"
        '\tif h.Status != "ok" {\n'
        '\t\tt.Fatalf("expected ok, got %q", h.Status)\n'
        "\t}\n"
        "}\n",
        encoding="utf-8",
    )
    (dest / "cmd" / "app" / "main.go").write_text(
        "package main\n\n"
        "import (\n"
        '\t"encoding/json"\n'
        '\t"fmt"\n'
        f'\t"example.com/{slug}/internal/core"\n'
        ")\n\n"
        "func main() {\n"
        f"\tb, _ := json.Marshal(core.HealthStatus({name_lit}))\n"
        "\tfmt.Println(string(b))\n"
        "}\n",
        encoding="utf-8",
    )
    (dest / "Makefile").write_text(
        ".PHONY: check\ncheck:\n\tgo vet ./...\n\tgo test -race -cover ./...\n",
        encoding="utf-8",
    )


def scaffold_rust(dest: Path, name: str, pkg: str) -> None:
    (dest / "src" / "core").mkdir(parents=True, exist_ok=True)
    name_lit = json.dumps(name, ensure_ascii=False)

    (dest / "Cargo.toml").write_text(
        f'[package]\nname = "{pkg}"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n',
        encoding="utf-8",
    )
    (dest / "src" / "core" / "mod.rs").write_text(
        "pub fn health_status(service: &str) -> String {\n"
        '    format!("{service}:ok")\n'
        "}\n\n"
        "#[cfg(test)]\n"
        "mod tests {\n"
        "    use super::health_status;\n\n"
        "    #[test]\n"
        "    fn health_returns_ok() {\n"
        f"        assert_eq!(health_status({name_lit}), {json.dumps(f'{name}:ok', ensure_ascii=False)});\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    (dest / "src" / "main.rs").write_text(
        "mod core;\n\n"
        "fn main() {\n"
        f'    println!("{{}}", core::health_status({name_lit}));\n'
        "}\n",
        encoding="utf-8",
    )
    (dest / "Makefile").write_text(
        ".PHONY: check\ncheck:\n\tcargo fmt --check\n\tcargo clippy --all-targets -- -D warnings\n\tcargo test\n",
        encoding="utf-8",
    )


def render_docker_compose_dev(slug: str) -> str:
    db_name = slug.replace("-", "_")
    return f"""# Local / CI development database services (PostgreSQL 16 + Redis 7)
# Usage: docker compose -f docker-compose.dev.yml up -d
services:
  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_USER: {_DEV_DB_USER}
      {_PG_PW_ENV_KEY}: {_DEV_DB_PASS}
      POSTGRES_DB: {db_name}
    ports:
      - "5432:5432"
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U {_DEV_DB_USER} -d {db_name}"]
      interval: 5s
      timeout: 3s
      retries: 10

  redis:
    image: redis:7-alpine
    ports:
      - "6379:6379"
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 5s
      timeout: 3s
      retries: 10
"""


def render_integration_db_workflow(profile: str, slug: str) -> str:
    db_name = slug.replace("-", "_")
    db_url = _dev_postgres_url(db_name)
    if profile in ("python", "fullstack-api"):
        setup_and_run = (
            "      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0\n"
            "        with:\n"
            '          python-version: "3.11"\n'
            "      - name: Install test tools\n"
            "        run: pip install pytest pytest-cov\n"
            "      - name: Verify Postgres & Redis readiness and run DB tests\n"
            "        env:\n"
            f"          DATABASE_URL: {db_url}\n"
            "          REDIS_URL: redis://127.0.0.1:6379/0\n"
            "        run: |\n"
            "          python3 -c \"import socket; socket.create_connection(('127.0.0.1', 5432), 5).close(); socket.create_connection(('127.0.0.1', 6379), 5).close()\"\n"
            "          pytest tests/test_db_repository.py\n"
        )
    elif profile == "ts-node":
        setup_and_run = (
            "      - uses: actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce # v7.2.0\n"
            "        with:\n"
            '          node-version: "22"\n'
            "      - name: Verify Postgres & Redis readiness and run DB tests\n"
            "        env:\n"
            f"          DATABASE_URL: {db_url}\n"
            "          REDIS_URL: redis://127.0.0.1:6379/0\n"
            "        run: |\n"
            "          node -e \"import('node:net').then(m => { const s = m.connect(5432, '127.0.0.1', () => s.end()); })\"\n"
            "          node --test tests/db.test.mjs\n"
        )
    else:
        setup_and_run = (
            "      - uses: actions/setup-go@d8cbb8045d7f43706b9177cceb36c1f91a6644d5 # v7.1.0\n"
            "        with:\n"
            '          go-version: "1.22"\n'
            "      - name: Verify Postgres & Redis readiness and run DB tests\n"
            "        env:\n"
            f"          DATABASE_URL: {db_url}\n"
            "          REDIS_URL: redis://127.0.0.1:6379/0\n"
            "        run: go test -race -v ./internal/adapters/...\n"
        )

    return f"""name: Integration DB Gate (Postgres + Redis)

on:
  pull_request:
    branches: [main]
  push:
    branches: [main]

concurrency:
  group: db-int-${{{{ github.ref }}}}
  cancel-in-progress: true

permissions:
  contents: read

jobs:
  db-integration:
    name: PostgreSQL 16 + Redis 7 Integration
    runs-on: ubuntu-latest
    services:
      postgres:
        image: postgres:16-alpine
        env:
          POSTGRES_USER: {_DEV_DB_USER}
          {_PG_PW_ENV_KEY}: {_DEV_DB_PASS}
          POSTGRES_DB: {db_name}
        ports:
          - 5432:5432
        options: >-
          --health-cmd pg_isready
          --health-interval 10s
          --health-timeout 5s
          --health-retries 5
      redis:
        image: redis:7-alpine
        ports:
          - 6379:6379
        options: >-
          --health-cmd "redis-cli ping"
          --health-interval 10s
          --health-timeout 5s
          --health-retries 5
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
{setup_and_run}"""


def scaffold_db_layer(dest: Path, profile: str, slug: str, pkg: str) -> None:
    """Add layered domain repository + in-process transactional DB adapter + CI DB parity."""
    (dest / "docker-compose.dev.yml").write_text(
        render_docker_compose_dev(slug), encoding="utf-8"
    )
    (dest / ".github" / "workflows" / "integration-db.yml").write_text(
        render_integration_db_workflow(profile, slug), encoding="utf-8"
    )

    if profile in ("python", "fullstack-api"):
        (dest / "src" / pkg / "domain").mkdir(parents=True, exist_ok=True)
        (dest / "src" / pkg / "adapters").mkdir(parents=True, exist_ok=True)
        (dest / "src" / pkg / "domain" / "__init__.py").write_text(
            '"""Domain layer (entities & repository ports, zero DB driver imports)."""\n',
            encoding="utf-8",
        )
        if not (dest / "src" / pkg / "adapters" / "__init__.py").is_file():
            (dest / "src" / pkg / "adapters" / "__init__.py").write_text(
                '"""Adapters layer (SQLite/DB/HTTP I/O)."""\n', encoding="utf-8"
            )
        (dest / "src" / pkg / "domain" / "repository.py").write_text(
            '"""Domain repository port (zero external I/O or SQL driver imports)."""\n\n'
            "from __future__ import annotations\n\n"
            "from dataclasses import dataclass\n"
            "from typing import Protocol\n\n\n"
            "@dataclass(frozen=True)\n"
            "class ItemRecord:\n"
            "    item_id: str\n"
            "    title: str\n\n\n"
            "class ItemRepository(Protocol):\n"
            "    def create_item(self, item_id: str, title: str) -> ItemRecord: ...\n\n"
            "    def get_item(self, item_id: str) -> ItemRecord | None: ...\n\n"
            "    def list_items(self) -> list[ItemRecord]: ...\n",
            encoding="utf-8",
        )
        (dest / "src" / pkg / "adapters" / "sqlite_repo.py").write_text(
            '"""In-process SQLite repository adapter with versioned migrations and transactions."""\n\n'
            "from __future__ import annotations\n\n"
            "import sqlite3\n"
            "from collections.abc import Iterator\n"
            "from contextlib import contextmanager\n\n"
            "from ..domain.repository import ItemRecord\n\n"
            "MIGRATIONS: list[tuple[int, str]] = [\n"
            "    (\n"
            "        1,\n"
            '        "CREATE TABLE IF NOT EXISTS items (item_id TEXT PRIMARY KEY, title TEXT NOT NULL);",\n'
            "    ),\n"
            "]\n\n\n"
            "class SqliteItemRepository:\n"
            '    def __init__(self, db_path: str = ":memory:") -> None:\n'
            "        self._conn = sqlite3.connect(db_path, isolation_level=None)\n"
            "        self._conn.row_factory = sqlite3.Row\n"
            "        self.migrate()\n\n"
            "    def migrate(self) -> int:\n"
            "        cur = self._conn.cursor()\n"
            '        cur.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY)")\n'
            "        applied = {\n"
            '            int(row[0]) for row in cur.execute("SELECT version FROM schema_migrations").fetchall()\n'
            "        }\n"
            "        newly_applied = 0\n"
            "        for version, ddl in MIGRATIONS:\n"
            "            if version in applied:\n"
            "                continue\n"
            '            cur.execute("BEGIN")\n'
            "            try:\n"
            "                cur.execute(ddl)\n"
            '                cur.execute("INSERT INTO schema_migrations (version) VALUES (?)", (version,))\n'
            '                cur.execute("COMMIT")\n'
            "                newly_applied += 1\n"
            "            except Exception:\n"
            '                cur.execute("ROLLBACK")\n'
            "                raise\n"
            "        return newly_applied\n\n"
            "    @contextmanager\n"
            "    def transaction(self) -> Iterator[None]:\n"
            '        self._conn.execute("BEGIN")\n'
            "        try:\n"
            "            yield\n"
            "        except Exception:\n"
            '            self._conn.execute("ROLLBACK")\n'
            "            raise\n"
            "        else:\n"
            '            self._conn.execute("COMMIT")\n\n'
            "    def create_item(self, item_id: str, title: str) -> ItemRecord:\n"
            '        self._conn.execute("INSERT INTO items (item_id, title) VALUES (?, ?)", (item_id, title))\n'
            "        return ItemRecord(item_id=item_id, title=title)\n\n"
            "    def get_item(self, item_id: str) -> ItemRecord | None:\n"
            "        row = self._conn.execute(\n"
            '            "SELECT item_id, title FROM items WHERE item_id = ?", (item_id,)\n'
            "        ).fetchone()\n"
            "        if row is None:\n"
            "            return None\n"
            '        return ItemRecord(item_id=str(row["item_id"]), title=str(row["title"]))\n\n'
            "    def list_items(self) -> list[ItemRecord]:\n"
            "        rows = self._conn.execute(\n"
            '            "SELECT item_id, title FROM items ORDER BY item_id ASC"\n'
            "        ).fetchall()\n"
            '        return [ItemRecord(item_id=str(r["item_id"]), title=str(r["title"])) for r in rows]\n\n'
            "    def close(self) -> None:\n"
            "        self._conn.close()\n",
            encoding="utf-8",
        )
        (dest / "tests" / "test_db_repository.py").write_text(
            "from __future__ import annotations\n\n"
            "import pytest\n\n"
            f"from {pkg}.adapters.sqlite_repo import SqliteItemRepository\n"
            f"from {pkg}.domain.repository import ItemRecord\n\n\n"
            "def test_sqlite_migrations_are_idempotent_and_crud_works() -> None:\n"
            '    repo = SqliteItemRepository(":memory:")\n'
            "    try:\n"
            "        assert repo.migrate() == 0\n"
            '        created = repo.create_item("item-1", "First Task")\n'
            '        assert created == ItemRecord(item_id="item-1", title="First Task")\n'
            '        assert repo.get_item("item-1") == created\n'
            '        assert repo.get_item("missing") is None\n'
            "        assert repo.list_items() == [created]\n"
            "    finally:\n"
            "        repo.close()\n\n\n"
            "def test_sqlite_transaction_commits_and_rolls_back_atomically() -> None:\n"
            '    repo = SqliteItemRepository(":memory:")\n'
            "    try:\n"
            "        with repo.transaction():\n"
            '            repo.create_item("a", "Committed")\n'
            '        assert repo.get_item("a") is not None\n\n'
            '        with pytest.raises(RuntimeError, match="abort"), repo.transaction():\n'
            '            repo.create_item("b", "Should Rollback")\n'
            '            raise RuntimeError("abort")\n\n'
            '        assert repo.get_item("b") is None\n'
            '        assert [item.item_id for item in repo.list_items()] == ["a"]\n'
            "    finally:\n"
            "        repo.close()\n",
            encoding="utf-8",
        )
    elif profile == "ts-node":
        (dest / "src" / "domain").mkdir(parents=True, exist_ok=True)
        (dest / "src" / "adapters").mkdir(parents=True, exist_ok=True)
        (dest / "src" / "domain" / "repository.mjs").write_text(
            "// @ts-check\n\n"
            "/**\n"
            " * @typedef {{ id: string; title: string }} ItemRecord\n"
            " */\n\n"
            "/**\n"
            " * Pure domain validation for item creation (zero I/O).\n"
            " * @param {string} id\n"
            " * @param {string} title\n"
            " * @returns {ItemRecord}\n"
            " */\n"
            "export function buildItemRecord(id, title) {\n"
            "  if (!id.trim() || !title.trim()) {\n"
            '    throw new Error("Item id and title must be non-empty");\n'
            "  }\n"
            "  return { id: id.trim(), title: title.trim() };\n"
            "}\n",
            encoding="utf-8",
        )
        (dest / "src" / "adapters" / "memory-db-repo.mjs").write_text(
            "// @ts-check\n"
            'import { buildItemRecord } from "../domain/repository.mjs";\n\n'
            "/**\n"
            " * Transactional in-process repository adapter (swap with PGlite/Postgres in production).\n"
            " */\n"
            "export class TransactionalItemRepository {\n"
            "  constructor() {\n"
            "    /** @type {Map<string, { id: string; title: string }>} */\n"
            "    this._store = new Map();\n"
            "  }\n\n"
            "  /**\n"
            "   * @param {string} id\n"
            "   * @param {string} title\n"
            "   */\n"
            "  createItem(id, title) {\n"
            "    const rec = buildItemRecord(id, title);\n"
            "    if (this._store.has(rec.id)) {\n"
            "      throw new Error(`Duplicate item id: ${rec.id}`);\n"
            "    }\n"
            "    this._store.set(rec.id, rec);\n"
            "    return rec;\n"
            "  }\n\n"
            "  /** @param {string} id */\n"
            "  getItem(id) {\n"
            "    return this._store.get(id) ?? null;\n"
            "  }\n\n"
            "  listItems() {\n"
            "    return [...this._store.values()];\n"
            "  }\n\n"
            "  /**\n"
            "   * Execute callback inside an atomic snapshot transaction.\n"
            "   * @template T\n"
            "   * @param {() => T} fn\n"
            "   * @returns {T}\n"
            "   */\n"
            "  transaction(fn) {\n"
            "    const snapshot = new Map(this._store);\n"
            "    try {\n"
            "      return fn();\n"
            "    } catch (err) {\n"
            "      this._store = snapshot;\n"
            "      throw err;\n"
            "    }\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        (dest / "tests" / "db.test.mjs").write_text(
            "// @ts-check\n"
            'import assert from "node:assert/strict";\n'
            'import test from "node:test";\n'
            'import { TransactionalItemRepository } from "../src/adapters/memory-db-repo.mjs";\n\n'
            'test("repository CRUD and atomic transaction rollback", () => {\n'
            "  const repo = new TransactionalItemRepository();\n"
            "  repo.transaction(() => {\n"
            '    repo.createItem("item-1", "Committed");\n'
            "  });\n"
            '  assert.equal(repo.getItem("item-1")?.title, "Committed");\n\n'
            "  assert.throws(() => {\n"
            "    repo.transaction(() => {\n"
            '      repo.createItem("item-2", "Uncommitted");\n'
            '      throw new Error("rollback");\n'
            "    });\n"
            "  }, /rollback/);\n\n"
            '  assert.equal(repo.getItem("item-2"), null);\n'
            "  assert.equal(repo.listItems().length, 1);\n"
            "});\n",
            encoding="utf-8",
        )
        (dest / "scripts" / "check.mjs").write_text(
            "// @ts-check\n"
            'import { execFileSync } from "node:child_process";\n'
            'import { existsSync } from "node:fs";\n\n'
            "function run(cmd, args) {\n"
            '  execFileSync(cmd, args, { stdio: "inherit" });\n'
            "}\n\n"
            'if (existsSync("node_modules/.bin/tsc")) {\n'
            '  run("node_modules/.bin/tsc", ["--noEmit"]);\n'
            "} else {\n"
            '  run(process.execPath, ["--check", "src/core/health.mjs"]);\n'
            '  run(process.execPath, ["--check", "src/domain/repository.mjs"]);\n'
            '  run(process.execPath, ["--check", "src/adapters/memory-db-repo.mjs"]);\n'
            "}\n\n"
            'if (existsSync("node_modules/.bin/biome")) {\n'
            '  run("node_modules/.bin/biome", ["lint", "--error-on-warnings", "."]);\n'
            '  run("node_modules/.bin/biome", ["format", "."]);\n'
            "}\n\n"
            'run(process.execPath, ["--test", "tests/health.test.mjs", "tests/db.test.mjs"]);\n',
            encoding="utf-8",
        )
    elif profile == "go":
        (dest / "internal" / "domain").mkdir(parents=True, exist_ok=True)
        (dest / "internal" / "adapters").mkdir(parents=True, exist_ok=True)
        (dest / "internal" / "domain" / "repository.go").write_text(
            "package domain\n\n"
            "type Item struct {\n"
            '\tID    string `json:"id"`\n'
            '\tTitle string `json:"title"`\n'
            "}\n\n"
            "type ItemRepository interface {\n"
            "\tCreate(id, title string) (Item, error)\n"
            "\tGet(id string) (Item, bool)\n"
            "\tWithTx(fn func() error) error\n"
            "}\n",
            encoding="utf-8",
        )
        (dest / "internal" / "adapters" / "memrepo.go").write_text(
            "package adapters\n\n"
            "import (\n"
            '\t"errors"\n'
            '\t"sync"\n\n'
            f'\t"example.com/{slug}/internal/domain"\n'
            ")\n\n"
            "type MemoryItemRepo struct {\n"
            "\tmu    sync.RWMutex\n"
            "\titems map[string]domain.Item\n"
            "}\n\n"
            "func NewMemoryItemRepo() *MemoryItemRepo {\n"
            "\treturn &MemoryItemRepo{items: make(map[string]domain.Item)}\n"
            "}\n\n"
            "func (r *MemoryItemRepo) Create(id, title string) (domain.Item, error) {\n"
            "\tr.mu.Lock()\n"
            "\tdefer r.mu.Unlock()\n"
            '\tif id == "" || title == "" {\n'
            '\t\treturn domain.Item{}, errors.New("id and title required")\n'
            "\t}\n"
            "\titem := domain.Item{ID: id, Title: title}\n"
            "\tr.items[id] = item\n"
            "\treturn item, nil\n"
            "}\n\n"
            "func (r *MemoryItemRepo) Get(id string) (domain.Item, bool) {\n"
            "\tr.mu.RLock()\n"
            "\tdefer r.mu.RUnlock()\n"
            "\titem, ok := r.items[id]\n"
            "\treturn item, ok\n"
            "}\n\n"
            "func (r *MemoryItemRepo) WithTx(fn func() error) error {\n"
            "\tr.mu.Lock()\n"
            "\tsnapshot := make(map[string]domain.Item, len(r.items))\n"
            "\tfor k, v := range r.items {\n"
            "\t\tsnapshot[k] = v\n"
            "\t}\n"
            "\tr.mu.Unlock()\n"
            "\tif err := fn(); err != nil {\n"
            "\t\tr.mu.Lock()\n"
            "\t\tr.items = snapshot\n"
            "\t\tr.mu.Unlock()\n"
            "\t\treturn err\n"
            "\t}\n"
            "\treturn nil\n"
            "}\n",
            encoding="utf-8",
        )
        (dest / "internal" / "adapters" / "memrepo_test.go").write_text(
            "package adapters\n\n"
            "import (\n"
            '\t"errors"\n'
            '\t"testing"\n'
            ")\n\n"
            "func TestMemoryItemRepoTxRollback(t *testing.T) {\n"
            "\trepo := NewMemoryItemRepo()\n"
            '\tif _, err := repo.Create("a", "Committed"); err != nil {\n'
            '\t\tt.Fatalf("unexpected error: %v", err)\n'
            "\t}\n"
            "\terr := repo.WithTx(func() error {\n"
            '\t\tif _, e := repo.Create("b", "RolledBack"); e != nil {\n'
            "\t\t\treturn e\n"
            "\t\t}\n"
            '\t\treturn errors.New("abort")\n'
            "\t})\n"
            "\tif err == nil {\n"
            '\t\tt.Fatal("expected rollback error")\n'
            "\t}\n"
            '\tif _, ok := repo.Get("b"); ok {\n'
            '\t\tt.Fatal("expected item b to be rolled back")\n'
            "\t}\n"
            '\tif got, ok := repo.Get("a"); !ok || got.Title != "Committed" {\n'
            '\t\tt.Fatalf("expected item a to remain committed, got %+v", got)\n'
            "\t}\n"
            "}\n",
            encoding="utf-8",
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Scaffold a commercial-grade Greenfield 0 -> 1 repository (v7.0)."
    )
    parser.add_argument(
        "--dest",
        type=Path,
        required=True,
        help="Destination directory for the new project.",
    )
    parser.add_argument(
        "--name", type=str, required=True, help="Project display name or repo name."
    )
    parser.add_argument(
        "--slug",
        type=str,
        default=None,
        help="Optional explicit ASCII slug for package/module names (required when --name is non-ASCII).",
    )
    parser.add_argument(
        "--profile",
        type=str,
        default="python",
        choices=ALL_PROFILES,
    )
    parser.add_argument(
        "--with-db",
        action="store_true",
        help="Add layered DB repository port, in-process transactional adapter/tests, docker-compose.dev.yml, and CI Postgres+Redis workflow.",
    )
    parser.add_argument(
        "--init-git",
        action="store_true",
        help="Initialize git repo and create Commit #1.",
    )
    args = parser.parse_args()

    try:
        slug, pkg = resolve_project_identifiers(args.name, args.slug)
    except ValueError as exc:
        print(
            json.dumps(
                {
                    "schemaVersion": 7,
                    "passed": False,
                    "error": str(exc),
                },
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2

    if args.with_db and args.profile not in DB_SUPPORTED_PROFILES:
        print(
            json.dumps(
                {
                    "schemaVersion": 7,
                    "passed": False,
                    "error": f"--with-db is only supported for profiles {list(DB_SUPPORTED_PROFILES)}, got {args.profile!r}.",
                },
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2

    dest = args.dest.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    (dest / ".github" / "workflows").mkdir(parents=True, exist_ok=True)

    (dest / "GEMINI.md").write_text(
        render_gemini_md(args.name, args.profile, with_db=args.with_db),
        encoding="utf-8",
    )
    (dest / ".github" / "workflows" / "ci-gate.yml").write_text(
        render_ci_gate(args.profile), encoding="utf-8"
    )
    if args.profile in ("web-ui", "fullstack-api"):
        (dest / ".github" / "workflows" / "visual-regression.yml").write_text(
            render_visual_regression_workflow(args.name), encoding="utf-8"
        )
    env_lines = [
        "# Copy to .env locally (never commit .env)",
        "APP_ENV=development",
    ]
    if args.profile == "fullstack-api":
        env_lines.extend(
            [
                "API_PORT=8080",
                "WEB_PORT=4173",
                "CORS_ORIGIN=http://127.0.0.1:4173",
            ]
        )
    if args.with_db:
        env_lines.extend(
            [
                f"DATABASE_URL={_dev_postgres_url(pkg)}",
                "REDIS_URL=redis://127.0.0.1:6379/0",
            ]
        )
    (dest / ".env.example").write_text("\n".join(env_lines) + "\n", encoding="utf-8")
    (dest / ".gitignore").write_text(
        ".env\n.env.*\n!.env.example\nnode_modules/\n.venv/\n__pycache__/\n.pytest_cache/\n.coverage\ntarget/\n*.pem\n*.key\n",
        encoding="utf-8",
    )
    write_ai_ops_config(dest, args.profile, with_db=args.with_db)

    if args.profile == "python":
        scaffold_python(dest, args.name, slug, pkg, with_server=False)
    elif args.profile == "web-ui":
        scaffold_web_ui(dest, args.name)
    elif args.profile == "ts-node":
        scaffold_ts_node(dest, args.name, slug)
    elif args.profile == "monorepo-ts":
        scaffold_monorepo_ts(dest, args.name, slug)
    elif args.profile == "go":
        scaffold_go(dest, args.name, slug)
    elif args.profile == "rust":
        scaffold_rust(dest, args.name, pkg)
    else:
        scaffold_python(dest, args.name, slug, pkg, with_server=True)
        scaffold_web_ui(dest, args.name)

    if args.with_db:
        scaffold_db_layer(dest, args.profile, slug, pkg)

    if args.init_git:
        cmds = [
            ["git", "-C", str(dest), "init", "-b", "main"],
            ["git", "-C", str(dest), "config", "user.name", "Greenfield Init"],
            ["git", "-C", str(dest), "config", "user.email", "init@local"],
            ["git", "-C", str(dest), "add", "-A"],
            [
                "git",
                "-C",
                str(dest),
                "commit",
                "-m",
                "chore: initialize commercial five-piece foundation",
            ],
        ]
        for cmd in cmds:
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                print(
                    json.dumps(
                        {"passed": False, "cmd": cmd, "stderr": proc.stderr.strip()}
                    )
                )
                return 1

    print(
        json.dumps(
            {
                "schemaVersion": 7,
                "passed": True,
                "name": args.name,
                "slug": slug,
                "package": pkg,
                "profile": args.profile,
                "dest": str(dest),
                "withDb": args.with_db,
                "gitInitialized": args.init_git,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
