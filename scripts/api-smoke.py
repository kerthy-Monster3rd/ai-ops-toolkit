#!/usr/bin/env python3
"""Universal L3 Backend / API Runtime & Contract Smoke Runner (v7.0).

Zero external repo dependencies (Python stdlib only).
Starts an optional server process, polls readiness endpoint, verifies HTTP status,
supports GET/POST/PUT/PATCH/DELETE with custom headers & JSON bodies, validates
exact JSON fields, lightweight JSON type schemas, and text substring assertions,
measures latency, and gracefully stops the server.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SCHEMA_TYPES: dict[str, type[Any] | tuple[type[Any], ...]] = {
    "str": str,
    "string": str,
    "int": int,
    "integer": int,
    "float": (int, float),
    "number": (int, float),
    "bool": bool,
    "boolean": bool,
    "list": list,
    "array": list,
    "dict": dict,
    "object": dict,
}


def find_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def fetch_http(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    raw_body: str | None = None,
    timeout_sec: float = 5.0,
) -> tuple[int, Any, str, float]:
    t0 = time.monotonic()
    req_headers = dict(headers or {})
    data: bytes | None = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    elif raw_body is not None:
        data = raw_body.encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers=req_headers, method=method.upper()
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
            try:
                body: Any = json.loads(raw)
            except json.JSONDecodeError:
                body = raw
            return int(resp.status), body, raw, elapsed_ms
    except urllib.error.HTTPError as exc:
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = raw
        return int(exc.code), body, raw, elapsed_ms


def wait_for_ready(url: str, timeout_sec: float) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            status, _, _, _ = fetch_http(url, method="GET", timeout_sec=1.5)
            if 200 <= status < 400:
                return True
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(0.15)
    return False


def validate_schema(body: Any, expect_schema: dict[str, Any]) -> list[str]:
    failures: list[str] = []
    if not isinstance(body, dict):
        return ["response body is not JSON object for expectSchema"]
    for key, type_name in expect_schema.items():
        if key not in body:
            failures.append(f"schema missing key: {key}")
            continue
        val = body[key]
        tname = str(type_name).lower()
        if tname == "null":
            if val is not None:
                failures.append(
                    f"schema[{key}] expected null, got {type(val).__name__}"
                )
            continue
        expected_type = SCHEMA_TYPES.get(tname)
        if expected_type is None:
            failures.append(f"unknown schema type '{type_name}' for key '{key}'")
            continue
        # In Python bool is a subclass of int; reject bool when int/number is expected.
        if tname in ("int", "integer", "float", "number") and isinstance(val, bool):
            failures.append(f"schema[{key}] expected {tname}, got bool")
        elif not isinstance(val, expected_type):
            failures.append(f"schema[{key}] expected {tname}, got {type(val).__name__}")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Universal L3 backend/API startup & contract smoke runner (v7.0)."
    )
    parser.add_argument(
        "--config", type=Path, default=None, help="Path to api-smoke.json."
    )
    parser.add_argument(
        "--cwd", type=Path, default=Path("."), help="Working directory for server cmd."
    )
    parser.add_argument(
        "--url", type=str, default=None, help="Live base URL (skips spawning server)."
    )
    parser.add_argument(
        "--cmd",
        type=str,
        default=None,
        help="Server command (may include {port} placeholder).",
    )
    parser.add_argument(
        "--ready-path", type=str, default="/health", help="Readiness endpoint path."
    )
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    cfg: dict[str, Any] = {}
    if args.config and args.config.is_file():
        cfg = json.loads(args.config.read_text(encoding="utf-8"))

    cmd_tpl = args.cmd or cfg.get("cmd")
    ready_path = str(cfg.get("readyPath", args.ready_path))
    timeout_sec = float(cfg.get("timeoutSec", args.timeout))
    checks: list[dict[str, Any]] = cfg.get(
        "checks", [{"path": ready_path, "expectStatus": 200}]
    )

    proc: subprocess.Popen[str] | None = None
    base_url = args.url or cfg.get("url")
    port: int | None = None

    try:
        if not base_url:
            if not cmd_tpl:
                print(
                    "ERROR: provide --url, --cmd, or --config with cmd", file=sys.stderr
                )
                return 1
            port = find_free_port("127.0.0.1")
            rendered_cmd = str(cmd_tpl).replace("{port}", str(port))
            env = os.environ.copy()
            env.pop("BASH_ENV", None)
            env["PORT"] = str(port)
            import tempfile as _tf

            log_dir = Path(_tf.mkdtemp(prefix="api-smoke-logs-"))
            out_path = log_dir / "stdout.log"
            err_path = log_dir / "stderr.log"
            with (
                out_path.open("w", encoding="utf-8") as fout,
                err_path.open("w", encoding="utf-8") as ferr,
            ):
                proc = subprocess.Popen(
                    shlex.split(rendered_cmd),
                    cwd=str(args.cwd.resolve()),
                    env=env,
                    stdout=fout,
                    stderr=ferr,
                    text=True,
                )
            base_url = f"http://127.0.0.1:{port}"
            if not wait_for_ready(f"{base_url}{ready_path}", timeout_sec):
                stderr_tail = err_path.read_text(encoding="utf-8", errors="ignore")[
                    -600:
                ]
                report = {
                    "schemaVersion": 7,
                    "passed": False,
                    "error": f"Server not ready at {base_url}{ready_path} within {timeout_sec}s",
                    "stderrTail": stderr_tail,
                }
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 1

        results: list[dict[str, Any]] = []
        for chk in checks:
            method = str(chk.get("method", "GET")).upper()
            path = str(chk.get("path", "/health"))
            headers = chk.get("headers")
            json_body = chk.get("jsonBody")
            raw_body = chk.get("body")
            expect_status = int(chk.get("expectStatus", 200))
            expect_json: dict[str, Any] = chk.get("expectJson", {})
            expect_schema: dict[str, Any] = chk.get("expectSchema", {})
            expect_contains = chk.get("expectContains")
            target_url = f"{str(base_url).rstrip('/')}{path}"
            status, body, raw, latency_ms = fetch_http(
                target_url,
                method=method,
                headers=headers if isinstance(headers, dict) else None,
                json_body=json_body,
                raw_body=str(raw_body) if raw_body is not None else None,
                timeout_sec=5.0,
            )

            failures: list[str] = []
            if status != expect_status:
                failures.append(f"status {status} != {expect_status}")
            if expect_json:
                if not isinstance(body, dict):
                    failures.append("response body is not JSON object")
                else:
                    for k, v in expect_json.items():
                        if body.get(k) != v:
                            failures.append(f"json[{k}]={body.get(k)!r} != {v!r}")
            if expect_schema:
                failures.extend(validate_schema(body, expect_schema))
            if expect_contains is not None and str(expect_contains) not in raw:
                failures.append(f"body missing expected substring {expect_contains!r}")

            results.append(
                {
                    "method": method,
                    "path": path,
                    "status": status,
                    "latencyMs": latency_ms,
                    "passed": len(failures) == 0,
                    "failures": failures,
                }
            )

        passed = all(r["passed"] for r in results)
        report = {
            "schemaVersion": 7,
            "passed": passed,
            "baseUrl": base_url,
            "checks": results,
        }
        payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(payload, encoding="utf-8")
        print(payload, end="")
        return 0 if passed else 1
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    sys.exit(main())
