---
name: greenfield-init
description: Initialize a new repository with commercial-grade architecture, strict lint/typecheck, unified check entrypoint, CI gate, and L1-L4 verification on Turn 1. Use ONLY when creating a brand-new repository or bootstrapping missing engineering gates; do NOT trigger for routine feature edits in an already-bootstrapped repo.
---

# Greenfield 0 -> 1 Bootstrap Workflow (v7.0)

1. Read `_ai-ops/GREENFIELD.md`, `_ai-ops/TOOLBOX.md`, `_ai-ops/CHECKLIST.md`, and the matching `_ai-ops/profiles/<profile>.json`.
2. Run `python3 _ai-ops/scripts/bootstrap.py --profile <profile> --ensure-tools` in Cloud Sandbox and emit `[Sandbox Ready v7.0]`.
3. Instantiate the Minimum Five-Piece Foundation across any of the 7 profiles (`python`, `web-ui`, `ts-node`, `fullstack-api`, `monorepo-ts`, `go`, `rust`) via:
   `python3 _ai-ops/scripts/scaffold-greenfield.py --dest <dir> --name "<display-name>" [--slug <ascii-slug>] --profile <profile> [--with-db] --init-git`
   - Generates `GEMINI.md` (`<= 15 KB`), `.ai-ops.json` (schema v7), strict lint/typecheck config, unified check entrypoint, `.gitignore`, `.env.example`, `.github/workflows/ci-gate.yml`, and L3 smoke configs (`api-smoke.json` / `visual-smoke.json` when applicable).
   - Passing `--with-db` (supported on `python`, `fullstack-api`, `ts-node`, `go`) additionally generates layered `domain` repository ports, in-process transactional adapter tests, `docker-compose.dev.yml`, and `.github/workflows/integration-db.yml` (PostgreSQL 16 + Redis 7 `services:`).
4. Verify Commit #1 passes full L1–L4 gates before writing business code (add `--supply-chain-audit` and `--update-baseline` when initializing visual baselines):
   `python3 _ai-ops/scripts/run-gates.py --repo <dir> --supply-chain-audit --json-out /tmp/gate-report.json --md-out /tmp/gate-report.md`
5. Sync verified files back to Termux via `sync-manifest.py` (100% SHA-256 verification + `hygiene --clean-temp`), register the repo in `_ai-ops/PROJECTS.json` once created on GitHub, and post a `handoff` to the collab board.
