# ai-ops-toolkit (v7.0)

Config-driven, dual-plane (lightweight local gateway + Cloud Sandbox) software engineering governance, greenfield scaffolding, and L1–L4 verification toolchain supporting 7 profiles: `python`, `web-ui`, `ts-node`, `fullstack-api`, `monorepo-ts`, `go`, and `rust`.

## One-Click Cloud Sandbox Cold Start

```bash
git clone --depth=1 https://github.com/kerthy-Monster3rd/ai-ops-toolkit.git _ai-ops
python3 _ai-ops/scripts/bootstrap.py --profile auto --ensure-tools
```

> Heavy runtimes (Node 22 LTS, `pnpm`, Go 1.22.12, `ruff`, `pyright`, `pytest`, `pip-audit`) are provisioned on demand in user space by `bootstrap.py` — no binaries or virtualenvs are committed to this repository.

## Quick Commands

- **Greenfield 0 → 1**:
  ```bash
  python3 _ai-ops/scripts/scaffold-greenfield.py --dest ./my-app --name "My App" --profile fullstack-api --with-db --init-git
  ```
- **Unified L1–L4 Verification**:
  ```bash
  python3 _ai-ops/scripts/run-gates.py --repo ./my-app --supply-chain-audit --update-baseline --md-out /tmp/gate-report.md
  ```
- **Project Registry (Local `PROJECTS.json`, gitignored)**:
  ```bash
  cp _ai-ops/PROJECTS.example.json _ai-ops/PROJECTS.json
  python3 _ai-ops/scripts/register-project.py list
  ```
- **Meta-CI Full Self-Test (13 suites)**:
  ```bash
  python3 _ai-ops/scripts/self-test.py
  ```

## Security & Local State Boundary

- `PROJECTS.json` is explicitly `.gitignore`d so local workspace paths and private repository URLs stay on your machine.
- Use `_ai-ops/templates/termux-tunnel.example.sh` with environment variables (`GEMBRIDGE_PORT` / `CF_TUNNEL_TOKEN`) instead of committing tunnel tokens or credentials.
