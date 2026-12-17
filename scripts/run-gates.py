#!/usr/bin/env python3
"""Config-Driven Unified L1-L4 Commercial Verification Gate Orchestrator (v7.0).

Reads `_ai-ops/profiles/<profile>.json` and optional repo `.ai-ops.json` overrides.
Runs L1 (static/lint/typecheck/boundary), L2 (tests/coverage/build),
L3 (auto-detected API smoke + visual smoke — fails rather than silently skipping when
web-ui/fullstack-api dist is missing), and L4 (secret/sink/redline/supply-chain audit,
strict by default), emitting `gate-report.json` with `baseCommit` fingerprint and a
standardized Markdown PR evidence table.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any


def detect_profile(repo: Path, repo_cfg: dict[str, Any]) -> str:
    if isinstance(repo_cfg.get("profile"), str) and repo_cfg["profile"]:
        return str(repo_cfg["profile"])
    if (repo / "Cargo.toml").is_file():
        return "rust"
    if (repo / "go.mod").is_file():
        return "go"
    if (repo / "pnpm-workspace.yaml").is_file() or (repo / "turbo.json").is_file():
        return "monorepo-ts"
    has_pkg = (repo / "package.json").is_file()
    has_py = (repo / "pyproject.toml").is_file() or (
        repo / "requirements.txt"
    ).is_file()
    has_dist = (repo / "dist" / "index.html").is_file()
    if (has_pkg and has_py) or (has_py and has_dist):
        return "fullstack-api"
    if has_pkg:
        return "ts-node"
    if has_py:
        return "python"
    return "web-ui"


def load_json_if_exists(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    return dict(json.loads(path.read_text(encoding="utf-8")))


def _git_head(repo: Path) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def run_step(name: str, cmd: list[str] | str, cwd: Path) -> dict[str, Any]:
    env = os.environ.copy()
    env.pop("BASH_ENV", None)
    local_bins = f"{Path.home()}/.local/node/bin:{Path.home()}/.local/go/bin:{Path.home()}/.local/bin:{Path.home()}/.cargo/bin:/usr/local/go/bin"
    env["PATH"] = f"{local_bins}:{env.get('PATH', '')}"
    t0 = time.monotonic()
    use_shell = isinstance(cmd, str)
    cmd_display = cmd if isinstance(cmd, str) else " ".join(cmd)
    try:
        proc = subprocess.run(
            ["bash", "-c", cmd] if use_shell else cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        elapsed = round(time.monotonic() - t0, 2)
        return {
            "step": name,
            "cmd": cmd_display,
            "passed": False,
            "exitCode": 127,
            "durationSec": elapsed,
            "outputTail": f"command not found: {cmd_display.split()[0]}",
        }
    elapsed = round(time.monotonic() - t0, 2)
    tail = (proc.stdout + "\n" + proc.stderr).strip()[-1200:]
    return {
        "step": name,
        "cmd": cmd_display,
        "passed": proc.returncode == 0,
        "exitCode": proc.returncode,
        "durationSec": elapsed,
        "outputTail": tail,
    }


def _needs_shell(cmd_str: str) -> bool:
    return any(tok in cmd_str for tok in ("&&", "||", "|", ";", ">", "<", "$("))


def render_markdown_table(report: dict[str, Any]) -> str:
    env_info = report.get("environment", {})
    lines = [
        f"### L1–L4 Verification Report (`{report['repo']}` | profile: `{report['profile']}`)",
        "",
        f"> Runtime: Python `{env_info.get('python', 'unknown')}` | OS: `{env_info.get('platform', 'unknown')}` | Base: `{report.get('baseCommit', 'n/a')[:12]}` | Schema: `v{report.get('schemaVersion', 7)}`",
        "",
        "| Layer | Step | Status | Duration |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for stage in report["stages"]:
        status = "PASS" if stage["passed"] else f"FAIL (rc={stage['exitCode']})"
        lines.append(
            f"| {stage['layer']} | `{stage['step']}` | {status} | {stage['durationSec']}s |"
        )
    lines.append("")
    lines.append(
        f"**Overall**: {'PASS' if report['passed'] else 'FAIL'} ({report['totalDurationSec']}s)"
    )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Config-driven unified L1-L4 verification gate runner (v7.0)."
    )
    parser.add_argument(
        "--repo", type=Path, required=True, help="Target repository directory."
    )
    parser.add_argument(
        "--profile",
        type=str,
        default="auto",
        help="Profile name (auto, ts-node, python, web-ui, fullstack-api, monorepo-ts, go, rust).",
    )
    parser.add_argument(
        "--dist",
        type=Path,
        default=None,
        help="Optional static build dir for L3 visual smoke.",
    )
    parser.add_argument(
        "--url", type=str, default=None, help="Optional live URL for L3 visual smoke."
    )
    parser.add_argument(
        "--api-config",
        type=Path,
        default=None,
        help="Optional api-smoke.json path for L3 API smoke.",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="Optional baseline screenshot dir for L3 diff.",
    )
    parser.add_argument(
        "--max-diff-pct",
        type=float,
        default=None,
        help="Optional max pixel diff %% threshold forwarded to visual-smoke.py.",
    )
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="Update visual baseline screenshots in --baseline (or repo visualBaselineDir).",
    )
    parser.add_argument(
        "--no-auto-l3",
        action="store_true",
        help="Disable automatic detection of api-smoke.json and visual-smoke.json.",
    )
    parser.add_argument(
        "--allow-deps",
        action="store_true",
        help="Allow dependency manifest changes in L4.",
    )
    parser.add_argument(
        "--allow-governance",
        action="store_true",
        help="Allow protected CI/governance/lockfile changes in L4.",
    )
    parser.add_argument(
        "--strict-l4",
        action="store_true",
        help="Fail L4 on warnings as well as errors.",
    )
    parser.add_argument(
        "--supply-chain-audit",
        action="store_true",
        help="Explicitly enable L4 supply-chain audit (enabled by default unless --skip-supply-chain).",
    )
    parser.add_argument(
        "--skip-supply-chain",
        action="store_true",
        help="Opt out of default L4 npm audit / pip-audit execution.",
    )
    parser.add_argument(
        "--json-out", type=Path, default=None, help="Write unified gate-report.json."
    )
    parser.add_argument(
        "--md-out", type=Path, default=None, help="Write Markdown PR evidence table."
    )
    args = parser.parse_args()

    repo = args.repo.resolve()
    if not repo.is_dir():
        print(f"ERROR: repo directory not found: {repo}", file=sys.stderr)
        return 1

    scripts_dir = Path(__file__).resolve().parent
    profiles_dir = scripts_dir.parent / "profiles"
    repo_cfg = load_json_if_exists(repo / ".ai-ops.json")
    profile = detect_profile(repo, repo_cfg) if args.profile == "auto" else args.profile
    profile_cfg = load_json_if_exists(profiles_dir / f"{profile}.json")

    stages: list[dict[str, Any]] = []
    t_start = time.monotonic()

    def record(layer: str, name: str, cmd: list[str] | str, cwd: Path = repo) -> None:
        res = run_step(name, cmd, cwd)
        res["layer"] = layer
        stages.append(res)

    def record_cmd_str(layer: str, cmd_str: str) -> None:
        cmd: list[str] | str = (
            cmd_str if _needs_shell(cmd_str) else shlex.split(cmd_str)
        )
        record(layer, cmd_str, cmd)

    custom_gates = repo_cfg.get("gates")
    if isinstance(custom_gates, dict):
        for cmd_str in custom_gates.get("L1_static", []):
            record_cmd_str("L1", str(cmd_str))
        for cmd_str in custom_gates.get("L2_test_and_build", []):
            record_cmd_str("L2", str(cmd_str))
        for cmd_str in custom_gates.get("L3_runtime", []):
            record_cmd_str("L3", str(cmd_str))
    else:
        if profile in ("python", "fullstack-api"):
            record("L1", "ruff check", ["ruff", "check", "."])
            record("L1", "ruff format --check", ["ruff", "format", "--check", "."])
            record("L1", "pyright", ["pyright"])
            cov_target = "src" if (repo / "src").is_dir() else "."
            raw_cov = repo_cfg.get("coverageThreshold")
            if raw_cov is None and isinstance(repo_cfg.get("defaultCoverage"), dict):
                raw_cov = repo_cfg["defaultCoverage"].get("lines")
            if raw_cov is None and isinstance(profile_cfg.get("defaultCoverage"), dict):
                raw_cov = profile_cfg["defaultCoverage"].get("lines")
            cov_min = int(raw_cov) if raw_cov is not None else 70
            record(
                "L2",
                "pytest --cov",
                ["pytest", f"--cov={cov_target}", f"--cov-fail-under={cov_min}"],
            )

        if profile in ("ts-node", "fullstack-api", "monorepo-ts"):
            pkg_json = repo / "package.json"
            if pkg_json.is_file():
                pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
                scripts = pkg.get("scripts", {})
                if "check" in scripts:
                    record("L1-L2", "npm run check", ["npm", "run", "check"])
                else:
                    if "lint" in scripts:
                        record("L1", "npm run lint", ["npm", "run", "lint"])
                    if "typecheck" in scripts:
                        record("L1", "npm run typecheck", ["npm", "run", "typecheck"])
                    if "test" in scripts:
                        record("L2", "npm test", ["npm", "test"])
                    if "build" in scripts:
                        record("L2", "npm run build", ["npm", "run", "build"])

        if profile in ("go", "rust"):
            prof_gates = profile_cfg.get("gates", {})
            if isinstance(prof_gates, dict):
                for cmd_str in prof_gates.get("L1_static", []):
                    record_cmd_str("L1", str(cmd_str))
                for cmd_str in prof_gates.get("L2_test_and_build", []):
                    record_cmd_str("L2", str(cmd_str))

    if isinstance(repo_cfg.get("layers"), list) and repo_cfg["layers"]:
        record(
            "L1",
            "boundary-check",
            [
                sys.executable,
                str(scripts_dir / "boundary-check.py"),
                "--repo",
                str(repo),
            ],
        )

    api_cfg = args.api_config
    if api_cfg is None and not args.no_auto_l3:
        cand_api = repo / str(repo_cfg.get("apiSmokeConfig", "api-smoke.json"))
        if cand_api.is_file():
            api_cfg = cand_api
    if api_cfg is not None and api_cfg.is_file():
        record(
            "L3",
            "api-smoke",
            [
                sys.executable,
                str(scripts_dir / "api-smoke.py"),
                "--config",
                str(api_cfg.resolve()),
                "--cwd",
                str(repo),
            ],
        )

    dist_dir = args.dist
    has_custom_l3 = isinstance(custom_gates, dict) and bool(
        custom_gates.get("L3_runtime")
    )
    if (
        dist_dir is None
        and args.url is None
        and not args.no_auto_l3
        and not has_custom_l3
    ):
        cand_vis_cfg = repo / str(
            repo_cfg.get("visualSmokeConfig", "visual-smoke.json")
        )
        cand_dist = repo / str(repo_cfg.get("dist", "dist"))
        if cand_vis_cfg.is_file() or profile in ("web-ui", "fullstack-api"):
            if cand_dist.is_dir():
                dist_dir = cand_dist
            elif cand_vis_cfg.is_file():
                stages.append(
                    {
                        "layer": "L3",
                        "step": "visual-smoke",
                        "cmd": f"missing dist dir: {cand_dist}",
                        "passed": False,
                        "exitCode": 1,
                        "durationSec": 0.0,
                        "outputTail": f"visual-smoke.json is present but dist directory not found: {cand_dist}",
                    }
                )

    if dist_dir or args.url:
        vis_out = Path(tempfile.gettempdir()) / "gate-visual-smoke"
        visual_cmd = [
            sys.executable,
            str(scripts_dir / "visual-smoke.py"),
            "--out",
            str(vis_out),
        ]
        if dist_dir:
            visual_cmd.extend(["--dist", str(dist_dir.resolve())])
        if args.url:
            visual_cmd.extend(["--url", args.url])
        baseline_dir = args.baseline
        if baseline_dir is None and not args.no_auto_l3:
            cfg_base = repo_cfg.get("visualBaselineDir")
            candidates = (
                [repo / str(cfg_base)]
                if isinstance(cfg_base, str) and cfg_base
                else [
                    repo / ".ai-ops" / "visual-baselines",
                    repo / "tests" / "visual-baselines",
                ]
            )
            if args.update_baseline:
                baseline_dir = candidates[0]
            else:
                for cand in candidates:
                    if cand.is_dir() and any(cand.glob("*.png")):
                        baseline_dir = cand
                        break
        if baseline_dir:
            visual_cmd.extend(["--baseline", str(baseline_dir.resolve())])
            if args.update_baseline:
                visual_cmd.append("--update-baseline")
        max_diff = args.max_diff_pct
        if max_diff is None and repo_cfg.get("visualMaxDiffPct") is not None:
            max_diff = float(repo_cfg["visualMaxDiffPct"])
        if max_diff is not None:
            visual_cmd.extend(["--max-diff-pct", str(max_diff)])
        cfg = repo / str(repo_cfg.get("visualSmokeConfig", "visual-smoke.json"))
        if cfg.is_file():
            visual_cmd.extend(["--config", str(cfg)])
        record("L3", "visual-smoke", visual_cmd)

    l4_cmd = [
        sys.executable,
        str(scripts_dir / "secret-and-diff-audit.py"),
        "--repo",
        str(repo),
    ]
    if args.allow_deps:
        l4_cmd.append("--allow-deps")
    if args.allow_governance:
        l4_cmd.append("--allow-governance")
    if args.strict_l4:
        l4_cmd.append("--strict-warnings")
    if not args.skip_supply_chain or args.supply_chain_audit:
        l4_cmd.append("--supply-chain-audit")
    record("L4", "secret-and-diff-audit", l4_cmd)

    passed = all(s["passed"] for s in stages)
    report: dict[str, Any] = {
        "schemaVersion": 7,
        "repo": repo.name,
        "profile": profile,
        "baseCommit": _git_head(repo),
        "generatedAt": dt.datetime.now(dt.UTC).isoformat(),
        "passed": passed,
        "totalDurationSec": round(time.monotonic() - t_start, 2),
        "environment": {
            "python": platform.python_version(),
            "platform": f"{platform.system()}-{platform.machine()}",
        },
        "stages": stages,
    }

    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload, encoding="utf-8")
    if args.md_out:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(render_markdown_table(report), encoding="utf-8")

    print(payload, end="")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
