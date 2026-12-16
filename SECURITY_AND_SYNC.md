# Enterprise Security, Supply-Chain & Air-Gapped Sync Standard (L4)

> Applies to ALL repositories in `~/repos`. Enforced in Cloud Sandbox via `_ai-ops/scripts/secret-and-diff-audit.py` and `_ai-ops/scripts/sync-manifest.py` before any file is written to Termux.

## 1. Zero-Secret & Zero-Pollution Redlines
- **Never commit or sync**: `.env` (only `.env.example`/`.sample`/`.template`), private keys/certs (`*.pem`, `*.key`, `*.p12`, `*.pfx`), hardcoded API keys/tokens (OpenAI/Google/GitHub/AWS/Stripe/Bearer/JWT), `node_modules/`, `dist/`, `.venv/`, `__pycache__/`, `scratch/`.
- **Web/UI Security**: Never use raw `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `dangerouslySetInnerHTML`, `eval`, `new Function`, or `document.write`. Validate external URLs with single-arg `new URL(raw)` allowing only `http:`/`https:`, and add `rel="noopener noreferrer"` on external links.
- **Backend/CLI Security**: Never interpolate untrusted input into shell commands (`shell=True` / `exec`) or raw SQL strings; use parameterized queries and argument arrays.

## 2. Supply-Chain & Diff Integrity Redlines
- **Unapproved Edits Blocked**: Do not modify lockfiles (`package-lock.json`, `pnpm-lock.yaml`, `uv.lock`), CI workflows (`.github/workflows/*`), or governance docs (`GEMINI.md`, `AGENTS.md`, `CONTRACTS.md`) unless explicitly authorized for the current task.
- **Anti-Cheat Assertion Audit**: Reviewing implementation diffs MUST include reviewing test diffs. Deleting tests, loosening assertions, skipping suites (`it.skip`, `pytest.mark.skip`), or injecting suppression comments (`@ts-ignore`, `@ts-expect-error`, `biome-ignore`, `eslint-disable`, `# noqa`, `# type: ignore`) is forbidden without explicit written approval.

## 3. Deterministic Sandbox -> Termux Sync Protocol
1. Run L4 audit in Cloud Sandbox:
   `python3 _ai-ops/scripts/secret-and-diff-audit.py --repo <repo_dir>`
2. Generate SHA-256 manifest for the exact changed source files:
   `python3 _ai-ops/scripts/sync-manifest.py generate --repo <repo_dir> --files <f1> <f2> ... --out /tmp/sync-manifest.json`
3. Write ONLY the verified files to Termux via Gembridge atomic patch/write.
4. Verify SHA-256 hashes match on Termux, then stage ONLY whitelisted paths:
   `git add -- <f1> <f2> ...` (NEVER `git add -A`, `git add -u`, or `git add .`).
5. Commit on a feature branch; run `git push` and `gh pr create` in separate short (`<= 10s`) calls. Never force-push or merge without explicit user approval.
