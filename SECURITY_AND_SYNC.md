# Enterprise Security, Supply-Chain & Air-Gapped Sync Standard (L4)

> Applies to ALL repositories in `~/repos`. Enforced in Cloud Sandbox via `_ai-ops/scripts/secret-and-diff-audit.py` and `_ai-ops/scripts/sync-manifest.py` before any file is written to Termux.

## 1. Zero-Secret & Zero-Pollution Redlines
- **Never commit or sync**: `.env` (only `.env.example`/`.sample`/`.template`), private keys/certs (`*.pem`, `*.key`, `*.p12`, `*.pfx`), hardcoded API keys/tokens (OpenAI/Google/GitHub/AWS/Stripe/Bearer/JWT), `node_modules/`, `dist/`, `.venv/`, `__pycache__/`, `target/`, `scratch/`.
- **Web/UI Security**: Never use raw `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `dangerouslySetInnerHTML`, `eval`, `new Function`, or `document.write`. Validate external URLs with single-arg `new URL(raw)` allowing only `http:`/`https:`, and add `rel="noopener noreferrer"` on external links.
- **Backend/CLI Security**: Never interpolate untrusted input into shell commands (`shell=True` / `exec`) or raw SQL strings; use parameterized queries and argument arrays.

## 2. Supply-Chain & Diff Integrity Redlines
- **Unapproved Edits Blocked**: Do not modify lockfiles (`package-lock.json`, `pnpm-lock.yaml`, `uv.lock`, `go.sum`, `Cargo.lock`), CI workflows (`.github/workflows/*`, `.github/actions/*`), or governance docs (`GEMINI.md`, `AGENTS.md`, `CONTRACTS.md`) unless explicitly authorized for the current task.
- **Anti-Cheat Assertion Audit**: Reviewing implementation diffs MUST include reviewing test diffs. Deleting tests, loosening assertions, skipping suites (`it.skip`, `pytest.mark.skip`), or injecting suppression comments (`@ts-ignore`, `@ts-expect-error`, `@ts-nocheck`, `biome-ignore`, `eslint-disable`, `# noqa`, `# type: ignore`, `//nolint`, `#[allow(...)]`) is forbidden without explicit written approval.

## 3. Deterministic Sandbox -> Termux Sync Protocol (SSOT)
1. Run L4 audit in Cloud Sandbox (or via `run-gates.py --supply-chain-audit`):
   `python3 _ai-ops/scripts/secret-and-diff-audit.py --repo <repo_dir> --supply-chain-audit`
2. Sync ONLY verified source files to Termux:
   - **1–10 files (no deletes/renames)**: generate SHA-256 manifest (`sync-manifest.py generate --repo <repo_dir> --files <f1> ... --out /tmp/sync-manifest.json`), apply atomic multi-file patch/write on Termux (no temp `.b64`), and verify 100% SHA-256 match.
   - **11+ files or delete/rename sets**: pack in sandbox (`sync-manifest.py bundle --repo <repo_dir> --from-git --out-dir /tmp/sync-bundle`) and apply on Termux (`sync-manifest.py apply --repo <repo_dir> --bundle-dir ...`, enforcing `HEAD == baseCommit` conflict lock, `git apply --check`, 100% SHA-256 verification, and automatic `git apply -R` rollback on mismatch).
3. On Termux, run `python3 _ai-ops/scripts/sync-manifest.py hygiene --root . --clean-temp` (0 findings), then stage ONLY whitelisted paths:
   `git add -- <f1> <f2> ...` (NEVER `git add -A`, `git add -u`, or `git add .`).
4. Commit on a feature branch; run `git push` and `gh pr create` in separate short (`<= 10s`) calls. If a push or apply times out on a flaky network, inspect remote/local status (`git status -sb` / `git ls-remote`) before retrying or rolling back to `baseCommit` — never leave a dirty working tree for the next session. Never force-push or merge without explicit user approval.
