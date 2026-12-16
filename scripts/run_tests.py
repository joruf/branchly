#!/usr/bin/env python3
"""
Runs every test module in a process of its own, several at a time.

In one shared process the windows of earlier tests stay alive, and a test that
restyles the whole application then takes longer than anybody waits. Each
process also gets its own configuration folder, so no test can reach the user's
real settings or project list.

    .venv/bin/python scripts/run_tests.py
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIMEOUT_SECONDS = 600
TAIL_LINES = 60


def run_module(path: Path) -> tuple[str, bool, int, str]:
    """
    Runs one test module.

    Args:
        path: The test file.

    Returns:
        tuple[str, bool, int, str]: Module name, whether it passed, how many
            tests ran, and the end of its output.
    """

    name = f"tests.{path.stem}"
    with tempfile.TemporaryDirectory(prefix="branchly-test-") as base:
        env = dict(os.environ)
        env["XDG_CONFIG_HOME"] = os.path.join(base, "config")
        env["XDG_CACHE_HOME"] = os.path.join(base, "cache")
        env["APPDATA"] = os.path.join(base, "config")
        env["LOCALAPPDATA"] = os.path.join(base, "cache")
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            done = subprocess.run(
                [sys.executable, "-m", "unittest", name],
                cwd=ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return name, False, 0, f"timed out after {TIMEOUT_SECONDS} s"
    output = done.stdout.decode("utf-8", "replace")
    counted = re.findall(r"^Ran (\d+) tests?", output, re.MULTILINE)
    # A process that ends without unittest's summary did not finish, whatever it
    # returned.
    passed = done.returncode == 0 and bool(counted)
    ran = int(counted[-1]) if counted else 0
    return name, passed, ran, "\n".join(output.splitlines()[-TAIL_LINES:])


def main() -> int:
    """
    Runs all modules and reports the failed ones.

    Returns:
        int: 0 when every module passed.
    """

    modules = sorted((ROOT / "tests").glob("test_*.py"))
    total = 0
    failed: list[str] = []
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as pool:
        for name, passed, ran, tail in pool.map(run_module, modules):
            total += ran
            if not passed:
                failed.append(name)
                print(f"===== {name} FAILED =====\n{tail}", flush=True)
    print(f"Ran {total} tests in {len(modules)} modules, failed modules: {len(failed)} {' '.join(failed)}")
    return 1 if failed or not modules else 0


if __name__ == "__main__":
    sys.exit(main())
