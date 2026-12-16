# <PROJECT_NAME> — Single-Repo Engineering Constitution (`GEMINI.md`)

> Single source of truth for architecture boundaries, verification commands, and security redlines.
> Keep this file `<= 15 KB`. Cross-module contracts and ADRs belong in `CONTRACTS.md`.

## 1. Tech Stack & Dependency Policy
- **Primary Stack**: `<TypeScript 5.x + React + Vite + Vitest | Python 3.11+ + FastAPI + Pytest>`
- **Formatter / Linter**: `<Biome --error-on-warnings | Ruff + Pyright>`
- **Dependency Rule**: Do not add third-party packages or modify lockfiles without explicit user approval.

## 2. Layered Architecture & One-Way Dependency Matrix
```text
core/protocol (pure types, zero I/O, zero DOM)
    └──> domain/services (business logic, deterministic)
            └──> adapters/ui (HTTP, DB, FS, React/Canvas)
                    └──> app/entrypoint (wiring & config only)
```
- **Hard Boundary**: Inner layers MUST NEVER import outer layers. Sibling plugins/features MUST NOT cross-import directly.

## 3. Unified Verification Entrypoint
- **Install**: `<npm ci | pip install -e .[dev]>`
- **Unified Gate (`CI_CMD`)**: `<npm run check | scripts/check.sh>`
  - Must run in order: L1 (typecheck + zero-warning lint/format + boundary check) -> L2 (unit tests + coverage gate + build/artifact check).
- **L3 Smoke / Visual**: `<python3 ../_ai-ops/scripts/visual-smoke.py --dist dist | pytest tests/smoke>`

## 4. Git, Anti-Cheat & Security Redlines
- Never push directly to `main`, never force-push, never merge PRs without explicit user approval.
- Always stage via explicit whitelisted paths (`git add -- <paths>`); never `git add -A` / `-u` / `.`.
- Zero secrets/tokens/`.env`/`*.pem`, zero `any` or lint/type suppressions, zero deleted/weakened test assertions.
- Never use raw `innerHTML`/`eval`/`new Function`/`shell=True`; validate external URLs with single-arg `new URL(raw)`.
