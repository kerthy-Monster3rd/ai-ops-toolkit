# Greenfield 0 -> 1 Commercial-Grade Architecture Standard

> Mandatory blueprint for starting ANY new repository in `~/repos`.
> Goal: ensure Commit #1 already has production-grade architecture, automated gates, security boundaries, and zero-drift CI — matching or exceeding AGY from Turn 1.

## 1. Minimum Five-Piece Foundation (Required Before Feature Code)

Every new project MUST establish these five pillars in Cloud Sandbox before implementing business logic:

1. **Single-Repo Constitution (`GEMINI.md`, `<= 15 KB`)**
   - Instantiate from `_ai-ops/templates/GEMINI.template.md`.
   - Declare exact stack, layer topology, allowed dependency directions, forbidden dependencies, and the single unified `check` command.
2. **Strict Static & Formatting Baseline (Zero-Warning Policy)**
   - **TypeScript / Node**: `strict: true`, `noUncheckedIndexedAccess: true`, `exactOptionalPropertyTypes` (when feasible), Biome (`lint --error-on-warnings` + `format`), zero `any` / `@ts-ignore` / `biome-ignore`.
   - **Python**: Python `>= 3.11`, `ruff check` + `ruff format --check`, `pyright` (strict/standard) or `mypy --strict`, zero bare `except:` or unapproved `# type: ignore`.
3. **Layered Architecture & Boundary Enforcement**
   - Separate pure domain/core logic (zero DOM / zero framework / zero I/O) from adapters (HTTP, DB, FS, storage) and presentation/UI shells.
   - Enforce one-way dependency flow: `core/protocol -> services/domain -> adapters/ui -> app/entrypoint`.
   - Add a lightweight boundary script (or lint rule) early so cross-layer leakage fails L1 immediately.
4. **Unified Verification Entrypoint + CI Parity**
   - Root command (`npm run check` or `make check` / `scripts/check.sh`) MUST execute L1 + L2 in order: typecheck -> lint/format -> unit tests with coverage threshold -> build/artifact check.
   - Instantiate `.github/workflows/ci-gate.yml` from `_ai-ops/templates/ci-gate.yml` so local Cloud Sandbox and GitHub Actions run the exact same command.
5. **Security Hygiene & L3 Smoke Readiness**
   - Include `.gitignore` (blocking `.env`, secrets, build artifacts, caches) and `.env.example` (never real credentials).
   - For any Web/Frontend project: include a `visual-smoke.json` (or default URL smoke) runnable via `_ai-ops/scripts/visual-smoke.py` on Desktop (`1280x800`) and Mobile (`390x844`).
   - For any Backend/API project: expose a deterministic `/health` endpoint and an automated startup + contract smoke test.

## 2. Default Coverage & Quality Thresholds for New Projects
- **Initial Gate (Commit #1–M1)**: Lines `>= 70%`, Functions `>= 75%`, Branches `>= 60%`.
- **Production Gate (GA)**: Lines `>= 80%`, Functions `>= 80%`, Branches `>= 70%`.
- Never lower thresholds or delete assertions to make a build green.

## 3. Dependency Discipline
- Prefer stdlib and well-maintained, minimal-dependency libraries.
- Lock exact versions via lockfile (`package-lock.json` / `uv.lock` / `poetry.lock`).
- Do not add heavy UI frameworks, ORMs, or state managers unless justified in `GEMINI.md` and approved by the user.

## 4. Turn-1 Handoff Output for a New Project
When initializing a new repository, deliver in Turn 1:
1. `[Sandbox Ready v7.0]` status line from `_ai-ops/scripts/bootstrap-sandbox.sh`.
2. Verified initial tree with all L1–L2 (and L3 if UI) checks passing 100%.
3. Entry added to `_ai-ops/PROJECTS.json` once the remote GitHub repository is created.
