#!/usr/bin/env python3
"""Universal Layered Architecture Boundary & Cycle Gate (v7.0).

Enforces one-way dependency rules (e.g. core -> domain -> adapters -> app)
and acyclicity across Python, JS/TS, Go, and Rust repositories using `.ai-ops.json`
layer definitions:
  - Python: stdlib `ast.parse` (exact Import / ImportFrom + relative import resolution,
    zero false positives from comments or string literals).
  - JS/TS: comment-stripped static & dynamic import / re-export parsing with
    `tsconfig.json` `baseUrl` / `paths` alias resolution.
  - Go: comment-stripped single & grouped `import` parsing with `go.mod` module stripping.
  - Rust: comment-stripped `use crate::/super::` (including braced groups) & `mod` parsing.
  - Graph cycle detection across repository modules (DFS cycle finder).
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any

DEFAULT_LAYERS = ["core", "domain", "adapters", "app"]
SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", "dist", "build", "target"}
CODE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs"}

JS_IMPORT_RE = re.compile(
    r"""(?:(?:import|export)\s+(?:[^"'`]*?\s+from\s+)?|import\s*\(\s*|require\s*\(\s*)["'`]([^"'`]+)["'`]""",
    re.DOTALL,
)
C_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
C_LINE_COMMENT_RE = re.compile(r"//[^\n]*")
GO_SINGLE_IMPORT_RE = re.compile(r'^\s*import\s+(?:[A-Za-z0-9_.]+\s+)?"([^"]+)"')
GO_BLOCK_START_RE = re.compile(r"^\s*import\s*\(")
GO_QUOTED_PKG_RE = re.compile(r'"([^"]+)"')
RUST_USE_RE = re.compile(
    r"\buse\s+((?:crate|super|self)(?:::[A-Za-z0-9_{},\s*:]+)+)\s*;"
)
RUST_MOD_RE = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z0-9_]+)\s*;")


def detect_layer(rel_path: str, layers: list[str]) -> tuple[int, str] | None:
    parts = Path(rel_path).parts
    for idx, layer in enumerate(layers):
        if layer in parts:
            return idx, layer
    return None


def _strip_jsonc(raw: str) -> str:
    """Remove // and /* */ comments and trailing commas from tsconfig.json."""
    out: list[str] = []
    i = 0
    n = len(raw)
    in_str = False
    while i < n:
        ch = raw[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(raw[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and raw[i + 1] == "/":
            i += 2
            while i < n and raw[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and raw[i + 1] == "*":
            i += 2
            while i + 1 < n and not (raw[i] == "*" and raw[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    cleaned = "".join(out)
    return re.sub(r",(\s*[}\]])", r"\1", cleaned)


def load_ts_aliases(repo: Path) -> tuple[str, list[tuple[str, str]]]:
    """Load (baseUrl, [(prefix, replacement), ...]) from tsconfig.json if present."""
    tsconfig = repo / "tsconfig.json"
    if not tsconfig.is_file():
        return "", []
    try:
        data = json.loads(_strip_jsonc(tsconfig.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return "", []
    compiler = data.get("compilerOptions", {})
    if not isinstance(compiler, dict):
        return "", []
    base_url = str(compiler.get("baseUrl", "")).strip("./")
    raw_paths = compiler.get("paths", {})
    aliases: list[tuple[str, str]] = []
    if isinstance(raw_paths, dict):
        for pat, targets in raw_paths.items():
            if not isinstance(pat, str) or not isinstance(targets, list) or not targets:
                continue
            first = str(targets[0])
            if pat.endswith("/*") and first.endswith("/*"):
                aliases.append((pat[:-1], first[:-1]))
            elif "*" not in pat and "*" not in first:
                aliases.append((pat, first))
    aliases.sort(key=lambda item: len(item[0]), reverse=True)
    return base_url, aliases


def load_go_module(repo: Path) -> str:
    go_mod = repo / "go.mod"
    if not go_mod.is_file():
        return ""
    for line in go_mod.read_text(encoding="utf-8", errors="ignore").splitlines():
        stripped = line.strip()
        if stripped.startswith("module "):
            parts = stripped.split()
            if len(parts) >= 2:
                return parts[1].strip()
    return ""


def strip_c_comments_preserve_lines(text: str) -> str:
    """Replace // and /* */ comments with spaces while keeping newline positions intact."""

    def _blank_block(match: re.Match[str]) -> str:
        return "\n" * match.group(0).count("\n")

    no_block = C_BLOCK_COMMENT_RE.sub(_blank_block, text)
    return C_LINE_COMMENT_RE.sub("", no_block)


def resolve_python_import(
    rel_file: str, module: str | None, level: int
) -> tuple[str, str]:
    """Return (display_target, normalized_slash_path) for a Python import."""
    if level == 0:
        mod = module or ""
        return mod, mod.replace(".", "/")
    rel_parts = list(Path(rel_file).parent.parts)
    up = max(0, level - 1)
    if up <= len(rel_parts):
        base_parts = rel_parts[: len(rel_parts) - up]
    else:
        base_parts = []
    mod_parts = [p for p in (module or "").split(".") if p]
    resolved = "/".join([*base_parts, *mod_parts])
    display = ("." * level) + (module or "")
    return display, resolved


def extract_python_imports(path: Path, rel_file: str) -> list[tuple[int, str, str]]:
    """Return list of (lineno, display_import, normalized_target_path)."""
    text = path.read_text(encoding="utf-8", errors="ignore")
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError:
        return []
    found: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((node.lineno, alias.name, alias.name.replace(".", "/")))
        elif isinstance(node, ast.ImportFrom):
            display, norm = resolve_python_import(rel_file, node.module, node.level)
            if node.module:
                found.append((node.lineno, display, norm))
            else:
                for alias in node.names:
                    sub_disp = f"{display}{alias.name}"
                    sub_norm = f"{norm}/{alias.name}" if norm else alias.name
                    found.append((node.lineno, sub_disp, sub_norm))
    return found


def resolve_js_import(
    rel_file: str,
    specifier: str,
    base_url: str,
    aliases: list[tuple[str, str]],
) -> str:
    """Resolve relative or tsconfig-aliased JS/TS specifier to a repo-relative slash path."""
    target = specifier
    for prefix, repl in aliases:
        if target == prefix or target.startswith(prefix):
            mapped = repl + target[len(prefix) :]
            if base_url and not mapped.startswith(("./", "../", base_url + "/")):
                mapped = f"{base_url}/{mapped.lstrip('./')}"
            return Path(mapped).as_posix().lstrip("./")
    if target.startswith("."):
        joined = Path(rel_file).parent / target
        parts: list[str] = []
        for part in joined.parts:
            if part in ("", "."):
                continue
            if part == "..":
                if parts:
                    parts.pop()
            else:
                parts.append(part)
        return "/".join(parts)
    if base_url and not target.startswith("@") and "/" in target:
        return f"{base_url}/{target}".lstrip("./")
    return target


def extract_js_imports(
    path: Path,
    rel_file: str,
    base_url: str,
    aliases: list[tuple[str, str]],
) -> list[tuple[int, str, str]]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    cleaned = strip_c_comments_preserve_lines(text)
    found: list[tuple[int, str, str]] = []
    for m in JS_IMPORT_RE.finditer(cleaned):
        lineno = cleaned.count("\n", 0, m.start()) + 1
        spec = m.group(1)
        norm = resolve_js_import(rel_file, spec, base_url, aliases)
        found.append((lineno, spec, norm))
    return found


def extract_go_imports(path: Path, go_module: str) -> list[tuple[int, str, str]]:
    """Extract Go import paths; strip repo go.mod prefix for internal packages."""
    text = path.read_text(encoding="utf-8", errors="ignore")
    cleaned = strip_c_comments_preserve_lines(text)
    found: list[tuple[int, str, str]] = []
    in_block = False
    mod_prefix = f"{go_module.rstrip('/')}/" if go_module else ""

    for lineno, line in enumerate(cleaned.splitlines(), 1):
        if in_block:
            if ")" in line:
                before = line.split(")", 1)[0]
                for m in GO_QUOTED_PKG_RE.finditer(before):
                    pkg = m.group(1)
                    norm = (
                        pkg[len(mod_prefix) :]
                        if mod_prefix and pkg.startswith(mod_prefix)
                        else pkg
                    )
                    found.append((lineno, pkg, norm))
                in_block = False
                continue
            for m in GO_QUOTED_PKG_RE.finditer(line):
                pkg = m.group(1)
                norm = (
                    pkg[len(mod_prefix) :]
                    if mod_prefix and pkg.startswith(mod_prefix)
                    else pkg
                )
                found.append((lineno, pkg, norm))
            continue

        if GO_BLOCK_START_RE.match(line):
            in_block = True
            rest = line.split("(", 1)[1]
            if ")" in rest:
                rest = rest.split(")", 1)[0]
                in_block = False
            for m in GO_QUOTED_PKG_RE.finditer(rest):
                pkg = m.group(1)
                norm = (
                    pkg[len(mod_prefix) :]
                    if mod_prefix and pkg.startswith(mod_prefix)
                    else pkg
                )
                found.append((lineno, pkg, norm))
            continue

        m_single = GO_SINGLE_IMPORT_RE.match(line)
        if m_single:
            pkg = m_single.group(1)
            norm = (
                pkg[len(mod_prefix) :]
                if mod_prefix and pkg.startswith(mod_prefix)
                else pkg
            )
            found.append((lineno, pkg, norm))
    return found


def _expand_rust_use_path(expr: str) -> list[str]:
    expr = re.sub(r"\s+", "", expr)
    if "{" not in expr or "}" not in expr:
        return [expr]
    prefix, rest = expr.split("{", 1)
    inner = rest.rsplit("}", 1)[0]
    base = prefix.rstrip(":")
    expanded: list[str] = []
    for item in inner.split(","):
        tok = item.strip()
        if not tok or tok == "self":
            continue
        expanded.append(f"{base}::{tok}" if base else tok)
    return expanded


def _resolve_rust_path(rel_file: str, rust_path: str) -> str:
    parts = [p for p in rust_path.split("::") if p and p != "*"]
    if not parts:
        return ""
    if parts[0] == "crate":
        return "/".join(["src", *parts[1:]])
    if parts[0] == "super":
        parent = list(Path(rel_file).parent.parts)
        up = 0
        idx = 0
        while idx < len(parts) and parts[idx] == "super":
            up += 1
            idx += 1
        # If file is mod.rs, parent is the module dir; otherwise parent is enclosing dir
        if Path(rel_file).stem != "mod" and up > 0:
            up -= 1
        base = parent[: max(0, len(parent) - up)]
        return "/".join([*base, *parts[idx:]])
    if parts[0] == "self":
        parent = list(Path(rel_file).parent.parts)
        return "/".join([*parent, *parts[1:]])
    return "/".join(parts)


def extract_rust_imports(path: Path, rel_file: str) -> list[tuple[int, str, str]]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    cleaned = strip_c_comments_preserve_lines(text)
    found: list[tuple[int, str, str]] = []

    for m in RUST_USE_RE.finditer(cleaned):
        lineno = cleaned.count("\n", 0, m.start()) + 1
        raw_expr = m.group(1).strip()
        for expanded in _expand_rust_use_path(raw_expr):
            norm = _resolve_rust_path(rel_file, expanded)
            if norm:
                found.append((lineno, expanded, norm))

    for lineno, line in enumerate(cleaned.splitlines(), 1):
        m_mod = RUST_MOD_RE.match(line)
        if m_mod:
            mod_name = m_mod.group(1)
            parent = Path(rel_file).parent.as_posix()
            norm = f"{parent}/{mod_name}" if parent and parent != "." else mod_name
            found.append((lineno, f"mod {mod_name}", norm))
    return found


def _build_module_index(files: list[str]) -> dict[str, str]:
    """Map normalized module keys (without suffix, or package dir) to repo-relative file paths."""
    index: dict[str, str] = {}
    for rel in files:
        p = Path(rel)
        no_ext = p.with_suffix("").as_posix()
        index[rel] = rel
        index[no_ext] = rel
        if p.stem in ("__init__", "index", "mod"):
            parent = p.parent.as_posix()
            if parent and parent != ".":
                index[parent] = rel
        if p.suffix == ".go" and not p.name.endswith("_test.go"):
            parent = p.parent.as_posix()
            if parent and parent != ".":
                index.setdefault(parent, rel)
        parts = p.parts
        if "src" in parts:
            src_idx = parts.index("src")
            sub = Path(*parts[src_idx + 1 :])
            sub_no_ext = sub.with_suffix("").as_posix()
            index.setdefault(sub_no_ext, rel)
            if sub.stem in ("__init__", "index", "mod"):
                sub_parent = sub.parent.as_posix()
                if sub_parent and sub_parent != ".":
                    index.setdefault(sub_parent, rel)
    return index


def _resolve_to_repo_file(norm_target: str, module_index: dict[str, str]) -> str | None:
    clean = norm_target.strip("/")
    if not clean:
        return None
    if clean in module_index:
        return module_index[clean]
    no_ext = Path(clean).with_suffix("").as_posix()
    if no_ext in module_index:
        return module_index[no_ext]
    # Rust `use crate::adapters::db::connect` -> check parent module `src/adapters/db` or `src/adapters`
    parts = clean.split("/")
    for cut in range(len(parts) - 1, 0, -1):
        prefix = "/".join(parts[:cut])
        if prefix in module_index:
            return module_index[prefix]
    return None


def find_cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    """Find deterministic elementary cycles in a module dependency graph."""
    visited: set[str] = set()
    in_stack: set[str] = set()
    stack: list[str] = []
    seen_canonical: set[tuple[str, ...]] = set()
    cycles: list[list[str]] = []

    def dfs(node: str) -> None:
        visited.add(node)
        in_stack.add(node)
        stack.append(node)
        for nxt in sorted(set(graph.get(node, []))):
            if nxt == node:
                continue
            if nxt in in_stack:
                idx = stack.index(nxt)
                cyc = stack[idx:]
                min_i = min(range(len(cyc)), key=lambda i: cyc[i])
                canon = tuple(cyc[min_i:] + cyc[:min_i])
                if canon not in seen_canonical:
                    seen_canonical.add(canon)
                    cycles.append([*canon, canon[0]])
            elif nxt not in visited:
                dfs(nxt)
        stack.pop()
        in_stack.remove(node)

    for node in sorted(graph):
        if node not in visited:
            dfs(node)
    return cycles


def check_repo_boundaries(
    repo: Path, layers: list[str], check_cycles: bool = True
) -> dict[str, Any]:
    violations: list[dict[str, Any]] = []
    base_url, aliases = load_ts_aliases(repo)
    go_module = load_go_module(repo)

    code_files: list[tuple[Path, str]] = []
    for path in sorted(repo.rglob("*")):
        if not path.is_file() or path.suffix not in CODE_SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        code_files.append((path, path.relative_to(repo).as_posix()))

    module_index = _build_module_index([rel for _, rel in code_files])
    graph: dict[str, list[str]] = {}
    scanned_files = 0

    for path, rel in code_files:
        if path.suffix == ".py":
            imports = extract_python_imports(path, rel)
        elif path.suffix == ".go":
            imports = extract_go_imports(path, go_module)
        elif path.suffix == ".rs":
            imports = extract_rust_imports(path, rel)
        else:
            imports = extract_js_imports(path, rel, base_url, aliases)

        edges: list[str] = []
        for _, _, norm in imports:
            target_file = _resolve_to_repo_file(norm, module_index)
            if target_file is not None and target_file != rel:
                edges.append(target_file)
        if edges:
            graph[rel] = edges

        src_layer = detect_layer(rel, layers)
        if src_layer is None:
            continue
        scanned_files += 1
        src_idx, src_name = src_layer

        for lineno, display, norm in imports:
            target_file = _resolve_to_repo_file(norm, module_index)
            if target_file is not None:
                tgt_layer = detect_layer(target_file, layers)
                if tgt_layer is not None and tgt_layer[0] > src_idx:
                    violations.append(
                        {
                            "file": f"{rel}:{lineno}",
                            "sourceLayer": src_name,
                            "forbiddenTargetLayer": tgt_layer[1],
                            "import": display,
                            "resolvedTarget": target_file,
                        }
                    )
                continue

            tokens = [t for t in re.split(r"[/\.]+", norm) if t]
            for outer_idx in range(src_idx + 1, len(layers)):
                outer_name = layers[outer_idx]
                if outer_name in tokens:
                    violations.append(
                        {
                            "file": f"{rel}:{lineno}",
                            "sourceLayer": src_name,
                            "forbiddenTargetLayer": outer_name,
                            "import": display,
                            "resolvedTarget": norm,
                        }
                    )

    cycles = find_cycles(graph) if check_cycles else []
    has_code_files = any(
        p.is_file()
        and p.suffix.lower() in CODE_SUFFIXES
        and not any(part in SKIP_DIRS for part in p.relative_to(repo).parts)
        for p in repo.rglob("*")
    )
    empty_scan = scanned_files == 0 and has_code_files and bool(layers)
    passed = len(violations) == 0 and len(cycles) == 0 and not empty_scan
    return {
        "schemaVersion": 7,
        "emptyScanError": empty_scan,
        "passed": passed,
        "layers": layers,
        "scannedFiles": scanned_files,
        "tsAliasesLoaded": len(aliases),
        "goModule": go_module,
        "violations": violations,
        "cycles": cycles,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Enforce one-way architectural layer boundaries and acyclicity (v7.0)."
    )
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument(
        "--layers",
        nargs="+",
        default=None,
        help="Ordered inner-to-outer layer directory names.",
    )
    parser.add_argument(
        "--no-cycle-check",
        action="store_true",
        help="Disable circular dependency detection.",
    )
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    repo = args.repo.resolve()
    layers = args.layers
    if layers is None:
        cfg_path = repo / ".ai-ops.json"
        if cfg_path.is_file():
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            layers = cfg.get("layers", DEFAULT_LAYERS)
        else:
            layers = DEFAULT_LAYERS

    result = check_repo_boundaries(
        repo, list(layers), check_cycles=not args.no_cycle_check
    )
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
