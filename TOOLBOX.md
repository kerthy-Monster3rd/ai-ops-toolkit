# Opening Toolbox & Multi-Language L1–L4 Verification Standard (v7.0)

> Canonical bootstrap matrix and commercial-grade verification protocol for all AI accounts/clients operating in `~/repos`.
> Config-driven, language-agnostic, zero-vendor-lock-in, and verified end-to-end across `ts-node`, `python`, `web-ui`, `fullstack-api`, `monorepo-ts`, `go`, and `rust`.

## 1. Dual-Plane Tool Matrix (Hard Boundary)

### Plane A — Termux Gateway (Lightweight Auth & Sync ONLY)
- **Allowed CLI**: `git`, `gh`, `python3` (strictly for SHA-256 verification, `archive-repo`, `sync-manifest.py apply`, and `sync-manifest.py hygiene`).
- **Allowed Gateway Ops**: file listing, read-only batch reads, atomic multi-file patching/writing of verified final sources, lightweight git status/commit/push, and PR management (keep each shell call `<= 10s`).
- **Hard Deny**: `npm ci`, `npm install`, `pnpm`, `bun`, `pip install`, `uv`, `tsc`, `vitest`, `pytest`, `vite build`, `playwright`, `go test`, `cargo test`, or storing `node_modules` / `dist` / `.venv` / `__pycache__`.

### Plane B — Cloud Sandbox Workstation (All Heavy Compute & Verification)
Run `python3 _ai-ops/scripts/bootstrap.py --profile <profile> --ensure-tools [--strict-tools]` on Turn 1:
- **Core Runtime & VCS**: `node` (`>= 18`; auto-installs user-space Node 22 LTS (`.nvmrc` -> `engines.node`) into `$HOME/.local/node`), `npm`, `pnpm` (user-space auto-install), `go` (auto-installs user-space Go `1.22.12` into `$HOME/.local/go` when `go` profile is active), `git`, `python3` (`>= 3.11`), `jq`, `curl`, `rg`, plus `rustc` / `cargo` runtime probes.
- **Headless Browser & Visual Regression Stack (Zero Extra Repo Deps)**:
  - `chromium` / `google-chrome` (headless CDP `--remote-debugging-port`) + `ffmpeg` + Python `PIL`, `numpy`, `websockets`, `requests` for `visual-smoke.py`.
- **Lazy Sandbox-Only Tools**: `ruff`, `pyright`, `pytest`, `pytest-cov`, `pip-audit` (installed only when `python` / `fullstack-api` profile is active and missing; skipped on `auto/generic` pre-warm so startup completes fast); any missing or failed required tool is reported in `degradedTools` and fails fast under `--strict-tools`.

## 2. Config-Driven Multi-Language L1–L4 Profiles

Machine-readable profiles live in `_ai-ops/profiles/` (`ts-node.json`, `python.json`, `web-ui.json`, `fullstack-api.json`, `monorepo-ts.json`, `go.json`, `rust.json`) and can be overridden per repo via `.ai-ops.json` (schema v7):

| Layer | TS / Node / Monorepo | Python / Fullstack API | Web UI / Go / Rust |
| :--- | :--- | :--- | :--- |
| **L1 Static & Boundary** | `tsc` + `biome` (0 warnings) + `boundary-check.py` (tsconfig paths + cycle check) | `ruff check/format` + `pyright` + `boundary-check.py` (AST + cycle check) | `boundary-check.py` (Go `go.mod` + Rust `crate::`/`mod` + DFS cycles) / `go vet` / `cargo fmt + clippy -D warnings` |
| **L2 Behavior & Build** | `node --test` / `vitest --coverage` + `npm run build` | `pytest --cov=src --cov-fail-under=70` | Static artifact check / `go test -race -cover` / `cargo test` |
| **L3 Runtime / Visual** | `api-smoke.py` (when `api-smoke.json` exists) | `api-smoke.py` (multi-method + schema) + `visual-smoke.py` | `visual-smoke.py` (`1280x800` + `390x844`, multi-step CDP, anti-false-green, `--baseline` diff & `--update-baseline`) |
| **L4 Audit & Sync** | `secret-and-diff-audit.py` (secrets, high-entropy, sinks, anti-cheat, `--supply-chain-audit`) + `sync-manifest.py` | Same L4 gate | Same L4 gate + `sync-manifest.py hygiene --clean-temp` on Termux |

## 3. Stateful Database & Middleware Verification Strategy (Three-Tier)
- **Tier 1 (Cloud Sandbox L2/L3 Fast Loop)**: Use `--with-db` in `scaffold-greenfield.py` (supports `python`, `fullstack-api`, `ts-node`, `go`) to generate layered `domain` repository ports + in-process transactional adapters (`SQLite` versioned migrations/rollback in Python, transactional snapshot repos in Node/Go) with zero daemon or root requirements.
- **Tier 2 (Shared Cloud Dev Branching)**: Use managed serverless dev branches (e.g., Neon/Supabase/Upstash) via non-committed env vars (guarded by L4 secret audit) when real remote persistence is required.
- **Tier 3 (Heavy Containerized Integration)**: `--with-db` emits `docker-compose.dev.yml` (PostgreSQL 16 + Redis 7 healthchecks) and `.github/workflows/integration-db.yml` (`services:` PostgreSQL 16 + Redis 7); inspect PR checks from Termux with `gh pr checks`.

## 4. Universal Cloud Scripts (`_ai-ops/scripts/`)
- `bootstrap.py`: `BASH_ENV`-immune Python 3 entrypoint for `bootstrap-sandbox.sh` (prevents `.bashrc` stalls and shell-prefix policy denials).
- `bootstrap-sandbox.sh`: Turn-1 probe (v7.0), Node 22 LTS (`.nvmrc` -> `engines.node`), `pnpm`, & user-space Go `1.22.12` parity, Rust probe, lazy profile-scoped Python tools + `pip-audit` ensure/probe, explicit `degradedTools` + `--strict-tools`, emits `[Sandbox Ready v7.0]`.
- `pack-ops.py`: Deterministic (`gzip mtime=0`) packer/unpacker for `_ai-ops/{scripts,profiles,templates}` with SHA-256 verification, cross-chunk archive consistency check, `--chunk-bytes 26000` chunking, and current-`mtime` safe extraction.
- `run-gates.py`: Config-driven L1–L4 orchestrator (v7.0) reading `profiles/*.json` & `.ai-ops.json` (including config-driven Python `coverageThreshold`), auto-detecting `api-smoke.json`, `visual-smoke.json`, and visual baseline dirs (`.ai-ops/visual-baselines`, `tests/visual-baselines`), with one-flag `--update-baseline` fallback (no `--baseline` required), forwarding `--max-diff-pct` and `--supply-chain-audit`, with runtime fingerprint in JSON/Markdown PR tables.
- `scaffold-greenfield.py`: 1-command Greenfield 0 → 1 generator (v7.0) across all 7 profiles (`python`, `web-ui`, `ts-node`, `fullstack-api`, `monorepo-ts`, `go`, `rust`), with explicit `--slug` / non-ASCII guard, default `visualBaselineDir` + CI `visual-regression.yml` for `web-ui`/`fullstack-api`, fullstack `API_PORT`/`WEB_PORT`/`CORS_ORIGIN` + `/api/v1/info` contract, redaction-proof DB templates, optional `--with-db` layered DB + CI Postgres/Redis template, and 100% L1–L4 green Commit #1.
- `api-smoke.py`: Zero-dep L3 backend/API runner (v7.0) supporting GET/POST/PUT/PATCH/DELETE, custom headers, JSON bodies, strict `expectSchema` (rejects `bool` for `int`), and `expectContains`.
- `boundary-check.py`: Universal one-way layer boundary & DFS cycle gate (v7.0) supporting Python AST, comment-stripped JS/TS (`tsconfig.json` `paths`), Go (`go.mod` module stripping), and Rust (`use crate::`/`super::`/`mod`).
- `visual-smoke.py`: Zero-coupling headless Chromium CDP runner (v7.0) with multi-step interactions (`click`/`fill`/`assert_text`/`wait`), per-viewport `path`, `chrome-error://` false-green guard, `--baseline` pixel diff heatmaps, `--update-baseline`, `--strict-baseline`, and `contact-sheet.png`.
- `secret-and-diff-audit.py`: L4 scanner (v7.0, redaction-proof) for secrets/Bearer/JWT/Slack/DB URI/high-entropy strings, forbidden files, suppressions, `any`, dangerous DOM/Python sinks, bare `except:`, lowered coverage gates, weakened tests, npm supply-chain install hooks, and non-silent `--supply-chain-audit` (scoped `-r requirements.txt` + timeout guard, reporting `executed` / `missing_tool` / `timeout` / `skipped_no_dependencies`).
- `sync-manifest.py`: SHA-256 manifest (dotfile-safe v7.0), normalized multi-file patch bundle (`bundle --from-git`/`apply` with `HEAD == baseCommit` lock, delete/rename sync, and automatic `git apply -R` rollback), private repo bridge (`archive-repo`/`hydrate-repo`), and Termux `hygiene --clean-temp`.
- `register-project.py`: Deterministic repository registry manager (v7.0) for `_ai-ops/PROJECTS.json` (`list`, `register` upsert with strict profile/URL validation, `unregister`, atomic writes).
- `self-test.py`: Meta-CI self-verification & regression harness (v7.0, redaction-proof, 13 suites) with `--quick` and `--full` modes validating static checks, guards, Go/Rust boundaries, `bootstrap.py` v7.0 probe, dotfile sync & zero-redaction static guard, `register-project.py` CRUD & config-driven `coverageThreshold`, one-flag visual baseline + Chromium CI workflow regression, `--with-db` + fullstack port/CORS E2E, L4/supply-chain (`missing_tool` + `executed`), and `sync-manifest` bundle/apply/conflict-lock/SHA-256 rollback E2E.
