#!/usr/bin/env python3
"""
Fails on lint findings beyond the ones the code base already carries.

``ruff check`` reports findings in older code, so it cannot be a gate as it is.
This compares the number of findings per file and rule with a recorded baseline:
new findings fail, and nothing has to be switched off to get there.

    .venv/bin/python scripts/lint.py            check
    .venv/bin/python scripts/lint.py --update   record the current findings
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = Path(__file__).resolve().with_name("lint-baseline.json")


def findings() -> tuple[Counter[str], list[str]]:
    """
    Runs ruff over the project.

    Returns:
        tuple[Counter[str], list[str]]: Number of findings per "file rule", and
            one readable line per finding.

    Raises:
        RuntimeError: When ruff did not run.
    """

    done = subprocess.run(
        [sys.executable, "-m", "ruff", "check", ".", "--output-format", "json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode not in (0, 1):
        raise RuntimeError(done.stderr.strip() or "ruff failed")
    counted: Counter[str] = Counter()
    lines: list[str] = []
    for item in json.loads(done.stdout):
        name = Path(item["filename"]).resolve().relative_to(ROOT).as_posix()
        key = f"{name} {item['code']}"
        counted[key] += 1
        lines.append(f"{key} line {item['location']['row']}: {item['message']}")
    return counted, lines


def main() -> int:
    """
    Checks against the baseline, or records it.

    Returns:
        int: 0 when there is nothing new.
    """

    counted, lines = findings()
    if "--update" in sys.argv[1:]:
        BASELINE.write_text(json.dumps(dict(sorted(counted.items())), indent=2) + "\n", encoding="utf-8")
        print(f"Recorded {sum(counted.values())} findings.")
        return 0
    known = Counter(json.loads(BASELINE.read_text(encoding="utf-8")))
    new = counted - known
    for line in lines:
        if line.split(" line ")[0] in new:
            print(line)
    print(f"{sum(new.values())} new findings.")
    return 1 if new else 0


if __name__ == "__main__":
    sys.exit(main())
