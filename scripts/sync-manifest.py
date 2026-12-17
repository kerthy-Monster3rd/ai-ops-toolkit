#!/usr/bin/env python3
"""Deterministic SHA-256 Sync Manifest, Patch-Bundle, Private Repo Bridge & Hygiene Auditor (v7.0).

Supports:
  - generate / verify: exact SHA-256 file manifests (upsert + delete) and whitelisted `git add -- <paths>`
  - bundle / apply: atomic multi-file unified diff + baseCommit conflict lock + delete/rename sync
    + automatic rollback (`git apply -R`) on post-apply SHA-256 verification failure
  - archive-repo / hydrate-repo: air-gapped private repository bridge (Termux -> Cloud Sandbox)
  - hygiene: scan (and optionally clean safe temp residuals) in lightweight Termux gateway
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any

FORBIDDEN_RESIDUAL_DIRS = {"node_modules", ".venv", "__pycache__", "scratch", "target"}
SAFE_CLEAN_TEMP_NAMES = {"__pycache__"}
SAFE_CLEAN_TEMP_SUFFIXES = {".b64", ".pyc", ".pyo"}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _normalize_rel(rel: str) -> str:
    norm = rel.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.lstrip("/")
    parts = [p for p in norm.split("/") if p]
    if ".." in parts:
        raise ValueError(f"Path traversal not allowed: {rel}")
    return "/".join(parts)


def _git_rev_parse(repo: Path, ref: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", ref],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def _exists_in_git_ref(repo: Path, ref: str, rel: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", f"{ref}:{rel}"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def _discover_git_changed_files(repo: Path) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain", "-uall"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return []
    discovered: list[str] = []
    seen: set[str] = set()
    for raw in proc.stdout.splitlines():
        if len(raw) < 4:
            continue
        payload = raw[3:].strip()
        if " -> " in payload:
            old_p, new_p = payload.split(" -> ", 1)
            candidates = [old_p.strip().strip('"'), new_p.strip().strip('"')]
        else:
            candidates = [payload.strip('"')]
        for cand in candidates:
            norm = _normalize_rel(cand)
            if norm and norm not in seen:
                seen.add(norm)
                discovered.append(norm)
    return discovered


def _build_manifest(
    repo: Path, files: list[str], base_ref: str | None = None
) -> tuple[dict[str, Any] | None, str | None]:
    entries: list[dict[str, Any]] = []
    clean_paths: list[str] = []
    upsert_count = 0
    delete_count = 0
    seen: set[str] = set()

    for rel in files:
        norm = _normalize_rel(rel)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        full = repo / norm
        if full.is_file():
            entries.append(
                {
                    "path": norm,
                    "action": "upsert",
                    "bytes": full.stat().st_size,
                    "sha256": sha256_file(full),
                }
            )
            upsert_count += 1
            clean_paths.append(norm)
        elif base_ref is not None and _exists_in_git_ref(repo, base_ref, norm):
            entries.append(
                {
                    "path": norm,
                    "action": "delete",
                    "bytes": 0,
                    "sha256": "",
                }
            )
            delete_count += 1
            clean_paths.append(norm)
        else:
            return None, f"ERROR: file not found: {full}"

    git_add_cmd = "git add -- " + " ".join(shlex.quote(p) for p in clean_paths)
    manifest: dict[str, Any] = {
        "schemaVersion": 7,
        "count": len(entries),
        "upsertCount": upsert_count,
        "deleteCount": delete_count,
        "files": entries,
        "gitAddCommand": git_add_cmd,
    }
    return manifest, None


def cmd_generate(repo: Path, files: list[str], out_path: Path | None) -> int:
    manifest, err = _build_manifest(repo, files)
    if err or manifest is None:
        print(err, file=sys.stderr)
        return 1
    payload = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0


def verify_manifest_dict(repo: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    mismatches: list[dict[str, str]] = []
    for item in manifest.get("files", []):
        rel = str(item["path"])
        action = str(item.get("action", "upsert"))
        expected = str(item.get("sha256", ""))
        full = repo / rel
        if action == "delete":
            if full.exists():
                mismatches.append({"path": rel, "reason": "expected deleted"})
            continue
        if not full.is_file():
            mismatches.append({"path": rel, "reason": "missing"})
            continue
        actual = sha256_file(full)
        if actual != expected:
            mismatches.append(
                {
                    "path": rel,
                    "reason": f"sha256 mismatch ({actual[:12]} != {expected[:12]})",
                }
            )
    return {
        "schemaVersion": 7,
        "passed": len(mismatches) == 0,
        "checked": len(manifest.get("files", [])),
        "mismatches": mismatches,
    }


def cmd_verify(repo: Path, manifest_path: Path) -> int:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    result = verify_manifest_dict(repo, manifest)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


def _is_tracked(repo: Path, rel: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "--error-unmatch", "--", rel],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def _normalize_untracked_patch(raw_patch: bytes, rel: str) -> bytes:
    """Ensure `git diff --no-index -- /dev/null <rel>` headers match `git apply` expectations."""
    rel_bytes = rel.encode("utf-8")
    lines = raw_patch.splitlines(keepends=True)
    out: list[bytes] = []
    for line in lines:
        if line.startswith(b"diff --git "):
            out.append(b"diff --git a/" + rel_bytes + b" b/" + rel_bytes + b"\n")
        elif line.startswith(b"+++ "):
            out.append(b"+++ b/" + rel_bytes + b"\n")
        else:
            out.append(line)
    return b"".join(out)


def cmd_bundle(
    repo: Path, files: list[str], out_dir: Path, base_ref: str, from_git: bool = False
) -> int:
    resolved_repo = repo.resolve()
    target_files = list(files)
    if from_git:
        for p in _discover_git_changed_files(resolved_repo):
            if p not in target_files:
                target_files.append(p)
    if not target_files:
        print("ERROR: no files specified (pass --files or --from-git)", file=sys.stderr)
        return 1

    manifest, err = _build_manifest(resolved_repo, target_files, base_ref=base_ref)
    if err or manifest is None:
        print(err, file=sys.stderr)
        return 1

    base_commit = _git_rev_parse(resolved_repo, base_ref) or ""

    tracked: list[str] = []
    untracked: list[str] = []
    for item in manifest["files"]:
        rel = str(item["path"])
        action = str(item.get("action", "upsert"))
        if (
            action == "delete"
            or _is_tracked(resolved_repo, rel)
            or _exists_in_git_ref(resolved_repo, base_ref, rel)
        ):
            tracked.append(rel)
        else:
            untracked.append(rel)

    patch_chunks: list[bytes] = []
    if tracked:
        proc = subprocess.run(
            [
                "git",
                "-C",
                str(resolved_repo),
                "diff",
                "--binary",
                base_ref,
                "--",
                *tracked,
            ],
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            print(proc.stderr.decode("utf-8", errors="ignore"), file=sys.stderr)
            return 1
        if proc.stdout:
            patch_chunks.append(proc.stdout)

    for rel in untracked:
        proc = subprocess.run(
            [
                "git",
                "-C",
                str(resolved_repo),
                "diff",
                "--no-index",
                "--binary",
                "--",
                "/dev/null",
                rel,
            ],
            capture_output=True,
            check=False,
        )
        if proc.returncode not in (0, 1):
            print(proc.stderr.decode("utf-8", errors="ignore"), file=sys.stderr)
            return 1
        if proc.stdout:
            patch_chunks.append(_normalize_untracked_patch(proc.stdout, rel))

    patch_bytes = b"".join(patch_chunks)
    out_dir.mkdir(parents=True, exist_ok=True)
    patch_path = out_dir / "sync.patch"
    manifest_path = out_dir / "sync-manifest.json"

    patch_path.write_bytes(patch_bytes)
    manifest["baseRef"] = base_ref
    manifest["baseCommit"] = base_commit
    manifest["patchFile"] = "sync.patch"
    manifest["patchSha256"] = sha256_bytes(patch_bytes)
    manifest["trackedCount"] = len(tracked)
    manifest["untrackedCount"] = len(untracked)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    summary = {
        "schemaVersion": 7,
        "passed": True,
        "bundleDir": str(out_dir.resolve()),
        "baseRef": base_ref,
        "baseCommit": base_commit,
        "fileCount": manifest["count"],
        "upsertCount": manifest["upsertCount"],
        "deleteCount": manifest["deleteCount"],
        "trackedCount": len(tracked),
        "untrackedCount": len(untracked),
        "patchBytes": len(patch_bytes),
        "patchSha256": manifest["patchSha256"],
        "gitAddCommand": manifest["gitAddCommand"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def cmd_apply(
    repo: Path, bundle_dir: Path, dry_run: bool, ignore_base_commit: bool = False
) -> int:
    resolved_repo = repo.resolve()
    manifest_path = bundle_dir / "sync-manifest.json"
    patch_path = bundle_dir / "sync.patch"
    if not manifest_path.is_file() or not patch_path.is_file():
        print(
            f"ERROR: missing sync-manifest.json or sync.patch in {bundle_dir}",
            file=sys.stderr,
        )
        return 1

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not dry_run:
        dirty_proc = subprocess.run(
            ["git", "-C", str(resolved_repo), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
        )
        if dirty_proc.stdout.strip():
            print(
                json.dumps(
                    {
                        "schemaVersion": 7,
                        "passed": False,
                        "stage": "dirty_working_tree",
                        "error": "Target repo has uncommitted changes; clean or stash before apply.",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1
    expected_base = str(manifest.get("baseCommit", "")).strip()
    if not expected_base and not ignore_base_commit:
        print(
            json.dumps(
                {
                    "schemaVersion": 7,
                    "passed": False,
                    "stage": "missing_base_commit",
                    "error": "Manifest missing baseCommit; pass --ignore-base-commit to override.",
                }
            )
        )
        return 1
    if expected_base and not ignore_base_commit:
        actual_head = _git_rev_parse(resolved_repo, "HEAD") or ""
        if actual_head != expected_base:
            print(
                json.dumps(
                    {
                        "schemaVersion": 7,
                        "passed": False,
                        "stage": "base_commit_mismatch",
                        "expectedBaseCommit": expected_base,
                        "actualHead": actual_head,
                        "hint": "Target branch drifted since bundle creation. Rebase/re-bundle or pass --ignore-base-commit.",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1

    patch_bytes = patch_path.read_bytes()
    expected_patch_sha = str(manifest.get("patchSha256", "")).strip()
    actual_patch_sha = sha256_bytes(patch_bytes)
    if not expected_patch_sha or actual_patch_sha != expected_patch_sha:
        print(
            json.dumps(
                {
                    "schemaVersion": 7,
                    "passed": False,
                    "stage": "patch_sha256_mismatch",
                    "error": f"patch sha256 mismatch ({actual_patch_sha[:12]} != {expected_patch_sha[:12]})",
                }
            )
        )
        return 1

    if patch_bytes:
        check_proc = subprocess.run(
            [
                "git",
                "-C",
                str(resolved_repo),
                "apply",
                "--check",
                str(patch_path.resolve()),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if check_proc.returncode != 0:
            print(
                json.dumps(
                    {
                        "schemaVersion": 7,
                        "passed": False,
                        "stage": "git_apply_check",
                        "stderr": check_proc.stderr.strip(),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1

        if dry_run:
            print(
                json.dumps(
                    {
                        "schemaVersion": 7,
                        "passed": True,
                        "stage": "dry_run_ok",
                        "fileCount": manifest.get("count", 0),
                    }
                )
            )
            return 0

        apply_proc = subprocess.run(
            ["git", "-C", str(resolved_repo), "apply", str(patch_path.resolve())],
            capture_output=True,
            text=True,
            check=False,
        )
        if apply_proc.returncode != 0:
            print(
                json.dumps(
                    {
                        "schemaVersion": 7,
                        "passed": False,
                        "stage": "git_apply",
                        "stderr": apply_proc.stderr.strip(),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1

    verify_res = verify_manifest_dict(resolved_repo, manifest)
    if not verify_res["passed"] and patch_bytes:
        rb_proc = subprocess.run(
            [
                "git",
                "-C",
                str(resolved_repo),
                "apply",
                "-R",
                str(patch_path.resolve()),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        verify_res["stage"] = "post_apply_verify_failed"
        verify_res["rolledBack"] = rb_proc.returncode == 0
        if rb_proc.returncode != 0:
            verify_res["rollbackStderr"] = rb_proc.stderr.strip()

    verify_res["gitAddCommand"] = manifest.get("gitAddCommand", "")
    print(json.dumps(verify_res, ensure_ascii=False, indent=2))
    return 0 if verify_res["passed"] else 1


def cmd_archive_repo(repo: Path, ref: str, out_path: Path | None) -> int:
    resolved_repo = repo.resolve()
    commit_sha = _git_rev_parse(resolved_repo, ref)
    if not commit_sha:
        print(f"ERROR: unable to resolve ref {ref}", file=sys.stderr)
        return 1

    branch_proc = subprocess.run(
        ["git", "-C", str(resolved_repo), "branch", "--show-current"],
        capture_output=True,
        text=True,
        check=False,
    )
    branch = branch_proc.stdout.strip() or "main"

    arch_proc = subprocess.run(
        ["git", "-C", str(resolved_repo), "archive", "--format=tar.gz", ref],
        capture_output=True,
        check=False,
    )
    if arch_proc.returncode != 0:
        print(arch_proc.stderr.decode("utf-8", errors="ignore"), file=sys.stderr)
        return 1

    gz_bytes = arch_proc.stdout
    bundle = {
        "schemaVersion": 7,
        "repo": resolved_repo.name,
        "branch": branch,
        "commit": commit_sha,
        "archiveBytes": len(gz_bytes),
        "archiveSha256": sha256_bytes(gz_bytes),
        "archiveBase64": base64.b64encode(gz_bytes).decode("ascii"),
    }
    text = json.dumps(bundle, ensure_ascii=False, indent=2) + "\n"
    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        print(
            json.dumps(
                {
                    "schemaVersion": 7,
                    "passed": True,
                    "repo": bundle["repo"],
                    "branch": branch,
                    "commit": commit_sha,
                    "archiveBytes": len(gz_bytes),
                    "archiveSha256": bundle["archiveSha256"],
                    "out": str(out_path.resolve()),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(text, end="")
    return 0


def cmd_hydrate_repo(archive_path: Path, dest_dir: Path) -> int:
    bundle = json.loads(archive_path.read_text(encoding="utf-8"))
    gz_bytes = base64.b64decode(bundle["archiveBase64"])
    actual_sha = sha256_bytes(gz_bytes)
    if actual_sha != bundle["archiveSha256"]:
        print(json.dumps({"passed": False, "error": "archive sha256 mismatch"}))
        return 1

    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()
    extracted_count = 0
    with tarfile.open(fileobj=io.BytesIO(gz_bytes), mode="r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            target = (dest_resolved / member.name).resolve()
            if not str(target).startswith(str(dest_resolved) + os.sep):
                raise ValueError(f"Unsafe tar path: {member.name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            extracted = tf.extractfile(member)
            if extracted is None:
                continue
            target.write_bytes(extracted.read())
            os.chmod(target, member.mode)
            extracted_count += 1

    branch = str(bundle.get("branch", "main"))
    commit_ref = str(bundle.get("commit", "unknown"))
    cmds = [
        ["git", "-C", str(dest_resolved), "init", "-b", branch],
        ["git", "-C", str(dest_resolved), "config", "user.name", "Sandbox Baseline"],
        ["git", "-C", str(dest_resolved), "config", "user.email", "sandbox@local"],
        ["git", "-C", str(dest_resolved), "add", "-A"],
        [
            "git",
            "-C",
            str(dest_resolved),
            "commit",
            "-m",
            f"baseline: {commit_ref[:12]}",
        ],
    ]
    for cmd in cmds:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            print(
                json.dumps({"passed": False, "cmd": cmd, "stderr": proc.stderr.strip()})
            )
            return 1

    print(
        json.dumps(
            {
                "schemaVersion": 7,
                "passed": True,
                "dest": str(dest_resolved),
                "branch": branch,
                "baselineCommit": commit_ref,
                "extractedFiles": extracted_count,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_hygiene(root: Path, clean_temp: bool, max_depth: int) -> int:
    resolved = root.resolve()
    findings: list[dict[str, str]] = []
    cleaned: list[str] = []

    for dirpath, dirnames, filenames in os.walk(resolved):
        cur = Path(dirpath)
        rel_parts = cur.relative_to(resolved).parts
        if ".git" in rel_parts or len(rel_parts) > max_depth:
            dirnames[:] = []
            continue

        for d in list(dirnames):
            if d == ".git":
                dirnames.remove(d)
                continue
            full_d = cur / d
            rel_d = full_d.relative_to(resolved).as_posix()
            if d in FORBIDDEN_RESIDUAL_DIRS:
                if clean_temp and d in SAFE_CLEAN_TEMP_NAMES:
                    shutil.rmtree(full_d, ignore_errors=True)
                    cleaned.append(rel_d)
                else:
                    findings.append({"path": rel_d, "kind": "forbidden_dir"})
                dirnames.remove(d)

        for f in filenames:
            full_f = cur / f
            rel_f = full_f.relative_to(resolved).as_posix()
            is_temp = (
                full_f.suffix.lower() in SAFE_CLEAN_TEMP_SUFFIXES
                or "sync-tmp" in f
                or f.endswith(".tmp")
            )
            if is_temp:
                if clean_temp:
                    full_f.unlink(missing_ok=True)
                    cleaned.append(rel_f)
                else:
                    findings.append({"path": rel_f, "kind": "temp_residual"})

    result = {
        "schemaVersion": 7,
        "passed": len(findings) == 0,
        "root": str(resolved),
        "cleanedCount": len(cleaned),
        "cleaned": cleaned,
        "findings": findings,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate/verify SHA-256 sync manifests, patch bundles, private repo archives, and gateway hygiene (v7.0)."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_gen = sub.add_parser("generate", help="Generate manifest for exact file list.")
    p_gen.add_argument("--repo", type=Path, default=Path("."))
    p_gen.add_argument("--files", nargs="+", required=True)
    p_gen.add_argument("--out", type=Path, default=None)

    p_ver = sub.add_parser("verify", help="Verify files against a manifest.")
    p_ver.add_argument("--repo", type=Path, default=Path("."))
    p_ver.add_argument("--manifest", type=Path, required=True)

    p_bun = sub.add_parser(
        "bundle",
        help="Build unified sync.patch + SHA-256 manifest (with baseCommit lock and delete/rename support).",
    )
    p_bun.add_argument("--repo", type=Path, default=Path("."))
    p_bun.add_argument("--files", nargs="*", default=[])
    p_bun.add_argument(
        "--from-git",
        action="store_true",
        help="Auto-discover modified/added/deleted/renamed/untracked files from git status.",
    )
    p_bun.add_argument("--out-dir", type=Path, required=True)
    p_bun.add_argument("--base", type=str, default="HEAD")

    p_app = sub.add_parser(
        "apply",
        help="Verify baseCommit, check/apply sync.patch, verify SHA-256 hashes, and auto-rollback on mismatch.",
    )
    p_app.add_argument("--repo", type=Path, default=Path("."))
    p_app.add_argument("--bundle-dir", type=Path, required=True)
    p_app.add_argument("--dry-run", action="store_true")
    p_app.add_argument(
        "--ignore-base-commit",
        action="store_true",
        help="Skip HEAD == baseCommit conflict guard (use only when intentionally rebasing).",
    )

    p_arc = sub.add_parser(
        "archive-repo",
        help="Export clean git archive JSON bundle for private repo bridge.",
    )
    p_arc.add_argument("--repo", type=Path, default=Path("."))
    p_arc.add_argument("--ref", type=str, default="HEAD")
    p_arc.add_argument("--out", type=Path, default=None)

    p_hyd = sub.add_parser(
        "hydrate-repo",
        help="Hydrate archived private repo in Cloud Sandbox with git baseline.",
    )
    p_hyd.add_argument("--archive", type=Path, required=True)
    p_hyd.add_argument("--dest", type=Path, required=True)

    p_hyg = sub.add_parser(
        "hygiene",
        help="Scan Termux gateway workspace for forbidden heavy dirs or temp residuals.",
    )
    p_hyg.add_argument("--root", type=Path, default=Path("."))
    p_hyg.add_argument(
        "--clean-temp",
        action="store_true",
        help="Remove safe temp residuals (__pycache__, *.b64, *sync-tmp*, *.pyc).",
    )
    p_hyg.add_argument("--max-depth", type=int, default=4)

    args = parser.parse_args()
    if args.cmd == "generate":
        return cmd_generate(args.repo, args.files, args.out)
    if args.cmd == "verify":
        return cmd_verify(args.repo, args.manifest)
    if args.cmd == "bundle":
        return cmd_bundle(
            args.repo, args.files, args.out_dir, args.base, from_git=args.from_git
        )
    if args.cmd == "apply":
        return cmd_apply(
            args.repo,
            args.bundle_dir,
            args.dry_run,
            ignore_base_commit=args.ignore_base_commit,
        )
    if args.cmd == "archive-repo":
        return cmd_archive_repo(args.repo, args.ref, args.out)
    if args.cmd == "hydrate-repo":
        return cmd_hydrate_repo(args.archive, args.dest)
    return cmd_hygiene(args.root, args.clean_temp, args.max_depth)


if __name__ == "__main__":
    sys.exit(main())
