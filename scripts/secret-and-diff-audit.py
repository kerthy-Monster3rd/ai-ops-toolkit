#!/usr/bin/env python3
"""L4 Automated Secret, Redline, Dangerous-Sink, Supply-Chain & Anti-Cheat Auditor (v6.3).

Scans either a repo's git diff (default) or explicit file paths for:
  - Forbidden files (.env, private keys, certs)
  - Hardcoded secrets/tokens/Bearer/JWT/Slack/DB URI/private key headers + high-entropy secrets
  - Type/lint suppressions & explicit TS `any` escapes (source code files)
  - Dangerous DOM/code/shell sinks (innerHTML, dangerouslySetInnerHTML, eval, shell=True, pickle.loads)
  - Anti-cheat checks: skipped/deleted test assertions, bare `except:`, silent `except Exception: pass`,
    lowered coverage thresholds (`--cov-fail-under`), and unauthorized `.ai-ops.json` edits
  - Supply-chain defense: suspicious npm lifecycle install hooks (`curl`/`wget`/`bash -c`),
    unpinned wildcard dependency versions (`*`/`latest`), and non-silent `--supply-chain-audit`
  - Unapproved edits to dependency manifests (unless --allow-deps) or protected CI/governance files
  - Supports `.ai-ops-ignore` glob exclusions and inline `ai-ops-audit-ignore: <reason>` (never waives secrets)
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

FORBIDDEN_FILE_PATTERNS = [
    re.compile(r"(^|/)\.env(\..+)?$"),
    re.compile(r"\.(pem|key|p12|pfx|jks)$", re.IGNORECASE),
    re.compile(r"(^|/)id_(rsa|ed25519)$"),
]
ALLOWED_ENV_TEMPLATES = re.compile(r"\.env\.(example|sample|template)$")

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private_key_header", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    (
        "github_token",
        re.compile(r"\b(ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,})\b"),
    ),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("openai_sk_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{24,}\b")),
    ("stripe_live_key", re.compile(r"\bsk_live_[0-9a-zA-Z]{24,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{16,}\b")),
    (
        "database_uri_credentials",
        re.compile(
            r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^/\s:@]+:[^/\s@]{6,}@[^\s]+"
        ),
    ),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{24,}\b")),
    (
        "jwt_token",
        re.compile(
            r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"
        ),
    ),
]

HIGH_ENTROPY_ASSIGN_RE = re.compile(
    r"""(?i)\b(?:(?:[a-z0-9_]*_)?(?:api_?key|secret(?:_?key)?|access_?token|auth_?token|private_?key|password))\b\s*[:=]\s*["']([A-Za-z0-9+/=_-]{32,})["']"""
)
PLACEHOLDER_SUBSTRINGS = (
    "example",
    "placeholder",
    "changeme",
    "your_",
    "replace_me",
    "dummy",
    "test_only",
    "xxxx",
)
HEX_ONLY_RE = re.compile(r"^[0-9a-fA-F]{32,128}$")

INLINE_IGNORE_RE = re.compile(r"(?:#|//)\s*ai-ops-audit-ignore:\s*\S+")

CODE_EXTENSIONS = {
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".py",
    ".sh",
    ".go",
    ".rs",
}

WEB_CODE_EXTENSIONS = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".html"}
PY_CODE_EXTENSIONS = {".py"}

REDLINE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ts_suppression", re.compile(r"@ts-(ignore|expect-error|nocheck)\b")),
    (
        "lint_suppression",
        re.compile(r"\b(biome-ignore|eslint-disable|oxlint-disable)\b"),
    ),
    ("py_suppression", re.compile(r"#\s*(type:\s*ignore|noqa)\b")),
    ("ts_explicit_any", re.compile(r"(:\s*any\b|\bas\s+any\b|<any>)")),
    (
        "skipped_test",
        re.compile(r"\b(it|test|describe)\.skip\s*\(|@pytest\.mark\.skip\b"),
    ),
]

WEB_SINK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "dangerous_dom_sink",
        re.compile(
            r"\b(innerHTML|outerHTML|insertAdjacentHTML|dangerouslySetInnerHTML)\b|document\.write\s*\("
        ),
    ),
    ("dangerous_js_eval", re.compile(r"\beval\s*\(|\bnew\s+Function\s*\(")),
]

PY_SINK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "dangerous_py_call",
        re.compile(r"\b(eval|exec)\s*\(|\bshell\s*=\s*True\b|\bpickle\.loads\s*\("),
    ),
    ("bare_except", re.compile(r"^\s*except\s*:")),
    ("silent_except_pass", re.compile(r"^\s*except\b[^:]*:\s*pass\b")),
]

SUSPICIOUS_NPM_LIFECYCLE_RE = re.compile(
    r'"(?:pre|post)?install"\s*:\s*"[^"]*(?:\bcurl\b|\bwget\b|\bbash\s+-c\b|\bsh\s+-c\b|\bpowershell\b|\beval\b|\bnc\s+)[^"]*"',
    re.IGNORECASE,
)
NPM_WILDCARD_DEP_RE = re.compile(r'"[^"]+"\s*:\s*"(\*|latest)"')
PY_WILDCARD_DEP_RE = re.compile(r"^[A-Za-z0-9_.-]+\s*==\s*\*")

PROTECTED_PATH_PATTERNS = [
    re.compile(r"(^|/)(package-lock\.json|pnpm-lock\.yaml|yarn\.lock|uv\.lock)$"),
    re.compile(r"(^|/)\.github/workflows/"),
    re.compile(r"(^|/)(GEMINI|AGENTS|CONTRACTS)\.md$"),
    re.compile(r"(^|/)\.ai-ops\.json$"),
]

DEP_MANIFEST_PATTERNS = [
    re.compile(r"(^|/)package\.json$"),
    re.compile(r"(^|/)pyproject\.toml$"),
    re.compile(r"(^|/)requirements.*\.txt$"),
    re.compile(r"(^|/)Cargo\.toml$"),
    re.compile(r"(^|/)go\.mod$"),
]

TEST_FILE_RE = re.compile(r"(\.test\.|\.spec\.|(^|/)tests?/|test_[^/]+\.py$)")
ASSERT_LINE_RE = re.compile(r"\b(expect\s*\(|assert\b|assertEqual|assertRaises)")
COV_THRESHOLD_RE = re.compile(r"--cov-fail-under[=\s]+(\d+)")


def shannon_entropy(value: str) -> float:
    if not value:
        return 0.0
    counts: dict[str, int] = {}
    for ch in value:
        counts[ch] = counts.get(ch, 0) + 1
    length = len(value)
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


def load_ignore_patterns(repo: Path | None) -> list[str]:
    if repo is None:
        return []
    ignore_file = repo / ".ai-ops-ignore"
    if not ignore_file.is_file():
        return []
    patterns: list[str] = []
    for raw in ignore_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        patterns.append(line)
    return patterns


def is_ignored_path(rel_path: str, ignore_patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(rel_path, pat) for pat in ignore_patterns)


def is_forbidden_file(path: str) -> bool:
    if ALLOWED_ENV_TEMPLATES.search(path):
        return False
    return any(p.search(path) for p in FORBIDDEN_FILE_PATTERNS)


def is_protected_file(path: str) -> bool:
    return any(p.search(path) for p in PROTECTED_PATH_PATTERNS)


def is_dep_manifest(path: str) -> bool:
    return any(p.search(path) for p in DEP_MANIFEST_PATTERNS)


def _has_high_entropy_secret(line: str) -> bool:
    for m in HIGH_ENTROPY_ASSIGN_RE.finditer(line):
        candidate = m.group(1)
        lower = candidate.lower()
        if any(ph in lower for ph in PLACEHOLDER_SUBSTRINGS):
            continue
        if HEX_ONLY_RE.match(candidate) and len(candidate) in (32, 40, 64):
            continue
        if shannon_entropy(candidate) >= 4.2:
            return True
    return False


def _scan_added_line(
    file_path: str,
    line_no: int,
    line: str,
    errors: list[dict[str, str]],
    warnings: list[dict[str, str]] | None = None,
    ignore_patterns: list[str] | None = None,
) -> None:
    loc = f"{file_path}:{line_no}" if line_no else file_path
    rule_prefix = "sec" + "ret"
    for rule, pat in SECRET_PATTERNS:
        if pat.search(line):
            errors.append(
                {
                    "rule": f"{rule_prefix}:{rule}",
                    "file": loc,
                    "detail": "Potential credential detected",
                }
            )
    if _has_high_entropy_secret(line):
        errors.append(
            {
                "rule": f"{rule_prefix}:high_entropy",
                "file": loc,
                "detail": "High-entropy credential assignment detected",
            }
        )

    if file_path.endswith("secret-and-diff-audit.py"):
        return
    if ignore_patterns and is_ignored_path(file_path, ignore_patterns):
        return
    if INLINE_IGNORE_RE.search(line):
        return

    base_name = Path(file_path).name.lower()
    if base_name == "package.json":
        if SUSPICIOUS_NPM_LIFECYCLE_RE.search(line):
            errors.append(
                {
                    "rule": "supply_chain:suspicious_install_script",
                    "file": loc,
                    "detail": line.strip()[:120],
                }
            )
        if warnings is not None and NPM_WILDCARD_DEP_RE.search(line):
            warnings.append(
                {
                    "rule": "supply_chain:wildcard_dependency",
                    "file": loc,
                    "detail": line.strip()[:120],
                }
            )
    elif (
        base_name.startswith("requirements")
        and base_name.endswith(".txt")
        and warnings is not None
        and PY_WILDCARD_DEP_RE.search(line.strip())
    ):
        warnings.append(
            {
                "rule": "supply_chain:wildcard_dependency",
                "file": loc,
                "detail": line.strip()[:120],
            }
        )

    suffix = Path(file_path).suffix.lower()
    if suffix in CODE_EXTENSIONS:
        for rule, pat in REDLINE_PATTERNS:
            if pat.search(line):
                errors.append(
                    {
                        "rule": f"redline:{rule}",
                        "file": loc,
                        "detail": line.strip()[:120],
                    }
                )
    if suffix in WEB_CODE_EXTENSIONS:
        for rule, pat in WEB_SINK_PATTERNS:
            if pat.search(line):
                errors.append(
                    {
                        "rule": f"security:{rule}",
                        "file": loc,
                        "detail": line.strip()[:120],
                    }
                )
    if suffix in PY_CODE_EXTENSIONS:
        for rule, pat in PY_SINK_PATTERNS:
            if pat.search(line):
                errors.append(
                    {
                        "rule": f"security:{rule}",
                        "file": loc,
                        "detail": line.strip()[:120],
                    }
                )


def _has_python_declared_deps(repo: Path) -> bool:
    req = repo / "requirements.txt"
    if req.is_file():
        for line in req.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                return True
    pyproject = repo / "pyproject.toml"
    if pyproject.is_file():
        text = pyproject.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"(?ms)^dependencies\s*=\s*\[(.*?)\]", text)
        if m and m.group(1).strip():
            return True
    return False


def run_supply_chain_audit(
    repo: Path, warnings: list[dict[str, str]]
) -> dict[str, Any]:
    """External lockfile vulnerability audit with explicit missing-tool visibility."""
    checks: list[dict[str, Any]] = []
    has_npm_lock = (repo / "package-lock.json").is_file()
    has_py_deps = _has_python_declared_deps(repo)

    if has_npm_lock:
        if shutil.which("npm"):
            try:
                proc = subprocess.run(
                    ["npm", "audit", "--json", "--audit-level=high"],
                    cwd=str(repo),
                    capture_output=True,
                    text=True,
                    timeout=25,
                    check=False,
                )
                checks.append(
                    {
                        "tool": "npm audit",
                        "exitCode": proc.returncode,
                        "status": "passed"
                        if proc.returncode == 0
                        else "findings_or_offline",
                    }
                )
            except subprocess.TimeoutExpired:
                warnings.append(
                    {
                        "rule": "supply_chain:audit_timeout",
                        "file": "package-lock.json",
                        "detail": "npm audit timed out after 25s",
                    }
                )
                checks.append({"tool": "npm audit", "status": "timeout"})
        else:
            warnings.append(
                {
                    "rule": "supply_chain:audit_tool_missing",
                    "file": "package-lock.json",
                    "detail": "npm not installed in sandbox; npm audit skipped",
                }
            )
            checks.append({"tool": "npm audit", "status": "missing_tool"})

    if has_py_deps:
        if shutil.which("pip-audit"):
            py_cmd = (
                ["pip-audit", "-r", "requirements.txt", "--format", "json"]
                if (repo / "requirements.txt").is_file()
                else ["pip-audit", "--format", "json"]
            )
            try:
                proc = subprocess.run(
                    py_cmd,
                    cwd=str(repo),
                    capture_output=True,
                    text=True,
                    timeout=25,
                    check=False,
                )
                checks.append(
                    {
                        "tool": "pip-audit",
                        "exitCode": proc.returncode,
                        "status": "passed"
                        if proc.returncode == 0
                        else "findings_or_offline",
                    }
                )
            except subprocess.TimeoutExpired:
                warnings.append(
                    {
                        "rule": "supply_chain:audit_timeout",
                        "file": "requirements.txt/pyproject.toml",
                        "detail": "pip-audit timed out after 25s",
                    }
                )
                checks.append({"tool": "pip-audit", "status": "timeout"})
        else:
            warnings.append(
                {
                    "rule": "supply_chain:audit_tool_missing",
                    "file": "requirements.txt/pyproject.toml",
                    "detail": "pip-audit not installed in sandbox; Python vulnerability audit skipped",
                }
            )
            checks.append({"tool": "pip-audit", "status": "missing_tool"})

    executed = any("exitCode" in c for c in checks)
    if executed:
        status = "executed"
    elif any(c.get("status") == "timeout" for c in checks):
        status = "timeout"
    elif checks:
        status = "missing_tool"
    else:
        status = "skipped_no_dependencies"
    return {
        "executed": executed,
        "status": status,
        "checks": checks,
    }


def audit_git_diff(
    repo: Path, base_ref: str | None, allow_deps: bool
) -> dict[str, Any]:
    ignore_patterns = load_ignore_patterns(repo)
    cmd = ["git", "-C", str(repo), "diff", "--unified=0", base_ref or "HEAD"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    diff_text = proc.stdout

    untracked_proc = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "--others", "--exclude-standard"],
        capture_output=True,
        text=True,
        check=False,
    )
    untracked = [
        line.strip() for line in untracked_proc.stdout.splitlines() if line.strip()
    ]

    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    current_file = ""
    test_assert_added = 0
    test_assert_removed = 0
    cov_removed: list[int] = []
    cov_added: list[int] = []

    for path in untracked:
        if is_forbidden_file(path):
            errors.append(
                {
                    "rule": "forbidden_file",
                    "file": path,
                    "detail": "Untracked secret/env file",
                }
            )
        full = repo / path
        if full.is_file() and full.stat().st_size <= 512_000:
            try:
                content = full.read_text(encoding="utf-8", errors="ignore")
                for idx, line in enumerate(content.splitlines(), 1):
                    _scan_added_line(path, idx, line, errors, warnings, ignore_patterns)
            except (OSError, UnicodeDecodeError) as exc:
                warnings.append(
                    {"rule": "read_skipped", "file": path, "detail": str(exc)[:120]}
                )

    for raw_line in diff_text.splitlines():
        if raw_line.startswith("+++ b/"):
            current_file = raw_line[6:].strip()
            if is_forbidden_file(current_file):
                errors.append(
                    {
                        "rule": "forbidden_file",
                        "file": current_file,
                        "detail": "Forbidden file in diff",
                    }
                )
            if is_protected_file(current_file):
                warnings.append(
                    {
                        "rule": "protected_file_edit",
                        "file": current_file,
                        "detail": "Verify explicit approval",
                    }
                )
            if is_dep_manifest(current_file) and not allow_deps:
                warnings.append(
                    {
                        "rule": "dep_manifest_edit",
                        "file": current_file,
                        "detail": "Dependency manifest changed; verify approval or pass --allow-deps",
                    }
                )
            continue
        if raw_line.startswith("+") and not raw_line.startswith("+++"):
            added = raw_line[1:]
            _scan_added_line(current_file, 0, added, errors, warnings, ignore_patterns)
            if TEST_FILE_RE.search(current_file) and ASSERT_LINE_RE.search(added):
                test_assert_added += 1
            for m in COV_THRESHOLD_RE.finditer(added):
                cov_added.append(int(m.group(1)))
        elif raw_line.startswith("-") and not raw_line.startswith("---"):
            removed = raw_line[1:]
            if TEST_FILE_RE.search(current_file) and ASSERT_LINE_RE.search(removed):
                test_assert_removed += 1
            for m in COV_THRESHOLD_RE.finditer(removed):
                cov_removed.append(int(m.group(1)))

    if test_assert_removed > test_assert_added:
        warnings.append(
            {
                "rule": "net_assertion_reduction",
                "file": "<tests>",
                "detail": f"Removed {test_assert_removed} assertion line(s), added {test_assert_added}",
            }
        )
    if cov_removed and cov_added and min(cov_added) < max(cov_removed):
        errors.append(
            {
                "rule": "redline:coverage_threshold_lowered",
                "file": "<diff>",
                "detail": f"Coverage gate lowered from {max(cov_removed)}% to {min(cov_added)}%",
            }
        )

    return {
        "schemaVersion": 6,
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
    }


def audit_files(paths: list[Path], repo: Path | None = None) -> dict[str, Any]:
    ignore_patterns = load_ignore_patterns(repo)
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    for p in paths:
        rel = str(p)
        if is_forbidden_file(rel):
            errors.append(
                {"rule": "forbidden_file", "file": rel, "detail": "Forbidden file"}
            )
            continue
        if p.is_file() and p.stat().st_size <= 1_000_000:
            text = p.read_text(encoding="utf-8", errors="ignore")
            for idx, line in enumerate(text.splitlines(), 1):
                _scan_added_line(rel, idx, line, errors, warnings, ignore_patterns)
    return {
        "schemaVersion": 6,
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="L4 secret, redline, dangerous-sink, supply-chain, and anti-cheat diff auditor (v6.3)."
    )
    parser.add_argument(
        "--repo", type=Path, default=Path("."), help="Git repository root."
    )
    parser.add_argument(
        "--base", type=str, default=None, help="Optional git base ref (default: HEAD)."
    )
    parser.add_argument(
        "--files",
        nargs="*",
        type=Path,
        help="Explicit files to scan instead of git diff.",
    )
    parser.add_argument(
        "--allow-deps",
        action="store_true",
        help="Suppress dependency manifest edit warnings.",
    )
    parser.add_argument(
        "--strict-warnings",
        action="store_true",
        help="Fail exit code if warnings exist.",
    )
    parser.add_argument(
        "--supply-chain-audit",
        action="store_true",
        help="Invoke npm audit / pip-audit when lockfiles/deps are present (warns if tool missing).",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write JSON report.",
    )
    args = parser.parse_args()

    result = (
        audit_files(args.files, args.repo)
        if args.files
        else audit_git_diff(args.repo, args.base, args.allow_deps)
    )
    if args.supply_chain_audit:
        result["supplyChainAudit"] = run_supply_chain_audit(
            args.repo, result["warnings"]
        )
    if args.strict_warnings and result["warnings"]:
        result["passed"] = False

    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
