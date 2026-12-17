#!/usr/bin/env python3
"""Deterministic _ai-ops Bundle Packer & Unpacker (v7.0).

Packs `_ai-ops/{scripts,profiles,templates}` into a SHA-256 verified
deterministic gzip/tar bundle with optional chunking (`--chunk-bytes`)
so fresh Cloud Sandboxes can hydrate the full toolkit losslessly even under
strict tool stdout limits.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import json
import math
import os
import sys
import tarfile
from pathlib import Path
from typing import Any

INCLUDE_DIRS = ("scripts", "profiles", "templates")
INCLUDE_ROOT_FILES = (
    "README.md",
    "CHECKLIST.md",
    "AGENT_ORCHESTRATION.md",
    "TOOLBOX.md",
    "GREENFIELD.md",
    "SECURITY_AND_SYNC.md",
    "PROJECTS.example.json",
)
SKIP_NAMES = {"__pycache__", ".DS_Store"}
SKIP_SUFFIXES = {".pyc", ".pyo"}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def collect_ops_files(ops_dir: Path) -> list[Path]:
    files: list[Path] = []
    for name in INCLUDE_ROOT_FILES:
        cand = ops_dir / name
        if cand.is_file():
            files.append(cand)
    for sub in INCLUDE_DIRS:
        root = ops_dir / sub
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if any(part in SKIP_NAMES for part in path.parts):
                continue
            if path.suffix in SKIP_SUFFIXES:
                continue
            files.append(path)
    return files


def build_bundle_payload(ops_dir: Path) -> dict[str, Any]:
    resolved = ops_dir.resolve()
    files = collect_ops_files(resolved)
    if not files:
        raise FileNotFoundError(f"No files found under {resolved}")

    buf = io.BytesIO()
    manifest_entries: list[dict[str, Any]] = []
    with (
        gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0) as gz,
        tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tf,
    ):
        for f in files:
            rel = f.relative_to(resolved).as_posix()
            raw = f.read_bytes()
            manifest_entries.append(
                {"path": rel, "bytes": len(raw), "sha256": sha256_bytes(raw)}
            )
            info = tarfile.TarInfo(name=rel)
            info.size = len(raw)
            info.mode = (
                0o755
                if (rel.startswith("scripts/") and f.suffix in {".sh", ".py"})
                else 0o644
            )
            info.mtime = 0
            tf.addfile(info, io.BytesIO(raw))

    gz_bytes = buf.getvalue()
    return {
        "schemaVersion": 7,
        "fileCount": len(manifest_entries),
        "archiveSha256": sha256_bytes(gz_bytes),
        "files": manifest_entries,
        "archiveBase64": base64.b64encode(gz_bytes).decode("ascii"),
    }


def cmd_pack(
    ops_dir: Path,
    out_path: Path | None,
    chunk_bytes: int,
    chunk_index: int | None,
) -> int:
    try:
        payload = build_bundle_payload(ops_dir)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if chunk_bytes > 0:
        b64 = str(payload["archiveBase64"])
        total_chunks = max(1, math.ceil(len(b64) / chunk_bytes))
        if chunk_index is not None:
            if chunk_index < 1 or chunk_index > total_chunks:
                print(
                    f"ERROR: --chunk-index must be between 1 and {total_chunks}",
                    file=sys.stderr,
                )
                return 1
            start = (chunk_index - 1) * chunk_bytes
            chunk_data = b64[start : start + chunk_bytes]
            chunk_obj: dict[str, Any] = {
                "schemaVersion": 7,
                "chunkIndex": chunk_index,
                "totalChunks": total_chunks,
                "archiveSha256": payload["archiveSha256"],
                "fileCount": payload["fileCount"],
                "chunkSha256": sha256_bytes(chunk_data.encode("ascii")),
                "chunkData": chunk_data,
            }
            if chunk_index == 1:
                chunk_obj["files"] = payload["files"]
            text = json.dumps(chunk_obj, ensure_ascii=False, indent=2) + "\n"
            if out_path:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(text, encoding="utf-8")
            else:
                print(text, end="")
            return 0

        if out_path:
            out_path.mkdir(parents=True, exist_ok=True)
            for idx in range(1, total_chunks + 1):
                start = (idx - 1) * chunk_bytes
                chunk_data = b64[start : start + chunk_bytes]
                chunk_obj = {
                    "schemaVersion": 7,
                    "chunkIndex": idx,
                    "totalChunks": total_chunks,
                    "archiveSha256": payload["archiveSha256"],
                    "fileCount": payload["fileCount"],
                    "chunkSha256": sha256_bytes(chunk_data.encode("ascii")),
                    "chunkData": chunk_data,
                }
                if idx == 1:
                    chunk_obj["files"] = payload["files"]
                (out_path / f"chunk-{idx:02d}-of-{total_chunks:02d}.json").write_text(
                    json.dumps(chunk_obj, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
            print(
                json.dumps(
                    {
                        "passed": True,
                        "outDir": str(out_path.resolve()),
                        "totalChunks": total_chunks,
                        "archiveSha256": payload["archiveSha256"],
                        "fileCount": payload["fileCount"],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    return 0


def _unpack_bundle_dict(bundle: dict[str, Any], dest_dir: Path) -> int:
    gz_bytes = base64.b64decode(bundle["archiveBase64"])
    actual_archive_sha = sha256_bytes(gz_bytes)
    if actual_archive_sha != bundle["archiveSha256"]:
        print(
            json.dumps(
                {
                    "passed": False,
                    "error": f"archive sha256 mismatch: {actual_archive_sha} != {bundle['archiveSha256']}",
                }
            )
        )
        return 1

    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()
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
            raw = extracted.read()
            target.write_bytes(raw)
            os.chmod(target, member.mode)
            os.utime(target, None)

    mismatches: list[dict[str, str]] = []
    for item in bundle.get("files", []):
        rel = item["path"]
        target = dest_resolved / rel
        if not target.is_file():
            mismatches.append({"path": rel, "reason": "missing"})
            continue
        actual = sha256_bytes(target.read_bytes())
        if actual != item["sha256"]:
            mismatches.append({"path": rel, "reason": "sha256_mismatch"})

    result = {
        "schemaVersion": 7,
        "passed": len(mismatches) == 0,
        "dest": str(dest_resolved),
        "fileCount": len(bundle.get("files", [])),
        "mismatches": mismatches,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


def cmd_unpack(
    bundle_path: Path | None, chunks_dir: Path | None, dest_dir: Path
) -> int:
    if chunks_dir is not None:
        chunk_files = sorted(chunks_dir.glob("chunk-*.json"))
        if not chunk_files:
            print(f"ERROR: no chunk-*.json files in {chunks_dir}", file=sys.stderr)
            return 1
        chunks = [json.loads(p.read_text(encoding="utf-8")) for p in chunk_files]
        chunks.sort(key=lambda c: int(c["chunkIndex"]))
        total = int(chunks[0]["totalChunks"])
        expected_archive_sha = str(chunks[0]["archiveSha256"])
        if len(chunks) != total:
            print(
                f"ERROR: expected {total} chunks, found {len(chunks)}", file=sys.stderr
            )
            return 1
        parts: list[str] = []
        files_meta: list[dict[str, Any]] = []
        for idx, c in enumerate(chunks, 1):
            if int(c["chunkIndex"]) != idx:
                print(f"ERROR: missing chunk index {idx}", file=sys.stderr)
                return 1
            if str(c.get("archiveSha256", "")) != expected_archive_sha:
                print(
                    f"ERROR: chunk {idx} archiveSha256 mismatch: {c.get('archiveSha256')} != {expected_archive_sha}",
                    file=sys.stderr,
                )
                return 1
            data = str(c["chunkData"])
            if sha256_bytes(data.encode("ascii")) != str(c["chunkSha256"]):
                print(f"ERROR: chunk {idx} sha256 mismatch", file=sys.stderr)
                return 1
            parts.append(data)
            if "files" in c:
                files_meta = c["files"]
        bundle = {
            "schemaVersion": 7,
            "archiveSha256": expected_archive_sha,
            "files": files_meta,
            "archiveBase64": "".join(parts),
        }
        return _unpack_bundle_dict(bundle, dest_dir)

    if bundle_path is None:
        print("ERROR: provide --bundle or --chunks-dir", file=sys.stderr)
        return 1
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    return _unpack_bundle_dict(bundle, dest_dir)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Pack or unpack _ai-ops bundle with SHA-256 verification."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_pack = sub.add_parser(
        "pack",
        help="Pack _ai-ops/{scripts,profiles,templates} into a verified JSON bundle.",
    )
    p_pack.add_argument("--ops-dir", type=Path, default=Path("_ai-ops"))
    p_pack.add_argument("--out", type=Path, default=None)
    p_pack.add_argument(
        "--chunk-bytes",
        type=int,
        default=0,
        help="Split base64 payload into chunks of N chars (e.g. 26000) to avoid stdout truncation.",
    )
    p_pack.add_argument(
        "--chunk-index",
        type=int,
        default=None,
        help="1-based chunk index to emit to stdout when --chunk-bytes > 0.",
    )

    p_unpack = sub.add_parser(
        "unpack", help="Unpack and SHA-256 verify an _ai-ops bundle or chunks dir."
    )
    p_unpack.add_argument("--bundle", type=Path, default=None)
    p_unpack.add_argument("--chunks-dir", type=Path, default=None)
    p_unpack.add_argument("--dest", type=Path, default=Path("_ai-ops"))

    args = parser.parse_args()
    if args.cmd == "pack":
        return cmd_pack(args.ops_dir, args.out, args.chunk_bytes, args.chunk_index)
    return cmd_unpack(args.bundle, args.chunks_dir, args.dest)


if __name__ == "__main__":
    sys.exit(main())
