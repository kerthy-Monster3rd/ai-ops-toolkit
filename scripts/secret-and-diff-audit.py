#!/usr/bin/env python3
"""L4 Automated Secret, Redline, Dangerous-Sink, Supply-Chain & Anti-Cheat Auditor (v7.0).

Scans either a repo's git diff (default) or explicit file paths for:
  - Forbidden files (.env, private keys, certs) & escaping/forbidden symlinks
  - Hardcoded secrets/tokens/Bearer/JWT/Slack/DB URI/private key headers + high-entropy secrets
  - Type/lint suppressions & explicit TS `any` escapes (source code files)
  - Dangerous DOM/code/shell sinks (innerHTML, dangerouslySetInnerHTML, eval, shell=True, pickle.loads)
  - Anti-cheat checks: skipped/deleted test assertions (blocking error), bare `except:`, silent
    `except Exception: pass`, lowered or removed coverage thresholds (`--cov-fail-under`), and
    unauthorized protected CI/governance/manifest edits (blocking error unless explicitly allowed)
  - Supply-chain defense: suspicious npm lifecycle install hooks (`curl`/`wget`/`bash -c`/`node -e`),
    unpinned wildcard dependency versions (`*`/`latest`), and failing `--supply-chain-audit` on
    high/critical `npm audit` / `pip-audit` vulnerabilities
  - `.ai-ops-ignore` and inline `ai-ops-audit-ignore: <reason>` ONLY waive `redline:*` (never
    `secret:*`, `security:*`, or `supply_chain:*`)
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
SAFE_HASH_CONTEXT_RE = re.compile(
    r"(?i)\b(sha256|sha1|md5|integrity|digest|commit|checksum|etag)\b"
)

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
    ("go_suppression", re.compile(r"//\s*nolint\b")),
    ("rust_suppression", re.compile(r"#\[allow\(")),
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
    r'"(?:pre|post)?(?:install|prepare)"\s*:\s*"[^"]*(?:\bcurl\b|\bwget\b|\bbash\s+-c\b|\bsh\s+-c\b|\bnode\s+-e\b|\bpython3?\s+-c\b|\bpowershell\b|\beval\b|\bnc\s+)[^"]*"',
    re.IGNORECASE,
)
NPM_WILDCARD_DEP_RE = re.compile(r'"[^"]+"\s*:\s*"(\*|latest)"')
PY_WILDCARD_DEP_RE = re.compile(r"^[A-Za-z0-9_.-]+\s*==\s*\*")

PROTECTED_PATH_PATTERNS = [
    re.compile(
        r"(^|/)(package-lock\.json|pnpm-lock\.yaml|yarn\.lock|uv\.lock|go\.sum|Cargo\.lock)$"
    ),
    re.compile(r"(^|/)\.github/(workflows|actions)/"),
    re.compile(r"(^|/)\.agents/skills/"),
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


def load_extra_protected_patterns(repo: Path | None) -> list[str]:
    if repo is None:
        return []
    cfg_file = repo / ".ai-ops.json"
    if not cfg_file.is_file():
        return []
    try:
        data = json.loads(cfg_file.read_text(encoding="utf-8"))
        raw = data.get("protectedPaths", [])
        if isinstance(raw, list):
            return [str(p) for p in raw if isinstance(p, str) and p.strip()]
    except (OSError, json.JSONDecodeError):
        return []
    return []


def is_ignored_path(rel_path: str, ignore_patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(rel_path, pat) for pat in ignore_patterns)


def is_forbidden_file(path: str) -> bool:
    if ALLOWED_ENV_TEMPLATES.search(path):
        return False
    return any(p.search(path) for p in FORBIDDEN_FILE_PATTERNS)


def is_protected_file(path: str, extra_globs: list[str] | None = None) -> bool:
    if any(p.search(path) for p in PROTECTED_PATH_PATTERNS):
        return True
    return bool(extra_globs and any(fnmatch.fnmatch(path, g) for g in extra_globs))


def is_dep_manifest(path: str) -> bool:
    return any(p.search(path) for p in DEP_MANIFEST_PATTERNS)


def _is_self_script(file_path: str, repo: Path | None) -> bool:
    norm = file_path.replace("\\", "/").lstrip("./")
    if norm == "scripts/secret-and-diff-audit.py":
        return True
    if repo is not None:
        try:
            return (repo / norm).resolve() == Path(__file__).resolve()
        except OSError:
            return False
    return False


def _has_high_entropy_secret(line: str) -> bool:
    for m in HIGH_ENTROPY_ASSIGN_RE.finditer(line):
        candidate = m.group(1)
        lower = candidate.lower()
        if any(ph in lower for ph in PLACEHOLDER_SUBSTRINGS):
            continue
        if (
            HEX_ONLY_RE.match(candidate)
            and len(candidate) in (32, 40, 64)
            and SAFE_HASH_CONTEXT_RE.search(line)
        ):
            continue
        if shannon_entropy(candidate) >= 4.0:
            return True
    return False


def _check_symlink(repo: Path, rel_path: str, errors: list[dict[str, str]]) -> None:
    full = repo / rel_path
    if not full.is_symlink():
        return
    try:
        resolved = full.resolve()
        repo_root = repo.resolve()
        if not resolved.is_relative_to(repo_root):
            errors.append(
                {
                    "rule": "security:escaping_symlink",
                    "file": rel_path,
                    "detail": f"Symlink points outside repository root ({resolved})",
                }
            )
            return
        rel_target = resolved.relative_to(repo_root).as_posix()
        if is_forbidden_file(rel_target):
            errors.append(
                {
                    "rule": "forbidden_file",
                    "file": rel_path,
                    "detail": f"Symlink targets forbidden file: {rel_target}",
                }
            )
    except OSError as exc:
        errors.append(
            {
                "rule": "security:broken_symlink",
                "file": rel_path,
                "detail": str(exc)[:120],
            }
        )


def _scan_added_line(
    file_path: str,
    line_no: int,
    line: str,
    errors: list[dict[str, str]],
    warnings: list[dict[str, str]] | None = None,
    ignore_patterns: list[str] | None = None,
    repo: Path | None = None,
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

    if _is_self_script(file_path, repo):
        return

    # Supply-chain and security sinks are NEVER waivable via inline ignore or .ai-ops-ignore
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

    # Only redline:* (type/lint suppressions, any, skipped tests) may be waived with reason
    if ignore_patterns and is_ignored_path(file_path, ignore_patterns):
        return
    if INLINE_IGNORE_RE.search(line):
        return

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
    repo: Path,
    errors: list[dict[str, str]],
    warnings: list[dict[str, str]],
) -> dict[str, Any]:
    """External lockfile vulnerability audit that fails on high/critical CVEs."""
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
                if proc.returncode == 0:
                    checks.append(
                        {"tool": "npm audit", "exitCode": 0, "status": "passed"}
                    )
                else:
                    parsed: dict[str, Any] = {}
                    try:
                        parsed = json.loads(proc.stdout or "{}")
                    except json.JSONDecodeError:
                        parsed = {}
                    vulns = parsed.get("metadata", {}).get("vulnerabilities", {})
                    high_cnt = (
                        int(vulns.get("high", 0)) if isinstance(vulns, dict) else 0
                    )
                    crit_cnt = (
                        int(vulns.get("critical", 0)) if isinstance(vulns, dict) else 0
                    )
                    if high_cnt + crit_cnt > 0:
                        errors.append(
                            {
                                "rule": "supply_chain:npm_vulnerabilities",
                                "file": "package-lock.json",
                                "detail": f"npm audit found {crit_cnt} critical, {high_cnt} high vulnerabilities",
                            }
                        )
                        checks.append(
                            {
                                "tool": "npm audit",
                                "exitCode": proc.returncode,
                                "status": "vulnerable",
                                "critical": crit_cnt,
                                "high": high_cnt,
                            }
                        )
                    else:
                        warnings.append(
                            {
                                "rule": "supply_chain:audit_offline_or_error",
                                "file": "package-lock.json",
                                "detail": f"npm audit exited {proc.returncode} (offline or registry error)",
                            }
                        )
                        checks.append(
                            {
                                "tool": "npm audit",
                                "exitCode": proc.returncode,
                                "status": "offline_or_error",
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
                if proc.returncode == 0:
                    checks.append(
                        {"tool": "pip-audit", "exitCode": 0, "status": "passed"}
                    )
                else:
                    vuln_count = 0
                    try:
                        data = json.loads(proc.stdout or "{}")
                        deps = (
                            data.get("dependencies", [])
                            if isinstance(data, dict)
                            else []
                        )
                        for d in deps:
                            if isinstance(d, dict) and d.get("vulns"):
                                vuln_count += len(d["vulns"])
                    except json.JSONDecodeError:
                        vuln_count = 0
                    if vuln_count > 0:
                        errors.append(
                            {
                                "rule": "supply_chain:pip_vulnerabilities",
                                "file": "requirements.txt/pyproject.toml",
                                "detail": f"pip-audit found {vuln_count} vulnerability finding(s)",
                            }
                        )
                        checks.append(
                            {
                                "tool": "pip-audit",
                                "exitCode": proc.returncode,
                                "status": "vulnerable",
                                "vulnerabilities": vuln_count,
                            }
                        )
                    else:
                        warnings.append(
                            {
                                "rule": "supply_chain:audit_offline_or_error",
                                "file": "requirements.txt/pyproject.toml",
                                "detail": f"pip-audit exited {proc.returncode} (offline or index error)",
                            }
                        )
                        checks.append(
                            {
                                "tool": "pip-audit",
                                "exitCode": proc.returncode,
                                "status": "offline_or_error",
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
    if any(c.get("status") == "vulnerable" for c in checks):
        status = "vulnerable"
    elif executed:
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


def _check_path_guards(
    rel_path: str,
    allow_deps: bool,
    allow_governance: bool,
    extra_protected: list[str],
    errors: list[dict[str, str]],
    seen: set[str],
) -> None:
    if not rel_path or rel_path in seen:
        return
    seen.add(rel_path)
    if is_forbidden_file(rel_path):
        errors.append(
            {
                "rule": "forbidden_file",
                "file": rel_path,
                "detail": "Forbidden secret/env/key file",
            }
        )
    if is_protected_file(rel_path, extra_protected) and not allow_governance:
        errors.append(
            {
                "rule": "protected_file_edit",
                "file": rel_path,
                "detail": "Protected governance/CI/lockfile changed; pass --allow-governance if approved",
            }
        )
    if is_dep_manifest(rel_path) and not allow_deps:
        errors.append(
            {
                "rule": "dep_manifest_edit",
                "file": rel_path,
                "detail": "Dependency manifest changed; pass --allow-deps if approved",
            }
        )


def audit_git_diff(
    repo: Path,
    base_ref: str | None,
    allow_deps: bool,
    allow_governance: bool = False,
) -> dict[str, Any]:
    ignore_patterns = load_ignore_patterns(repo)
    extra_protected = load_extra_protected_patterns(repo)
    cmd = [
        "git",
        "-C",
        str(repo),
        "diff",
        "--no-renames",
        "--unified=0",
        base_ref or "HEAD",
    ]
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
    seen_paths: set[str] = set()
    current_file = ""
    test_assert_added = 0
    test_assert_removed = 0
    cov_removed: list[int] = []
    cov_added: list[int] = []

    for path in untracked:
        _check_path_guards(
            path, allow_deps, allow_governance, extra_protected, errors, seen_paths
        )
        _check_symlink(repo, path, errors)
        full = repo / path
        if full.is_file() and not full.is_symlink():
            size = full.stat().st_size
            if size > 512_000:
                warnings.append(
                    {
                        "rule": "file_too_large_skipped",
                        "file": path,
                        "detail": f"Untracked file ({size} bytes) exceeds 512 KB line-scan limit",
                    }
                )
            else:
                try:
                    content = full.read_text(encoding="utf-8", errors="ignore")
                    for idx, line in enumerate(content.splitlines(), 1):
                        _scan_added_line(
                            path, idx, line, errors, warnings, ignore_patterns, repo
                        )
                except (OSError, UnicodeDecodeError) as exc:
                    warnings.append(
                        {"rule": "read_skipped", "file": path, "detail": str(exc)[:120]}
                    )

    for raw_line in diff_text.splitlines():
        if raw_line.startswith("diff --git "):
            parts = raw_line.split(" ")
            if len(parts) >= 4 and parts[3].startswith("b/"):
                cand = parts[3][2:].strip()
                current_file = cand
                _check_symlink(repo, cand, errors)
            continue
        if raw_line.startswith("--- a/"):
            deleted_or_mod = raw_line[6:].strip()
            _check_path_guards(
                deleted_or_mod,
                allow_deps,
                allow_governance,
                extra_protected,
                errors,
                seen_paths,
            )
            continue
        if raw_line.startswith("+++ b/"):
            current_file = raw_line[6:].strip()
            _check_path_guards(
                current_file,
                allow_deps,
                allow_governance,
                extra_protected,
                errors,
                seen_paths,
            )
            continue
        if raw_line.startswith("rename to "):
            dest = raw_line[10:].strip()
            _check_path_guards(
                dest, allow_deps, allow_governance, extra_protected, errors, seen_paths
            )
            continue
        if raw_line.startswith("+") and not raw_line.startswith("+++"):
            added = raw_line[1:]
            _scan_added_line(
                current_file, 0, added, errors, warnings, ignore_patterns, repo
            )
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
        errors.append(
            {
                "rule": "redline:net_assertion_reduction",
                "file": "<tests>",
                "detail": f"Removed {test_assert_removed} assertion line(s), added {test_assert_added}",
            }
        )
    if cov_removed and (not cov_added or min(cov_added) < max(cov_removed)):
        detail = (
            f"Coverage gate removed (was {max(cov_removed)}%)"
            if not cov_added
            else f"Coverage gate lowered from {max(cov_removed)}% to {min(cov_added)}%"
        )
        errors.append(
            {
                "rule": "redline:coverage_threshold_lowered",
                "file": "<diff>",
                "detail": detail,
            }
        )

    return {
        "schemaVersion": 7,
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
        if p.is_file():
            size = p.stat().st_size
            if size > 1_000_000:
                warnings.append(
                    {
                        "rule": "file_too_large_skipped",
                        "file": rel,
                        "detail": f"File ({size} bytes) exceeds 1 MB line-scan limit",
                    }
                )
                continue
            text = p.read_text(encoding="utf-8", errors="ignore")
            for idx, line in enumerate(text.splitlines(), 1):
                _scan_added_line(
                    rel, idx, line, errors, warnings, ignore_patterns, repo
                )
    return {
        "schemaVersion": 7,
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="L4 secret, redline, dangerous-sink, supply-chain, and anti-cheat diff auditor (v7.0)."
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
        help="Allow dependency manifest edits without failing.",
    )
    parser.add_argument(
        "--allow-governance",
        action="store_true",
        help="Allow protected CI/governance/lockfile edits without failing.",
    )
    parser.add_argument(
        "--strict-warnings",
        action="store_true",
        help="Fail exit code if warnings exist.",
    )
    parser.add_argument(
        "--supply-chain-audit",
        action="store_true",
        help="Invoke npm audit / pip-audit when lockfiles/deps are present (fails on high/critical CVEs).",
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
        else audit_git_diff(
            args.repo, args.base, args.allow_deps, args.allow_governance
        )
    )
    if args.supply_chain_audit:
        result["supplyChainAudit"] = run_supply_chain_audit(
            args.repo, result["errors"], result["warnings"]
        )
        if result["errors"]:
            result["passed"] = False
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
