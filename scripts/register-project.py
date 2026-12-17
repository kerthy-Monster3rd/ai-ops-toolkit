#!/usr/bin/env python3
"""Commercial Project Registry Manager for `_ai-ops/PROJECTS.json` (v7.0).

Deterministically lists, registers/updates, and unregisters repositories in
`_ai-ops/PROJECTS.json` with strict profile/URL validation and atomic writes.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ALL_PROFILES = (
    "python",
    "web-ui",
    "ts-node",
    "fullstack-api",
    "monorepo-ts",
    "go",
    "rust",
)

PROFILE_DEFAULTS: dict[str, dict[str, str]] = {
    "python": {
        "runtime": "python >= 3.11",
        "sandboxInstall": "pip install -e .[dev]",
        "sandboxCheck": "ruff check . && ruff format --check . && pyright",
        "sandboxTest": "pytest --cov=src --cov-fail-under=70",
        "sandboxVisual": "",
        "visualAcceptance": "n/a",
    },
    "web-ui": {
        "runtime": "node / static",
        "sandboxInstall": "",
        "sandboxCheck": "",
        "sandboxTest": "",
        "sandboxVisual": "python3 ../_ai-ops/scripts/visual-smoke.py --dist dist --config visual-smoke.json",
        "visualAcceptance": "required (Desktop 1280x800 + Mobile 390x844, 0 console/page errors)",
    },
    "ts-node": {
        "runtime": "node >= 22.12.0",
        "sandboxInstall": "npm ci",
        "sandboxCheck": "npm run check",
        "sandboxTest": "npm test",
        "sandboxVisual": "",
        "visualAcceptance": "n/a",
    },
    "fullstack-api": {
        "runtime": "python >= 3.11 + node >= 22.12.0",
        "sandboxInstall": "pip install -e .[dev]",
        "sandboxCheck": "ruff check . && ruff format --check . && pyright",
        "sandboxTest": "pytest --cov=src --cov-fail-under=70",
        "sandboxVisual": "python3 ../_ai-ops/scripts/visual-smoke.py --dist dist --config visual-smoke.json",
        "visualAcceptance": "required (Desktop 1280x800 + Mobile 390x844, 0 console/page errors)",
    },
    "monorepo-ts": {
        "runtime": "node >= 22.12.0 + pnpm",
        "sandboxInstall": "pnpm install --frozen-lockfile",
        "sandboxCheck": "npm run check",
        "sandboxTest": "npm test",
        "sandboxVisual": "",
        "visualAcceptance": "optional",
    },
    "go": {
        "runtime": "go >= 1.22",
        "sandboxInstall": "go mod download",
        "sandboxCheck": "go vet ./...",
        "sandboxTest": "go test -race -cover ./...",
        "sandboxVisual": "",
        "visualAcceptance": "n/a",
    },
    "rust": {
        "runtime": "rust stable (edition 2021)",
        "sandboxInstall": "cargo fetch",
        "sandboxCheck": "cargo fmt --check && cargo clippy --all-targets -- -D warnings",
        "sandboxTest": "cargo test",
        "sandboxVisual": "",
        "visualAcceptance": "n/a",
    },
}

REPO_URL_RE = re.compile(r"^(https://[^\s/]+/[^\s]+|git@[^\s:]+:[^\s]+)$")


def load_registry(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"schemaVersion": 7, "projects": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"Invalid registry JSON root in {path}")
    projects = data.get("projects")
    if not isinstance(projects, list):
        data["projects"] = []
    return data


def save_registry(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    tmp_path.replace(path)


def cmd_list(projects_file: Path) -> int:
    reg = load_registry(projects_file)
    projects = [p for p in reg.get("projects", []) if isinstance(p, dict)]
    out = {
        "schemaVersion": reg.get("schemaVersion", 6),
        "passed": True,
        "count": len(projects),
        "projects": [
            {
                "name": p.get("name", ""),
                "profile": p.get("profile", ""),
                "visibility": p.get("visibility", ""),
                "defaultBranch": p.get("defaultBranch", ""),
                "repoUrl": p.get("repoUrl", ""),
            }
            for p in projects
        ],
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_register(args: argparse.Namespace) -> int:
    name = str(args.name).strip()
    repo_url = str(args.repo_url).strip()
    if not name or "/" in name or "\\" in name:
        print(
            json.dumps(
                {"passed": False, "error": f"Invalid project name: {name!r}"},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2
    if not REPO_URL_RE.match(repo_url):
        print(
            json.dumps(
                {
                    "passed": False,
                    "error": f"Invalid repo URL (must be https:// or git@): {repo_url!r}",
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2

    reg = load_registry(args.projects_file)
    projects: list[dict[str, Any]] = [
        p for p in reg.get("projects", []) if isinstance(p, dict)
    ]
    defaults = PROFILE_DEFAULTS[args.profile]
    entry: dict[str, Any] = {
        "name": name,
        "repoUrl": repo_url,
        "visibility": args.visibility,
        "defaultBranch": args.default_branch,
        "profile": args.profile,
        "runtime": args.runtime or defaults["runtime"],
        "sandboxInstall": defaults["sandboxInstall"],
        "sandboxCheck": defaults["sandboxCheck"],
        "sandboxTest": defaults["sandboxTest"],
        "sandboxVisual": defaults["sandboxVisual"],
        "visualAcceptance": defaults["visualAcceptance"],
        "governanceDoc": f"{name}/GEMINI.md",
        "notes": args.notes or f"Managed via _ai-ops v7.0 ({args.profile}).",
    }

    action = "created"
    for idx, existing in enumerate(projects):
        if existing.get("name") == name:
            projects[idx] = entry
            action = "updated"
            break
    else:
        projects.append(entry)

    reg["projects"] = projects
    save_registry(args.projects_file, reg)
    print(
        json.dumps(
            {
                "schemaVersion": reg.get("schemaVersion", 6),
                "passed": True,
                "action": action,
                "name": name,
                "profile": args.profile,
                "totalProjects": len(projects),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_unregister(projects_file: Path, name: str, ignore_missing: bool) -> int:
    reg = load_registry(projects_file)
    projects: list[dict[str, Any]] = [
        p for p in reg.get("projects", []) if isinstance(p, dict)
    ]
    kept = [p for p in projects if p.get("name") != name]
    removed = len(projects) - len(kept)
    if removed == 0 and not ignore_missing:
        print(
            json.dumps(
                {"passed": False, "error": f"Project not found: {name!r}"},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1
    reg["projects"] = kept
    save_registry(projects_file, reg)
    print(
        json.dumps(
            {
                "schemaVersion": reg.get("schemaVersion", 6),
                "passed": True,
                "removed": removed,
                "name": name,
                "totalProjects": len(kept),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Manage repository registrations in _ai-ops/PROJECTS.json (v7.0)."
    )
    default_file = Path(__file__).resolve().parent.parent / "PROJECTS.json"
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="List registered projects.")
    p_list.add_argument("--projects-file", type=Path, default=default_file)

    p_reg = sub.add_parser("register", help="Register or update a project entry.")
    p_reg.add_argument("--projects-file", type=Path, default=default_file)
    p_reg.add_argument("--name", type=str, required=True)
    p_reg.add_argument("--repo-url", type=str, required=True)
    p_reg.add_argument("--profile", type=str, required=True, choices=ALL_PROFILES)
    p_reg.add_argument(
        "--visibility", type=str, default="public", choices=("public", "private")
    )
    p_reg.add_argument("--default-branch", type=str, default="main")
    p_reg.add_argument("--runtime", type=str, default="")
    p_reg.add_argument("--notes", type=str, default="")

    p_unreg = sub.add_parser("unregister", help="Remove a project entry by name.")
    p_unreg.add_argument("--projects-file", type=Path, default=default_file)
    p_unreg.add_argument("--name", type=str, required=True)
    p_unreg.add_argument("--ignore-missing", action="store_true")

    args = parser.parse_args()
    if args.cmd == "list":
        return cmd_list(args.projects_file)
    if args.cmd == "register":
        return cmd_register(args)
    return cmd_unregister(args.projects_file, args.name, args.ignore_missing)


if __name__ == "__main__":
    sys.exit(main())
