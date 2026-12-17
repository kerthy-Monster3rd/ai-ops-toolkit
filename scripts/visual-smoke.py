#!/usr/bin/env python3
"""Zero-Coupling Headless Chromium CDP Visual & Regression Smoke Runner (v7.0).

Works on ANY web app without adding Playwright/Puppeteer to project dependencies.
Uses only Python stdlib + pre-installed websockets, Pillow (PIL), numpy, and system Chromium.
Supports:
  - Multi-viewport screenshots + contact-sheet.png + blank-frame/overflow detection
  - Optional --baseline <dir> pixel diffing with magenta heatmap cards, --update-baseline, and --strict-baseline
  - Optional per-viewport `path` and multi-step interactions (`click`, `fill`, `assert_text`, `wait`)
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import functools
import http.server
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
import websockets
from PIL import Image, ImageDraw

DEFAULT_VIEWPORTS: list[dict[str, Any]] = [
    {"name": "01-desktop", "width": 1280, "height": 800, "dpr": 2.0, "wait_ms": 600},
    {"name": "02-mobile", "width": 390, "height": 844, "dpr": 2.0, "wait_ms": 600},
]

DEEP_CLICK_JS = r"""
((selector) => {
  const collectRoots = (root, out = []) => {
    out.push(root);
    const all = root.querySelectorAll ? root.querySelectorAll('*') : [];
    for (const el of all) {
      if (el.shadowRoot) collectRoots(el.shadowRoot, out);
    }
    return out;
  };
  for (const root of collectRoots(document)) {
    const el = root.querySelector(selector);
    if (el && typeof el.click === 'function') {
      el.click();
      return { ok: true, clicked: true, selector };
    }
  }
  return { ok: false, clicked: false, selector };
})
"""

DEEP_FILL_JS = r"""
((selector, value) => {
  const collectRoots = (root, out = []) => {
    out.push(root);
    const all = root.querySelectorAll ? root.querySelectorAll('*') : [];
    for (const el of all) {
      if (el.shadowRoot) collectRoots(el.shadowRoot, out);
    }
    return out;
  };
  for (const root of collectRoots(document)) {
    const el = root.querySelector(selector);
    if (el && 'value' in el) {
      el.value = value;
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      return { ok: true, filled: true, selector };
    }
  }
  return { ok: false, filled: false, selector };
})
"""

ASSERT_TEXT_JS = r"""
((needle) => {
  const text = (document.body && document.body.innerText) ? document.body.innerText : '';
  return { ok: text.includes(needle), expected: needle };
})
"""

LAYOUT_PROBE_JS = r"""
(() => {
  const docEl = document.documentElement;
  const scrollWidth = Math.max(docEl ? docEl.scrollWidth : 0, document.body ? document.body.scrollWidth : 0);
  const innerWidth = window.innerWidth || 0;
  const textLen = (document.body && document.body.innerText ? document.body.innerText.trim().length : 0);
  const canvasCount = document.querySelectorAll('canvas').length;
  return {
    scrollWidth,
    innerWidth,
    overflow: scrollWidth > innerWidth + 1,
    textLen,
    canvasCount,
    title: document.title || "",
    href: location.href || "",
    chromeError: (location.href || "").startsWith("chrome-error://")
  };
})()
"""


def find_chromium() -> str:
    env_bin = os.environ.get("CHROMIUM_BIN", "").strip()
    if env_bin:
        found = shutil.which(env_bin) or (
            env_bin if os.path.isfile(env_bin) and os.access(env_bin, os.X_OK) else None
        )
        if found:
            return found
    for name in (
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
    ):
        found = shutil.which(name)
        if found:
            return found
    for cand in (
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    raise FileNotFoundError("No Chromium/Chrome binary found in PATH")


def find_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return


def pick_http_host() -> str:
    """Prefer 127.0.0.2 on Linux loopback to bypass managed Chromium URLBlocklist on 127.0.0.1."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.2", 0))
            return "127.0.0.2"
    except OSError:
        return "127.0.0.1"


def start_static_server(dist_dir: Path) -> tuple[http.server.ThreadingHTTPServer, str]:
    host = pick_http_host()
    port = find_free_port(host)
    handler = functools.partial(QuietHandler, directory=str(dist_dir))
    server = http.server.ThreadingHTTPServer((host, port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://{host}:{port}/"


def launch_chromium(
    chromium_bin: str,
    debug_port: int,
    user_data_dir: str,
    stderr_path: Path | None = None,
) -> subprocess.Popen[bytes]:
    cmd = [
        chromium_bin,
        "--headless=new",
        "--no-sandbox",
        "--disable-setuid-sandbox",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--no-first-run",
        "--no-default-browser-check",
        "--allow-file-access-from-files",
        "--remote-debugging-address=127.0.0.1",
        f"--remote-debugging-port={debug_port}",
        f"--user-data-dir={user_data_dir}",
        "about:blank",
    ]
    if stderr_path is not None:
        with stderr_path.open("wb") as stderr_fp:
            return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=stderr_fp)
    return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_for_cdp_ws(
    debug_port: int,
    timeout_sec: float = 20.0,
    proc: subprocess.Popen[bytes] | None = None,
    stderr_path: Path | None = None,
) -> str:
    deadline = time.time() + timeout_sec
    url = f"http://127.0.0.1:{debug_port}/json/list"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:
            err_tail = ""
            if stderr_path is not None and stderr_path.exists():
                err_tail = stderr_path.read_text(encoding="utf-8", errors="replace")[
                    -1000:
                ]
            raise RuntimeError(
                f"Chromium exited early with code {proc.returncode}: {err_tail}"
            )
        try:
            with opener.open(url, timeout=1.5) as resp:
                pages = json.loads(resp.read().decode("utf-8"))
                for page in pages:
                    if page.get("type") == "page" and page.get("webSocketDebuggerUrl"):
                        return str(page["webSocketDebuggerUrl"])
        except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
            time.sleep(0.2)
    err_tail = ""
    if stderr_path is not None and stderr_path.exists():
        err_tail = stderr_path.read_text(encoding="utf-8", errors="replace")[-1000:]
    raise TimeoutError(
        f"Timed out waiting for Chromium CDP on port {debug_port} | stderr={err_tail}"
    )


class CdpClient:
    def __init__(self, ws: Any) -> None:
        self.ws = ws
        self.next_id = 1
        self.pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self.console_errors: list[str] = []
        self.page_errors: list[str] = []
        self.http_errors: list[str] = []
        self._reader_task = asyncio.create_task(self._reader())

    async def _reader(self) -> None:
        async for raw in self.ws:
            msg = json.loads(raw)
            if "id" in msg:
                fut = self.pending.pop(msg["id"], None)
                if fut and not fut.done():
                    fut.set_result(msg)
                continue
            method = msg.get("method", "")
            params = msg.get("params", {})
            if method == "Runtime.consoleAPICalled" and params.get("type") == "error":
                args = [
                    str(a.get("value", a.get("description", "")))
                    for a in params.get("args", [])
                ]
                self.console_errors.append(" ".join(args))
            elif method == "Runtime.exceptionThrown":
                exc = params.get("exceptionDetails", {})
                self.page_errors.append(str(exc.get("text", "exception")))
            elif method == "Network.responseReceived":
                resp = params.get("response", {})
                status = int(resp.get("status", 0))
                req_url = str(resp.get("url", ""))
                if status >= 400 and not req_url.endswith("/favicon.ico"):
                    self.http_errors.append(f"{status} {req_url}")

    async def send(
        self, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        req_id = self.next_id
        self.next_id += 1
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self.pending[req_id] = fut
        await self.ws.send(
            json.dumps({"id": req_id, "method": method, "params": params or {}})
        )
        res = await asyncio.wait_for(fut, timeout=20.0)
        if "error" in res:
            raise RuntimeError(f"CDP {method} failed: {res['error']}")
        return res.get("result", {})

    async def close(self) -> None:
        self._reader_task.cancel()


def compute_baseline_diff(
    baseline_path: Path, current_path: Path, diff_out_path: Path
) -> dict[str, Any]:
    base_img = Image.open(baseline_path).convert("RGB")
    curr_img = Image.open(current_path).convert("RGB")
    size_mismatch = base_img.size != curr_img.size
    if size_mismatch:
        return {
            "diff_ratio_pct": 100.0,
            "mean_abs_delta": 255.0,
            "size_mismatch": True,
            "baseline_size": list(base_img.size),
            "current_size": list(curr_img.size),
            "diff_image": str(diff_out_path),
        }

    a = np.asarray(base_img, dtype=np.int16)
    b = np.asarray(curr_img, dtype=np.int16)
    delta = np.abs(a - b)
    max_channel = np.max(delta, axis=2)
    changed_mask = max_channel > 8
    diff_ratio_pct = round(float(np.mean(changed_mask) * 100.0), 3)
    mean_abs_delta = round(float(np.mean(delta)), 3)

    vis = (b.astype(np.float32) * 0.35).astype(np.uint8)
    vis[changed_mask] = np.array([255, 48, 128], dtype=np.uint8)
    Image.fromarray(vis, mode="RGB").save(diff_out_path)

    return {
        "baseline": str(baseline_path),
        "diff_image": str(diff_out_path),
        "diff_ratio_pct": diff_ratio_pct,
        "mean_abs_delta": mean_abs_delta,
    }


def build_contact_sheet(screenshots: list[tuple[str, Path]], out_path: Path) -> None:
    if not screenshots:
        return
    thumbs: list[Image.Image] = []
    target_h = 420
    for label, path in screenshots:
        img = Image.open(path).convert("RGB")
        scale = target_h / img.height
        resized = img.resize(
            (max(1, int(img.width * scale)), target_h), Image.Resampling.LANCZOS
        )
        card = Image.new("RGB", (resized.width + 16, target_h + 36), (24, 24, 28))
        card.paste(resized, (8, 28))
        draw = ImageDraw.Draw(card)
        draw.text((10, 8), label, fill=(235, 235, 240))
        thumbs.append(card)
    total_w = sum(t.width for t in thumbs) + 12 * (len(thumbs) + 1)
    sheet = Image.new("RGB", (total_w, target_h + 60), (14, 14, 18))
    x = 12
    for t in thumbs:
        sheet.paste(t, (x, 12))
        x += t.width + 12
    sheet.save(out_path)


async def _run_interaction_steps(
    cdp: CdpClient, steps: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    outcomes: list[dict[str, Any]] = []
    for step in steps:
        action = str(step.get("action", "")).lower()
        if action == "click":
            sel = str(step.get("selector", ""))
            eval_res = await cdp.send(
                "Runtime.evaluate",
                {
                    "expression": f"({DEEP_CLICK_JS})({json.dumps(sel)})",
                    "returnByValue": True,
                },
            )
            val = eval_res.get("result", {}).get("value", {"ok": False})
            outcomes.append({"action": "click", **val})
            await asyncio.sleep(0.25)
        elif action == "fill":
            sel = str(step.get("selector", ""))
            value = str(step.get("value", ""))
            eval_res = await cdp.send(
                "Runtime.evaluate",
                {
                    "expression": f"({DEEP_FILL_JS})({json.dumps(sel)}, {json.dumps(value)})",
                    "returnByValue": True,
                },
            )
            val = eval_res.get("result", {}).get("value", {"ok": False})
            outcomes.append({"action": "fill", **val})
            await asyncio.sleep(0.15)
        elif action == "assert_text":
            expected = str(step.get("text", ""))
            eval_res = await cdp.send(
                "Runtime.evaluate",
                {
                    "expression": f"({ASSERT_TEXT_JS})({json.dumps(expected)})",
                    "returnByValue": True,
                },
            )
            val = eval_res.get("result", {}).get("value", {"ok": False})
            outcomes.append({"action": "assert_text", **val})
        elif action == "wait":
            ms = int(step.get("ms", 200))
            await asyncio.sleep(max(0.05, ms / 1000.0))
            outcomes.append({"action": "wait", "ms": ms, "ok": True})
        else:
            outcomes.append({"action": action, "ok": False, "error": "unknown action"})
    return outcomes


async def run_smoke(
    url: str,
    viewports: list[dict[str, Any]],
    out_dir: Path,
    min_luma_std: float,
    baseline_dir: Path | None,
    max_diff_pct: float | None,
    dist_dir: Path | None = None,
    update_baseline: bool = False,
    strict_baseline: bool = False,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    chromium_bin = find_chromium()
    debug_port = find_free_port("127.0.0.1")
    user_data_dir = tempfile.mkdtemp(prefix="visual-smoke-")
    stderr_log = Path(user_data_dir) / "chromium-stderr.log"
    proc = launch_chromium(
        chromium_bin, debug_port, user_data_dir, stderr_path=stderr_log
    )
    results: list[dict[str, Any]] = []
    shots: list[tuple[str, Path]] = []

    try:
        ws_url = wait_for_cdp_ws(debug_port, proc=proc, stderr_path=stderr_log)
        async with websockets.connect(ws_url, max_size=32 * 1024 * 1024) as ws:
            cdp = CdpClient(ws)
            await cdp.send("Page.enable")
            await cdp.send("Runtime.enable")
            await cdp.send("Network.enable")

            for vp in viewports:
                name = str(vp["name"])
                width = int(vp["width"])
                height = int(vp["height"])
                dpr = float(vp.get("dpr", 2.0))
                wait_ms = int(vp.get("wait_ms", 600))
                is_mobile = width < 600
                target_url = (
                    urllib.parse.urljoin(url, str(vp["path"]))
                    if vp.get("path")
                    else url
                )

                await cdp.send(
                    "Emulation.setDeviceMetricsOverride",
                    {
                        "width": width,
                        "height": height,
                        "deviceScaleFactor": dpr,
                        "mobile": is_mobile,
                    },
                )
                await cdp.send("Page.navigate", {"url": target_url})
                ready_deadline = time.time() + 8.0
                page_ready = False
                while time.time() < ready_deadline:
                    r_res = await cdp.send(
                        "Runtime.evaluate",
                        {
                            "expression": "location.href !== 'about:blank' && document.readyState === 'complete'",
                            "returnByValue": True,
                        },
                    )
                    if r_res.get("result", {}).get("value") is True:
                        page_ready = True
                        break
                    await asyncio.sleep(0.05)
                await asyncio.sleep(max(0.2, wait_ms / 1000.0))

                clicked_steps: list[dict[str, Any]] = []
                for sel in vp.get("click_selectors", []):
                    eval_res = await cdp.send(
                        "Runtime.evaluate",
                        {
                            "expression": f"({DEEP_CLICK_JS})({json.dumps(sel)})",
                            "returnByValue": True,
                        },
                    )
                    clicked_steps.append(eval_res.get("result", {}).get("value", {}))
                    await asyncio.sleep(0.35)

                step_outcomes = await _run_interaction_steps(cdp, vp.get("steps", []))
                clicks_failed = any(not bool(c.get("ok", False)) for c in clicked_steps)
                steps_failed = (
                    clicks_failed
                    or (not page_ready)
                    or any(not bool(s.get("ok", False)) for s in step_outcomes)
                )

                probe_res = await cdp.send(
                    "Runtime.evaluate",
                    {"expression": LAYOUT_PROBE_JS, "returnByValue": True},
                )
                probe = probe_res.get("result", {}).get("value", {})

                shot = await cdp.send("Page.captureScreenshot", {"format": "png"})
                raw_png = base64.b64decode(shot["data"])
                shot_path = out_dir / f"{name}.png"
                shot_path.write_bytes(raw_png)
                shots.append((f"{name} ({width}x{height})", shot_path))

                img = Image.open(io.BytesIO(raw_png)).convert("L")
                luma_std = round(float(np.std(np.asarray(img, dtype=np.float32))), 2)
                blank_frame = luma_std < min_luma_std

                diff_info: dict[str, Any] | None = None
                diff_exceeded = False
                baseline_missing = False
                baseline_updated = False
                if baseline_dir is not None:
                    base_file = baseline_dir / f"{name}.png"
                    if update_baseline:
                        baseline_dir.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(shot_path, base_file)
                        baseline_updated = True
                    elif base_file.is_file():
                        diff_path = out_dir / f"{name}-diff.png"
                        diff_info = compute_baseline_diff(
                            base_file, shot_path, diff_path
                        )
                        shots.append(
                            (f"{name} DIFF ({diff_info['diff_ratio_pct']}%)", diff_path)
                        )
                        if (
                            max_diff_pct is not None
                            and diff_info["diff_ratio_pct"] > max_diff_pct
                        ):
                            diff_exceeded = True
                    else:
                        baseline_missing = True

                results.append(
                    {
                        "name": name,
                        "url": target_url,
                        "viewport": f"{width}x{height}",
                        "dpr": dpr,
                        "chrome_error": bool(probe.get("chromeError", False)),
                        "overflow": bool(probe.get("overflow", False)),
                        "scroll_width": probe.get("scrollWidth", 0),
                        "inner_width": probe.get("innerWidth", 0),
                        "canvas_count": probe.get("canvasCount", 0),
                        "luma_std": luma_std,
                        "blank_frame": blank_frame,
                        "clicked": clicked_steps,
                        "steps": step_outcomes,
                        "steps_failed": steps_failed,
                        "screenshot": str(shot_path),
                        "baseline_diff": diff_info,
                        "diff_exceeded": diff_exceeded,
                        "baseline_missing": baseline_missing,
                        "baseline_updated": baseline_updated,
                    }
                )

            await cdp.close()
            sheet_path = out_dir / "contact-sheet.png"
            build_contact_sheet(shots, sheet_path)

            passed = (
                len(cdp.console_errors) == 0
                and len(cdp.page_errors) == 0
                and len(cdp.http_errors) == 0
                and all(
                    not r["chrome_error"]
                    and not r["overflow"]
                    and not r["blank_frame"]
                    and not r["diff_exceeded"]
                    and not (strict_baseline and r["baseline_missing"])
                    and not r["steps_failed"]
                    for r in results
                )
            )
            return {
                "schemaVersion": 7,
                "passed": passed,
                "url": url,
                "console_errors": len(cdp.console_errors),
                "page_errors": len(cdp.page_errors),
                "http_errors": len(cdp.http_errors),
                "console_error_details": cdp.console_errors,
                "page_error_details": cdp.page_errors,
                "http_error_details": cdp.http_errors,
                "baseline_updated": update_baseline and baseline_dir is not None,
                "viewports": results,
                "contact_sheet": str(sheet_path),
            }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(user_data_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Universal headless Chromium CDP visual & regression smoke runner (v7.0)."
    )
    parser.add_argument(
        "--dist", type=Path, help="Static build directory to serve on localhost."
    )
    parser.add_argument(
        "--url", type=str, help="Live URL to inspect instead of serving --dist."
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="Optional JSON config with viewports and min_luma_std.",
    )
    parser.add_argument(
        "--out", type=Path, default=Path("/tmp/visual-smoke"), help="Output directory."
    )
    parser.add_argument(
        "--min-luma-std", type=float, default=2.0, help="Blank frame threshold."
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="Optional baseline screenshot dir for pixel diff.",
    )
    parser.add_argument(
        "--max-diff-pct",
        type=float,
        default=None,
        help="Optional max pixel diff % threshold.",
    )
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="Capture/overwrite baseline PNGs in --baseline directory.",
    )
    parser.add_argument(
        "--strict-baseline",
        action="store_true",
        help="Fail if --baseline is set and any viewport baseline PNG is missing.",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write JSON report.",
    )
    args = parser.parse_args()

    if not args.dist and not args.url:
        parser.error("Must provide either --dist or --url")

    viewports = DEFAULT_VIEWPORTS
    min_luma_std = args.min_luma_std
    max_diff_pct = args.max_diff_pct
    if args.config:
        cfg = json.loads(args.config.read_text(encoding="utf-8"))
        viewports = cfg.get("viewports", viewports)
        min_luma_std = float(cfg.get("min_luma_std", min_luma_std))
        if max_diff_pct is None and cfg.get("max_diff_pct") is not None:
            max_diff_pct = float(cfg["max_diff_pct"])

    server = None
    url = args.url
    try:
        if args.dist:
            if not args.dist.is_dir():
                raise FileNotFoundError(f"dist directory not found: {args.dist}")
            server, url = start_static_server(args.dist.resolve())
        report = asyncio.run(
            run_smoke(
                str(url),
                viewports,
                args.out,
                min_luma_std,
                args.baseline,
                max_diff_pct,
                dist_dir=args.dist.resolve() if args.dist else None,
                update_baseline=args.update_baseline,
                strict_baseline=args.strict_baseline,
            )
        )
        payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(payload, encoding="utf-8")
        print(payload, end="")
        return 0 if report["passed"] else 1
    finally:
        if server:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    sys.exit(main())
