# Cloud Sandbox Pre-Work Checklist (Cross-Account Standard v7.0)

> Read alongside `_ai-ops/TOOLBOX.md`, `_ai-ops/PROJECTS.json`, and (for new repos) `_ai-ops/GREENFIELD.md` BEFORE editing code, installing dependencies, building, or running tests.

## Hard Boundary (Termux vs. Cloud Sandbox)
- **Termux (via Gembridge)**: strictly for reading metadata/files, writing verified final source files or applying `sync.patch` (with `baseCommit` lock + SHA-256 match + automatic rollback), running `sync-manifest.py hygiene --clean-temp`, and running `git` / `gh`.
- **NEVER run on Termux**: `npm ci`, `npm install`, `pnpm`, `bun`, `pip install`, `uv`, `tsc`, `vite build`, `vitest`, `pytest`, `playwright`, `go test`, `cargo test`, or heavy builds.
- **Cloud Sandbox**: all cloning/hydrating, dependency installation, editing, config-driven L1–L4 gates (`run-gates.py`), AST/tsconfig boundary & cycle checks (`boundary-check.py`), multi-method API schema smoke (`api-smoke.py`), headless Chromium CDP multi-step visual regression (`visual-smoke.py`), L4 secret/supply-chain/anti-cheat audit (`secret-and-diff-audit.py`), and patch/manifest generation.

## Path A — Existing Repository (Brownfield: Public or Private)
Skip steps 2–5 for read-only PR/status queries:
- [ ] **1. Orient (Termux)**: Read `_ai-ops/PROJECTS.json`, check collab board `handoff`, read target repo's `GEMINI.md` (if present), and check `git status -sb`.
- [ ] **2. Hydrate Ops & Repo in Cloud Sandbox (Zero-Popup First)**:
  - **Ops toolkit (`_ai-ops/`)**: Prefer `git clone --depth=1 https://github.com/kerthy-Monster3rd/ai-ops-toolkit.git _ai-ops` (1-command cold start) or read-only batch file reads; fallback to `pack-ops.py pack --chunk-bytes 26000` -> `pack-ops.py unpack --chunks-dir`.
  - **Public repo**: `git clone --depth=1 -b <branch> <repo_url>`.
  - **Private repo**: Termux `sync-manifest.py archive-repo` -> Sandbox `sync-manifest.py hydrate-repo` (creates clean git baseline for L4 diff).
- [ ] **3. One-Shot Bootstrap & Runtime Parity**:
  `python3 _ai-ops/scripts/bootstrap.py --repo <dir> --profile <profile> --ensure-tools [--strict-tools] --install "<cmd>" --check "<cmd>"`
  (Strips `BASH_ENV`; auto-aligns user-space Node 22 LTS, `pnpm`, `bun`, Python tools; probes Go/Rust toolchains; `--strict-tools` fails fast if required tools are degraded.)
- [ ] **4. Report Ready Before Coding**:
  `[Sandbox Ready v7.0] repo=<name> | branch=<branch> | profile=<profile> | runtime=<node/py/go/rs> | visual=<chromium/cdp|n/a> | degraded=<N> | baseline=<PASS/WARN>`

## Path B — Brand-New Project (Greenfield 0 -> 1)
- [ ] **1. Probe & Bootstrap Cloud Sandbox**: Run `python3 _ai-ops/scripts/bootstrap.py --profile <profile> --ensure-tools`.
- [ ] **2. One-Command Five-Piece Foundation (All 7 Profiles)**:
  `python3 _ai-ops/scripts/scaffold-greenfield.py --dest <dir> --name <name> --profile <python|web-ui|ts-node|fullstack-api|monorepo-ts|go|rust> --init-git`
- [ ] **3. Verify Commit #1**: Run `python3 _ai-ops/scripts/run-gates.py --repo <dir> --supply-chain-audit [--update-baseline] --json-out /tmp/gate-report.json --md-out /tmp/gate-report.md` (auto-detects `.ai-ops.json` v6, AST/tsconfig/Go/Rust boundary & cycle rules, `api-smoke.json`, `visual-smoke.json`, one-flag `--update-baseline` -> `.ai-ops/visual-baselines`, and non-silent L4 secret/supply-chain audit) and confirm 100% PASS BEFORE writing business features.
- [ ] **4. Register in `_ai-ops/PROJECTS.json`** once initialized on GitHub via `python3 _ai-ops/scripts/register-project.py register --name <name> --repo-url <url> --profile <profile>`.

## Delivery, Push Gate (L1–L4) & Hygiene
1. Run `python3 _ai-ops/scripts/run-gates.py --repo <dir> [--profile <profile>] [--dist <dir>] [--baseline <dir>] --md-out /tmp/gate-report.md` in Cloud Sandbox to verify L1–L4 and produce standardized PR evidence (including environment fingerprint).
2. Sync to Termux:
   - **1–10 files**: `sync-manifest.py generate --repo <dir> --files ...` + atomic multi-file write (no temp `.b64` files) + 100% SHA-256 verify.
   - **10–50+ files or delete/rename sets**: `sync-manifest.py bundle --repo <dir> --from-git --out-dir /tmp/sync-bundle` -> Termux `sync-manifest.py apply --repo <dir> --bundle-dir ...` (enforces `HEAD == baseCommit` conflict lock, runs `git apply --check`, applies patch incl. deletes/renames, verifies 100% SHA-256, and auto-rolls back via `git apply -R` on mismatch).
3. On Termux: run `python3 _ai-ops/scripts/sync-manifest.py hygiene --root . --clean-temp` (0 findings), stage ONLY whitelisted paths (`git add -- <paths>`), commit on a feature branch, run `git push` and `gh pr create` in separate short (`<= 10s`) calls, and merge ONLY with explicit user approval.
4. Post a concise `handoff` to collab board when pausing or opening a PR.

## Post-Compaction Recovery (Mandatory)
- After any context compaction, NEVER reuse prior assistant `[PASS]` claims or counts.
- Re-verify live state via `git status --short`, `git log -1 --oneline`, and re-reading the latest `gate-report.json` before syncing or merging.
