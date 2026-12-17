#!/usr/bin/env python3
"""BASH_ENV-immune Cloud Sandbox Bootstrap Entrypoint (v7.0).

Launches `bootstrap-sandbox.sh` with `BASH_ENV` stripped from the child
environment so sandbox `.bashrc` hooks cannot stall startup or drift cwd,
while avoiding shell-prefix policy blocks.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    script_path = Path(__file__).resolve().parent / "bootstrap-sandbox.sh"
    if not script_path.is_file():
        print(f"ERROR: missing bootstrap script: {script_path}", file=sys.stderr)
        return 1

    env = dict(os.environ)
    env.pop("BASH_ENV", None)
    env["BASH_ENV"] = ""
    result = subprocess.run(["bash", str(script_path), *args], env=env, check=False)
    return int(result.returncode)


if __name__ == "__main__":
    sys.exit(main())
