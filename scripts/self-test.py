#!/usr/bin/env python3
"""Meta-CI Self-Test & Regression Harness for `_ai-ops` Toolchain (v7.0).

Runs comprehensive static, unit/negative, E2E, and regression checks against
all `_ai-ops/scripts/` in Cloud Sandbox:
  - --quick: Static lint/format/type checks + non-ASCII --slug guard + Go/Rust boundary & cycle tests
    + bootstrap v7.0 probe + dotfile sync & zero-redaction static guard
  - --full (default): Everything in --quick + one-flag visual baseline & Chromium CI regression E2E
    + --with-db 4-profile E2E + all 7 profiles L1-L4 + sync-manifest & L4 secret/supply-chain regressions
    + register-project.py & config-driven coverageThreshold E2E
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
DB_URI_CRED_RE = re.compile(
    r"(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^\s'\"`]+:[^\s'\"`]+@"
)


def _run(
    cmd: list[str],
    cwd: Path = SCRIPTS_DIR.parent,
    expect_ok: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd, cwd=str(cwd), capture_output=True, text=True, check=False, env=env
    )
    if expect_ok and proc.returncode != 0:
        raise AssertionError(
            f"Command failed (rc={proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout[-1200:]}\nSTDERR:\n{proc.stderr[-1200:]}"
        )
    if not expect_ok and proc.returncode == 0:
        raise AssertionError(
            f"Expected failure but passed: {' '.join(cmd)}\nSTDOUT:\n{proc.stdout[-800:]}"
        )
    return proc


def suite_static() -> str:
    _run(["bash", "-n", str(SCRIPTS_DIR / "bootstrap-sandbox.sh")])
    _run(["bash", "-n", str(SCRIPTS_DIR / "termux-tunnel.sh")])
    _run(["ruff", "check", str(SCRIPTS_DIR)])
    _run(["ruff", "format", "--check", str(SCRIPTS_DIR)])
    _run(["pyright", str(SCRIPTS_DIR)])
    return "bash -n, ruff check, ruff format --check, pyright: 0 errors"


def suite_slug_and_db_guards() -> str:
    with tempfile.TemporaryDirectory(prefix="st-guard-") as tmp:
        p1 = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "scaffold-greenfield.py"),
                "--dest",
                str(Path(tmp) / "cn-no-slug"),
                "--name",
                "新项目初始化",
                "--profile",
                "python",
            ],
            expect_ok=False,
        )
        assert p1.returncode == 2

        p2 = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "scaffold-greenfield.py"),
                "--dest",
                str(Path(tmp) / "cn-with-slug"),
                "--name",
                "新项目初始化",
                "--slug",
                "cn-init-demo",
                "--profile",
                "python",
            ]
        )
        out2 = json.loads(p2.stdout)
        assert out2["passed"] is True and out2["slug"] == "cn-init-demo"

        p3 = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "scaffold-greenfield.py"),
                "--dest",
                str(Path(tmp) / "bad-web-db"),
                "--name",
                "Bad Web",
                "--profile",
                "web-ui",
                "--with-db",
            ],
            expect_ok=False,
        )
        assert p3.returncode == 2
    return "non-ASCII --slug guard & web-ui --with-db rejection verified"


def suite_go_rust_boundaries() -> str:
    with tempfile.TemporaryDirectory(prefix="st-bnd-") as tmp:
        go_repo = Path(tmp) / "go-bnd"
        (go_repo / "internal" / "core").mkdir(parents=True)
        (go_repo / "internal" / "adapters").mkdir(parents=True)
        (go_repo / "go.mod").write_text("module example.com/gobnd\n\ngo 1.22\n")
        (go_repo / "internal" / "core" / "a.go").write_text(
            'package core\n// import "example.com/gobnd/internal/adapters"\nfunc A() int { return 1 }\n'
        )
        (go_repo / "internal" / "adapters" / "b.go").write_text(
            'package adapters\nimport "example.com/gobnd/internal/core"\nfunc B() int { return core.A() }\n'
        )
        p_ok = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "boundary-check.py"),
                "--repo",
                str(go_repo),
            ]
        )
        assert json.loads(p_ok.stdout)["passed"] is True

        (go_repo / "internal" / "core" / "a.go").write_text(
            'package core\nimport "example.com/gobnd/internal/adapters"\nfunc A() int { return adapters.B() }\n'
        )
        p_bad = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "boundary-check.py"),
                "--repo",
                str(go_repo),
            ],
            expect_ok=False,
        )
        bad_go = json.loads(p_bad.stdout)
        assert len(bad_go["violations"]) >= 1 and len(bad_go["cycles"]) >= 1

        rs_repo = Path(tmp) / "rs-bnd"
        (rs_repo / "src" / "core").mkdir(parents=True)
        (rs_repo / "src" / "adapters").mkdir(parents=True)
        (rs_repo / "src" / "core" / "mod.rs").write_text(
            "// use crate::adapters::db;\npub fn a() -> i32 { 1 }\n"
        )
        (rs_repo / "src" / "adapters" / "mod.rs").write_text(
            "use crate::core::a;\npub fn b() -> i32 { a() }\n"
        )
        p_rs_ok = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "boundary-check.py"),
                "--repo",
                str(rs_repo),
            ]
        )
        assert json.loads(p_rs_ok.stdout)["passed"] is True

        (rs_repo / "src" / "core" / "mod.rs").write_text(
            "use crate::adapters::b;\npub fn a() -> i32 { b() }\n"
        )
        p_rs_bad = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "boundary-check.py"),
                "--repo",
                str(rs_repo),
            ],
            expect_ok=False,
        )
        bad_rs = json.loads(p_rs_bad.stdout)
        assert len(bad_rs["violations"]) >= 1 and len(bad_rs["cycles"]) >= 1
    return "Go & Rust positive (0 false positives), violation & DFS cycle detection verified"


def suite_visual_baseline_e2e() -> str:
    with tempfile.TemporaryDirectory(prefix="st-vis-") as tmp:
        repo = Path(tmp) / "vis-app"
        _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "scaffold-greenfield.py"),
                "--dest",
                str(repo),
                "--name",
                "Visual Regression App",
                "--profile",
                "web-ui",
                "--init-git",
            ]
        )
        cfg = json.loads((repo / ".ai-ops.json").read_text(encoding="utf-8"))
        assert cfg.get("visualBaselineDir") == ".ai-ops/visual-baselines"
        vis_wf = (repo / ".github" / "workflows" / "visual-regression.yml").read_text(
            encoding="utf-8"
        )
        assert (
            "workflow_dispatch" in vis_wf
            and "upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9" in vis_wf
        )
        assert "--headless=new" in vis_wf and "--screenshot=" in vis_wf

        # One-flag --update-baseline without explicit --baseline must auto-populate .ai-ops/visual-baselines
        baseline_dir = repo / ".ai-ops" / "visual-baselines"
        p_cap = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "run-gates.py"),
                "--repo",
                str(repo),
                "--update-baseline",
            ]
        )
        assert json.loads(p_cap.stdout)["passed"] is True
        assert (baseline_dir / "01-desktop.png").is_file()
        assert (baseline_dir / "02-mobile.png").is_file()

        p_auto = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "run-gates.py"),
                "--repo",
                str(repo),
                "--max-diff-pct",
                "0.5",
            ]
        )
        assert json.loads(p_auto.stdout)["passed"] is True

        idx = repo / "dist" / "index.html"
        idx.write_text(
            idx.read_text(encoding="utf-8").replace("#0f172a", "#dc2626"),
            encoding="utf-8",
        )
        p_fail = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "run-gates.py"),
                "--repo",
                str(repo),
                "--max-diff-pct",
                "0.5",
            ],
            expect_ok=False,
        )
        assert json.loads(p_fail.stdout)["passed"] is False

        empty_base = Path(tmp) / "empty-base"
        empty_base.mkdir()
        p_strict = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "visual-smoke.py"),
                "--dist",
                str(repo / "dist"),
                "--config",
                str(repo / "visual-smoke.json"),
                "--out",
                str(Path(tmp) / "vis-out"),
                "--baseline",
                str(empty_base),
                "--strict-baseline",
            ],
            expect_ok=False,
        )
        assert json.loads(p_strict.stdout)["passed"] is False
    return "one-flag visual baseline, Chromium CI workflow, mutation fail & strict-baseline verified"


def suite_profiles_and_db_e2e() -> str:
    with tempfile.TemporaryDirectory(prefix="st-prof-") as tmp:
        for prof in ("python", "fullstack-api", "ts-node", "go"):
            repo = Path(tmp) / f"db-{prof}"
            _run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "scaffold-greenfield.py"),
                    "--dest",
                    str(repo),
                    "--name",
                    f"Meta {prof} DB",
                    "--profile",
                    prof,
                    "--with-db",
                    "--init-git",
                ]
            )
            p = _run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "run-gates.py"),
                    "--repo",
                    str(repo),
                    "--supply-chain-audit",
                ]
            )
            assert json.loads(p.stdout)["passed"] is True
            if prof == "fullstack-api":
                assert (
                    repo / ".github" / "workflows" / "visual-regression.yml"
                ).is_file()
                env_ex = (repo / ".env.example").read_text(encoding="utf-8")
                assert (
                    "API_PORT=" in env_ex
                    and "WEB_PORT=" in env_ex
                    and "CORS_ORIGIN=" in env_ex
                )
                api_cfg = json.loads(
                    (repo / "api-smoke.json").read_text(encoding="utf-8")
                )
                assert any(c.get("path") == "/api/v1/info" for c in api_cfg["checks"])

        mono = Path(tmp) / "mono-ts"
        _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "scaffold-greenfield.py"),
                "--dest",
                str(mono),
                "--name",
                "Meta Monorepo TS",
                "--profile",
                "monorepo-ts",
                "--init-git",
            ]
        )
        p_mono = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "run-gates.py"),
                "--repo",
                str(mono),
                "--supply-chain-audit",
            ]
        )
        assert json.loads(p_mono.stdout)["passed"] is True

        rust_repo = Path(tmp) / "rust-svc"
        _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "scaffold-greenfield.py"),
                "--dest",
                str(rust_repo),
                "--name",
                "Meta Rust Svc",
                "--profile",
                "rust",
                "--init-git",
            ]
        )
        p_rs_b = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "boundary-check.py"),
                "--repo",
                str(rust_repo),
            ]
        )
        assert json.loads(p_rs_b.stdout)["passed"] is True
        p_rs_l4 = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "secret-and-diff-audit.py"),
                "--repo",
                str(rust_repo),
            ]
        )
        assert json.loads(p_rs_l4.stdout)["passed"] is True
    return "4 --with-db profiles + monorepo-ts L1-L4 E2E + rust boundary/L4 verified"


def suite_sync_manifest_and_l4() -> str:
    with tempfile.TemporaryDirectory(prefix="st-sync-") as tmp:
        repo = Path(tmp) / "sync-demo"
        _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "scaffold-greenfield.py"),
                "--dest",
                str(repo),
                "--name",
                "Sync Demo",
                "--profile",
                "python",
                "--init-git",
            ]
        )
        p_hyg = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "sync-manifest.py"),
                "hygiene",
                "--root",
                str(repo),
                "--clean-temp",
            ]
        )
        assert json.loads(p_hyg.stdout)["passed"] is True

        # Empty-deps supply-chain-audit reports skipped_no_dependencies cleanly
        p_sc_clean = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "secret-and-diff-audit.py"),
                "--repo",
                str(repo),
                "--supply-chain-audit",
            ]
        )
        sc_clean = json.loads(p_sc_clean.stdout)
        assert sc_clean["passed"] is True
        assert sc_clean["supplyChainAudit"]["status"] == "skipped_no_dependencies"

        # Declared Python deps with missing pip-audit -> non-silent missing_tool + warning
        (repo / "requirements.txt").write_text("pytest>=8.0\n", encoding="utf-8")
        no_audit_env = {**os.environ, "PATH": "/usr/bin:/bin"}
        p_sc_miss = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "secret-and-diff-audit.py"),
                "--repo",
                str(repo),
                "--allow-deps",
                "--supply-chain-audit",
            ],
            env=no_audit_env,
        )
        sc_miss = json.loads(p_sc_miss.stdout)
        assert sc_miss["supplyChainAudit"]["status"] == "missing_tool"
        assert any(
            w.get("rule") == "supply_chain:audit_tool_missing"
            for w in sc_miss["warnings"]
        )
        if shutil.which("pip-audit"):
            p_sc_exec = _run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "secret-and-diff-audit.py"),
                    "--repo",
                    str(repo),
                    "--allow-deps",
                    "--supply-chain-audit",
                ]
            )
            sc_exec = json.loads(p_sc_exec.stdout)
            assert sc_exec["supplyChainAudit"]["status"] == "executed"
            assert any(
                c.get("tool") == "pip-audit"
                for c in sc_exec["supplyChainAudit"]["checks"]
            )
        (repo / "requirements.txt").unlink()

        # Redaction-proof synthetic token negative test for L4 secret detection
        synthetic_tok = "ghp_" + ("A" * 36)
        (repo / "src" / "sync_demo" / "leak.py").write_text(
            f'TOKEN = "{synthetic_tok}"\n', encoding="utf-8"
        )
        p_l4 = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "secret-and-diff-audit.py"),
                "--repo",
                str(repo),
            ],
            expect_ok=False,
        )
        assert json.loads(p_l4.stdout)["passed"] is False
    return (
        "sync-manifest hygiene, non-silent supply-chain status & L4 leak test verified"
    )


def suite_sync_bundle_apply_rollback() -> str:
    with tempfile.TemporaryDirectory(prefix="st-bundle-") as tmp:
        src = Path(tmp) / "src-repo"
        dst = Path(tmp) / "dst-repo"
        bundle_dir = Path(tmp) / "bundle"
        _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "scaffold-greenfield.py"),
                "--dest",
                str(src),
                "--name",
                "Bundle Sync App",
                "--profile",
                "python",
                "--init-git",
            ]
        )
        # Add two tracked files to test rename + delete cleanly
        (src / "docs_old.txt").write_text("rename me\n", encoding="utf-8")
        (src / "obsolete.txt").write_text("delete me\n", encoding="utf-8")
        _run(["git", "-C", str(src), "add", "docs_old.txt", "obsolete.txt"])
        _run(["git", "-C", str(src), "commit", "-m", "chore: add fixtures"])
        _run(["git", "clone", str(src), str(dst)])
        _run(["git", "-C", str(dst), "config", "user.name", "Mirror"])
        _run(["git", "-C", str(dst), "config", "user.email", "mirror@local"])

        # Mutate src: modify, add, rename, delete (staged/unstaged working tree vs HEAD)
        (src / "README.md").write_text("# Updated Bundle Sync App\n", encoding="utf-8")
        (src / "added.txt").write_text("new file content\n", encoding="utf-8")
        _run(["git", "-C", str(src), "mv", "docs_old.txt", "docs_new.txt"])
        _run(["git", "-C", str(src), "rm", "obsolete.txt"])

        p_bnd = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "sync-manifest.py"),
                "bundle",
                "--repo",
                str(src),
                "--from-git",
                "--out-dir",
                str(bundle_dir),
            ]
        )
        assert json.loads(p_bnd.stdout)["passed"] is True

        # Negative 1: HEAD != baseCommit conflict lock rejects apply
        (dst / "conflict.txt").write_text("diverged\n", encoding="utf-8")
        _run(["git", "-C", str(dst), "add", "conflict.txt"])
        _run(["git", "-C", str(dst), "commit", "-m", "chore: diverge head"])
        p_lock = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "sync-manifest.py"),
                "apply",
                "--repo",
                str(dst),
                "--bundle-dir",
                str(bundle_dir),
            ],
            expect_ok=False,
        )
        assert json.loads(p_lock.stdout)["passed"] is False
        _run(["git", "-C", str(dst), "reset", "--hard", "HEAD~1"])

        # Negative 2: Tampered manifest SHA-256 triggers automatic rollback
        manifest_path = bundle_dir / "sync-manifest.json"
        orig_manifest = manifest_path.read_text(encoding="utf-8")
        tampered = json.loads(orig_manifest)
        for item in tampered["files"]:
            if item["path"] == "README.md":
                item["sha256"] = "0" * 64
        manifest_path.write_text(
            json.dumps(tampered, indent=2) + "\n", encoding="utf-8"
        )
        p_rb = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "sync-manifest.py"),
                "apply",
                "--repo",
                str(dst),
                "--bundle-dir",
                str(bundle_dir),
            ],
            expect_ok=False,
        )
        assert json.loads(p_rb.stdout)["passed"] is False
        assert (dst / "obsolete.txt").is_file()
        assert not (dst / "added.txt").exists()

        # Positive: restore real manifest and apply cleanly (add/modify/rename/delete)
        manifest_path.write_text(orig_manifest, encoding="utf-8")
        p_ok = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "sync-manifest.py"),
                "apply",
                "--repo",
                str(dst),
                "--bundle-dir",
                str(bundle_dir),
            ]
        )
        assert json.loads(p_ok.stdout)["passed"] is True
        assert (dst / "added.txt").read_text(encoding="utf-8") == "new file content\n"
        assert (dst / "docs_new.txt").is_file() and not (dst / "docs_old.txt").exists()
        assert not (dst / "obsolete.txt").exists()
    return "sync-manifest bundle/apply (add/mod/rename/del), HEAD conflict lock & SHA-256 rollback verified"


def suite_bootstrap_probe() -> str:
    p = _run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "bootstrap.py"),
            "--profile",
            "fullstack-api",
            "--strict-tools",
        ]
    )
    assert "[Sandbox Ready v7.0]" in p.stdout
    json_blob = p.stdout.split("[Sandbox Ready v7.0]")[0].strip()
    data = json.loads(json_blob)
    assert data["profile"] == "fullstack-api"
    assert data["degradedTools"] == []
    assert "pipAudit" in data["runtime"]
    return f"bootstrap v7.0 probe verified (pipAudit={data['runtime']['pipAudit']})"


def suite_dotfile_sync_and_redaction_guard() -> str:
    # 1. Static zero-redaction guard across all _ai-ops scripts
    redacted_marker = "[" + "REDACTED_SECRET" + "]"
    for script in sorted(SCRIPTS_DIR.iterdir()):
        if not script.is_file() or script.suffix not in {".py", ".sh"}:
            continue
        text = script.read_text(encoding="utf-8")
        assert redacted_marker not in text, f"Found {redacted_marker} in {script.name}"
        if script.name != "self-test.py":
            m = DB_URI_CRED_RE.search(text)
            assert m is None, (
                f"Redaction-prone DB URI pattern in {script.name}: {m.group(0)}"
            )

    # 2. Dotfile manifest generate/verify + bundle/apply regression
    with tempfile.TemporaryDirectory(prefix="st-dot-") as tmp:
        src = Path(tmp) / "dot-src"
        dst = Path(tmp) / "dot-dst"
        manifest = Path(tmp) / "manifest.json"
        bundle_dir = Path(tmp) / "bundle"
        _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "scaffold-greenfield.py"),
                "--dest",
                str(src),
                "--name",
                "Dotfile Guard App",
                "--profile",
                "python",
                "--init-git",
            ]
        )
        dotfiles = [
            ".ai-ops.json",
            "./.env.example",
            ".gitignore",
            ".github/workflows/ci-gate.yml",
        ]
        p_gen = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "sync-manifest.py"),
                "generate",
                "--repo",
                str(src),
                "--out",
                str(manifest),
                "--files",
                *dotfiles,
            ]
        )
        gen_out = json.loads(p_gen.stdout)
        assert len(gen_out["files"]) == 4
        paths = {item["path"] for item in gen_out["files"]}
        assert paths == {
            ".ai-ops.json",
            ".env.example",
            ".gitignore",
            ".github/workflows/ci-gate.yml",
        }

        p_ver = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "sync-manifest.py"),
                "verify",
                "--repo",
                str(src),
                "--manifest",
                str(manifest),
            ]
        )
        assert json.loads(p_ver.stdout)["passed"] is True

        # Clone & test dotfile modify/add via bundle/apply
        _run(["git", "clone", str(src), str(dst)])
        _run(["git", "-C", str(dst), "config", "user.name", "Mirror"])
        _run(["git", "-C", str(dst), "config", "user.email", "mirror@local"])
        (src / ".env.example").write_text("APP_ENV=staging\n", encoding="utf-8")
        (src / ".new-dotfile").write_text("hello=dot\n", encoding="utf-8")
        _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "sync-manifest.py"),
                "bundle",
                "--repo",
                str(src),
                "--from-git",
                "--out-dir",
                str(bundle_dir),
            ]
        )
        p_app = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "sync-manifest.py"),
                "apply",
                "--repo",
                str(dst),
                "--bundle-dir",
                str(bundle_dir),
            ]
        )
        assert json.loads(p_app.stdout)["passed"] is True
        assert (dst / ".env.example").read_text(encoding="utf-8") == "APP_ENV=staging\n"
        assert (dst / ".new-dotfile").read_text(encoding="utf-8") == "hello=dot\n"

    return "dotfile generate/verify/bundle/apply & zero-redaction static guard verified"


def suite_register_project_and_coverage_config() -> str:
    with tempfile.TemporaryDirectory(prefix="st-reg-cov-") as tmp:
        # 1. register-project.py E2E (list / register / upsert / invalid-profile / invalid-url / unregister)
        reg_path = Path(tmp) / "PROJECTS.json"
        reg_path.write_text(
            json.dumps(
                {
                    "schemaVersion": 7,
                    "workspaceRoot": "/tmp/repos",
                    "projects": [],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        p_list0 = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "register-project.py"),
                "list",
                "--projects-file",
                str(reg_path),
            ]
        )
        assert json.loads(p_list0.stdout)["count"] == 0

        p_add = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "register-project.py"),
                "register",
                "--projects-file",
                str(reg_path),
                "--name",
                "demo-service",
                "--repo-url",
                "https://github.com/example/demo-service.git",
                "--profile",
                "fullstack-api",
                "--visibility",
                "private",
                "--notes",
                "Initial registration",
            ]
        )
        assert json.loads(p_add.stdout)["action"] == "created"

        p_upd = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "register-project.py"),
                "register",
                "--projects-file",
                str(reg_path),
                "--name",
                "demo-service",
                "--repo-url",
                "https://github.com/example/demo-service.git",
                "--profile",
                "python",
            ]
        )
        upd_out = json.loads(p_upd.stdout)
        assert upd_out["action"] == "updated"
        assert upd_out["profile"] == "python"

        _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "register-project.py"),
                "register",
                "--projects-file",
                str(reg_path),
                "--name",
                "bad-prof",
                "--repo-url",
                "https://github.com/example/bad.git",
                "--profile",
                "nonexistent-profile",
            ],
            expect_ok=False,
        )

        _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "register-project.py"),
                "register",
                "--projects-file",
                str(reg_path),
                "--name",
                "bad-url",
                "--repo-url",
                "http://insecure.example/repo.git",
                "--profile",
                "python",
            ],
            expect_ok=False,
        )

        p_del = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "register-project.py"),
                "unregister",
                "--projects-file",
                str(reg_path),
                "--name",
                "demo-service",
            ]
        )
        assert json.loads(p_del.stdout)["removed"] == 1
        _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "register-project.py"),
                "unregister",
                "--projects-file",
                str(reg_path),
                "--name",
                "demo-service",
            ],
            expect_ok=False,
        )
        assert json.loads(reg_path.read_text(encoding="utf-8"))["projects"] == []

        # 2. run-gates.py config-driven Python coverageThreshold E2E
        cov_repo = Path(tmp) / "cov-py"
        _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "scaffold-greenfield.py"),
                "--dest",
                str(cov_repo),
                "--name",
                "Coverage Config App",
                "--profile",
                "python",
                "--init-git",
            ]
        )
        extra_mod = cov_repo / "src" / "coverage_config_app" / "extra.py"
        extra_mod.write_text(
            "def untouched(x: int) -> int:\n"
            "    a = x + 1\n"
            "    b = a * 2\n"
            "    c = b - 3\n"
            "    return c\n",
            encoding="utf-8",
        )
        cfg_path = cov_repo / ".ai-ops.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["coverageThreshold"] = 99
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

        p_cov_fail = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "run-gates.py"),
                "--repo",
                str(cov_repo),
            ],
            expect_ok=False,
        )
        assert json.loads(p_cov_fail.stdout)["passed"] is False

        cfg["coverageThreshold"] = 50
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        p_cov_pass = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "run-gates.py"),
                "--repo",
                str(cov_repo),
                "--allow-governance",
            ]
        )
        assert json.loads(p_cov_pass.stdout)["passed"] is True

    return (
        "register-project.py CRUD & config-driven Python coverageThreshold E2E verified"
    )


def suite_termux_tunnel_e2e() -> str:
    tunnel_sh = str(SCRIPTS_DIR / "termux-tunnel.sh")
    with tempfile.TemporaryDirectory(prefix="st-tunnel-") as tmp:
        mock_cf = Path(tmp) / "cloudflared"
        mock_cf.write_text(
            "#!/usr/bin/env bash\n"
            'if [[ "$1" == "--version" ]]; then echo \'cloudflared version 2026.1.0\'; exit 0; fi\n'
            'echo "MOCK_CF_ARGS: $* | ENV_TOKEN=${TUNNEL_TOKEN:-}"\n',
            encoding="utf-8",
        )
        mock_cf.chmod(0o755)
        base_env = {
            **os.environ,
            "CLOUDFLARED_BIN": str(mock_cf),
            "TUNNEL_LOG_DIR": str(Path(tmp) / "logs"),
            "GEMBRIDGE_PORT": "8765",
        }

        # 1. doctor check
        p_doc = _run(["bash", tunnel_sh, "doctor"], env=base_env)
        doc = json.loads(p_doc.stdout)
        assert (
            doc["passed"] is True
            and doc["mode"] == "quick"
            and doc["protocol"] == "http2"
        )

        # 2. quick mode dry-run & --once execution
        p_dry = _run(["bash", tunnel_sh, "start", "--dry-run"], env=base_env)
        dry = json.loads(p_dry.stdout)
        assert dry["dryRun"] is True and dry["mode"] == "quick"
        assert "--protocol http2 --url http://127.0.0.1:8765" in dry["cmd"]

        p_once = _run(["bash", tunnel_sh, "start", "--once"], env=base_env)
        assert (
            "MOCK_CF_ARGS: tunnel --no-autoupdate --protocol http2 --url http://127.0.0.1:8765"
            in p_once.stdout
        )

        # 3. named token file mode (never exposes token in dry-run)
        tok_file = Path(tmp) / "cf-token"
        tok_file.write_text("dummy-test-token-value\n", encoding="utf-8")
        named_env = {**base_env, "CF_TOKEN_FILE": str(tok_file)}
        p_named_dry = _run(["bash", tunnel_sh, "start", "--dry-run"], env=named_env)
        named_dry = json.loads(p_named_dry.stdout)
        assert (
            named_dry["mode"] == "named"
            and "dummy-test-token-value" not in named_dry["cmd"]
        )

        p_named_once = _run(["bash", tunnel_sh, "start", "--once"], env=named_env)
        assert "--token" not in p_named_once.stdout
        assert "ENV_TOKEN=dummy-test-token-value" in p_named_once.stdout

        # 4. negative tests: invalid port, invalid protocol, missing binary
        _run(
            ["bash", tunnel_sh, "start", "--dry-run"],
            env={**base_env, "GEMBRIDGE_PORT": "80"},
            expect_ok=False,
        )
        _run(
            ["bash", tunnel_sh, "start", "--dry-run"],
            env={**base_env, "CF_PROTOCOL": "ftp"},
            expect_ok=False,
        )
        _run(
            ["bash", tunnel_sh, "start", "--dry-run"],
            env={**base_env, "CLOUDFLARED_BIN": "/nonexistent/cf"},
            expect_ok=False,
        )

    return (
        "termux-tunnel.sh doctor, quick/named HTTP/2 modes & negative guards verified"
    )


def suite_v7_hardening_guards() -> str:
    with tempfile.TemporaryDirectory(prefix="st-v7-") as tmp:
        root = Path(tmp)
        # 1. boundary-check.py catches multi-line TS import & fails on empty scan
        b_repo = root / "b-repo"
        (b_repo / "src" / "core").mkdir(parents=True)
        (b_repo / "src" / "app").mkdir(parents=True)
        (b_repo / "src" / "core" / "bad.ts").write_text(
            'import {\n  secretApp\n} from "../app/main";\nexport const x = secretApp;\n',
            encoding="utf-8",
        )
        p_b = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "boundary-check.py"),
                "--repo",
                str(b_repo),
            ],
            expect_ok=False,
        )
        b_res = json.loads(p_b.stdout)
        assert b_res["passed"] is False and len(b_res["violations"]) >= 1

        empty_repo = root / "empty-repo"
        (empty_repo / "src" / "services").mkdir(parents=True)
        (empty_repo / "src" / "services" / "unmapped.ts").write_text(
            "export const ok = 1;\n", encoding="utf-8"
        )
        p_empty = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "boundary-check.py"),
                "--repo",
                str(empty_repo),
            ],
            expect_ok=False,
        )
        assert json.loads(p_empty.stdout)["emptyScanError"] is True

        # 2. secret-and-diff-audit.py: security sink not waivable by inline ignore + protected_file_edit is blocking error
        s_repo = root / "s-repo"
        s_repo.mkdir()
        _run(["git", "-C", str(s_repo), "init", "-q"])
        _run(["git", "-C", str(s_repo), "config", "user.email", "t@t.local"])
        _run(["git", "-C", str(s_repo), "config", "user.name", "T"])
        (s_repo / "app.ts").write_text("export const ok = 1;\n", encoding="utf-8")
        _run(["git", "-C", str(s_repo), "add", "."])
        _run(["git", "-C", str(s_repo), "commit", "-q", "-m", "init"])

        (s_repo / "app.ts").write_text(
            "export const bad = "
            + "ev"
            + "al('1+1'); // ai-ops-audit-ignore: try-bypass\n",
            encoding="utf-8",
        )
        p_sink = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "secret-and-diff-audit.py"),
                "--repo",
                str(s_repo),
            ],
            expect_ok=False,
        )
        sink_rules = {e["rule"] for e in json.loads(p_sink.stdout)["errors"]}
        assert "security:dangerous_js_eval" in sink_rules

        # 3. sync-manifest.py rejects empty patchSha256
        bad_bundle = root / "bad-bundle"
        bad_bundle.mkdir()
        (bad_bundle / "sync.patch").write_text("", encoding="utf-8")
        (bad_bundle / "sync-manifest.json").write_text(
            json.dumps({"baseCommit": "", "patchSha256": "", "files": []}),
            encoding="utf-8",
        )
        p_sm = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "sync-manifest.py"),
                "apply",
                "--repo",
                str(s_repo),
                "--bundle-dir",
                str(bad_bundle),
                "--dry-run",
            ],
            expect_ok=False,
        )
        assert json.loads(p_sm.stdout)["passed"] is False

    return "v7.0 multi-line boundary, non-waivable security sink, empty-scan & sync-manifest guards verified"


def suite_v71_cgao_and_visual_guards() -> str:
    """Verify v7.1 CGAO pack-ops coverage, Go/Rust redlines, target/ hygiene, and visual-smoke Chromium resolution."""
    import importlib.util

    with tempfile.TemporaryDirectory(prefix="ai-ops-v71-") as td:
        tmp_root = Path(td)
        ops_root = SCRIPTS_DIR.parent

        # 1. pack-ops includes AGENT_ORCHESTRATION.md
        bundle_out = tmp_root / "ops-bundle-v71.json"
        unpack_out = tmp_root / "ops-unpacked-v71"
        _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "pack-ops.py"),
                "pack",
                "--ops-dir",
                str(ops_root),
                "--out",
                str(bundle_out),
            ],
            cwd=tmp_root,
        )
        _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "pack-ops.py"),
                "unpack",
                "--bundle",
                str(bundle_out),
                "--dest",
                str(unpack_out),
            ],
            cwd=tmp_root,
        )
        assert (unpack_out / "AGENT_ORCHESTRATION.md").is_file(), (
            "AGENT_ORCHESTRATION.md missing from pack-ops bundle"
        )

        # 2. secret-and-diff-audit blocks Go/Rust lockfiles and lint suppressions
        repo = tmp_root / "v71-guard-repo"
        repo.mkdir()
        _run(["git", "init", "-q"], cwd=repo)
        _run(["git", "config", "user.email", "test@example.com"], cwd=repo)
        _run(["git", "config", "user.name", "Test"], cwd=repo)
        (repo / "go.sum").write_text("example.com/a v1.0.0 h1:abc=\n", encoding="utf-8")
        (repo / "Cargo.lock").write_text("version = 3\n", encoding="utf-8")
        (repo / "main.go").write_text("package main\nfunc f() {}\n", encoding="utf-8")
        (repo / "lib.rs").write_text("pub fn f() {}\n", encoding="utf-8")
        _run(["git", "add", "."], cwd=repo)
        _run(["git", "commit", "-q", "-m", "init"], cwd=repo)

        go_sup = "/" + "/nolint:errcheck"
        rs_sup = "#" + "[allow(dead_code)]"
        (repo / "go.sum").write_text("example.com/a v1.0.1 h1:def=\n", encoding="utf-8")
        (repo / "Cargo.lock").write_text("version = 4\n", encoding="utf-8")
        (repo / "main.go").write_text(
            f"package main\nfunc f() {{}} {go_sup}\n", encoding="utf-8"
        )
        (repo / "lib.rs").write_text(f"{rs_sup}\npub fn f() {{}}\n", encoding="utf-8")
        audit_proc = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "secret-and-diff-audit.py"),
                "--repo",
                str(repo),
            ],
            cwd=tmp_root,
            expect_ok=False,
        )
        audit_data = json.loads(audit_proc.stdout)
        err_rules = {item.get("rule") for item in audit_data.get("errors", [])}
        err_files = {item.get("file") for item in audit_data.get("errors", [])}
        assert "protected_file_edit" in err_rules, (
            f"Missing protected_file_edit: {err_rules}"
        )
        assert "go.sum" in err_files and "Cargo.lock" in err_files, (
            f"Missing lockfiles: {err_files}"
        )
        assert "redline:go_suppression" in err_rules, (
            f"Missing go_suppression: {err_rules}"
        )
        assert "redline:rust_suppression" in err_rules, (
            f"Missing rust_suppression: {err_rules}"
        )

        # 3. sync-manifest hygiene flags target/
        (repo / "target").mkdir()
        hyg_proc = _run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "sync-manifest.py"),
                "hygiene",
                "--root",
                str(repo),
            ],
            cwd=tmp_root,
            expect_ok=False,
        )
        hyg_data = json.loads(hyg_proc.stdout)
        assert any(f.get("path") == "target" for f in hyg_data.get("findings", [])), (
            f"target/ not flagged: {hyg_data}"
        )

        # 4. visual-smoke find_chromium prefers google-chrome over chromium and surfaces stderr on early exit
        spec = importlib.util.spec_from_file_location(
            "visual_smoke_mod", SCRIPTS_DIR / "visual-smoke.py"
        )
        assert spec is not None and spec.loader is not None
        vs_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(vs_mod)
        orig_which = vs_mod.shutil.which
        orig_env = os.environ.pop("CHROMIUM_BIN", None)
        try:
            vs_mod.shutil.which = lambda name: (
                f"/mock/bin/{name}" if name in ("google-chrome", "chromium") else None
            )
            chosen = vs_mod.find_chromium()
            assert chosen == "/mock/bin/google-chrome", (
                f"Expected google-chrome first, got {chosen}"
            )
        finally:
            vs_mod.shutil.which = orig_which
            if orig_env is not None:
                os.environ["CHROMIUM_BIN"] = orig_env

        stderr_log = tmp_root / "fake-chrome.stderr"
        stderr_log.write_text("FATAL:mock_sandbox_boom\n", encoding="utf-8")
        dead_proc = subprocess.Popen([sys.executable, "-c", "import sys; sys.exit(42)"])
        dead_proc.wait()
        try:
            vs_mod.wait_for_cdp_ws(
                9222, timeout_sec=1.0, proc=dead_proc, stderr_path=stderr_log
            )
            raise AssertionError(
                "Expected wait_for_cdp_ws to raise RuntimeError on exited proc"
            )
        except RuntimeError as exc:
            assert "mock_sandbox_boom" in str(exc), f"stderr not surfaced: {exc}"

    return "v7.1 CGAO pack-ops + Go/Rust redlines + target/ hygiene + Chromium CI resolution OK"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Meta-CI self-test & regression harness for _ai-ops (v7.0)."
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Run fast static + unit/negative suites only.",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write JSON self-test report.",
    )
    args = parser.parse_args()

    plan: list[tuple[str, Callable[[], str]]] = [
        ("static", suite_static),
        ("slug_and_db_guards", suite_slug_and_db_guards),
        ("go_rust_boundaries", suite_go_rust_boundaries),
        ("bootstrap_probe", suite_bootstrap_probe),
        ("dotfile_sync_and_redaction_guard", suite_dotfile_sync_and_redaction_guard),
        ("termux_tunnel_e2e", suite_termux_tunnel_e2e),
        ("v7_hardening_guards", suite_v7_hardening_guards),
        ("v71_cgao_and_visual_guards", suite_v71_cgao_and_visual_guards),
    ]
    if not args.quick:
        plan.extend(
            [
                (
                    "register_project_and_coverage_config",
                    suite_register_project_and_coverage_config,
                ),
                ("visual_baseline_e2e", suite_visual_baseline_e2e),
                ("profiles_and_db_e2e", suite_profiles_and_db_e2e),
                ("sync_manifest_and_l4", suite_sync_manifest_and_l4),
                ("sync_bundle_apply_rollback", suite_sync_bundle_apply_rollback),
            ]
        )

    t0 = time.monotonic()
    results: list[dict[str, Any]] = []
    all_ok = True
    for name, fn in plan:
        s0 = time.monotonic()
        try:
            detail = fn()
            results.append(
                {
                    "suite": name,
                    "passed": True,
                    "durationSec": round(time.monotonic() - s0, 2),
                    "detail": detail,
                }
            )
        except (
            AssertionError,
            OSError,
            ValueError,
            KeyError,
            RuntimeError,
            subprocess.SubprocessError,
            json.JSONDecodeError,
        ) as exc:
            all_ok = False
            results.append(
                {
                    "suite": name,
                    "passed": False,
                    "durationSec": round(time.monotonic() - s0, 2),
                    "error": str(exc),
                }
            )

    report: dict[str, Any] = {
        "schemaVersion": 7,
        "mode": "quick" if args.quick else "full",
        "passed": all_ok,
        "totalDurationSec": round(time.monotonic() - t0, 2),
        "suites": results,
    }
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
