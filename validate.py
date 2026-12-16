#!/usr/bin/env python3
"""Project validation: the one entry point for "is this ready to commit". Python 3.8+, stdlib only.

  python validate.py              the quick steps (what a commit needs)
  python validate.py all          the slow steps as well (CI and the batch review)
  python validate.py tests lint   only the named steps

The steps of one wave run at the same time, the waves one after the other. Every step runs even when another failed.
A green step prints one line, a red one also the end of its output. Exit code 0 only when every step is green.
"""
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.abspath(__file__))
PY = '"%s"' % sys.executable
TAIL = 60  # lines of a failed step that are printed
SLOW = ("coverage", "audit", "sast")

# (name, command run from the project root)  or  (name, None, why this project has no such step).
# The names structure, format, lint, types, build, tests, coverage, audit and sast must all appear. Steps that use
# each other's output or write to the same files stand in different waves.
# Tests must never touch the user's real settings and project list, and need no window.
_ISOLATED = tempfile.mkdtemp(prefix="branchly-validate-")
os.environ["XDG_CONFIG_HOME"] = os.path.join(_ISOLATED, "config")
os.environ["XDG_CACHE_HOME"] = os.path.join(_ISOLATED, "cache")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
VENV = os.path.join(ROOT, ".venv", "Scripts" if os.name == "nt" else "bin", "python")
APP_PY = '"%s"' % VENV if os.path.exists(VENV) else PY

WAVES = [
    [
        ("structure", PY + " .claude/hooks/dev_standard_hook.py doctor"),
        ("format", None, "ruff format reports 99 files on the existing code, ruff 0.16.8, 2026-12-16"),
        ("lint", None, "ruff check reports 46 findings on the existing code, ruff 0.16.8, 2026-12-16"),
        ("types", None, "no type checker among the project's dependencies"),
        ("audit", None, "no vulnerability scanner among the project's dependencies"),
        ("sast", None, "no security analyser beyond the ruff rules counted under lint"),
    ],
    [("build", APP_PY + " -m compileall -q run.py config gitops github_api models services ui")],
    [("tests", APP_PY + " scripts/run_tests.py")],
    [("coverage", None, "no coverage tool among the project's dependencies")],
]


def run(step):
    """(name, passed, text to print)"""
    name, cmd = step[0], step[1]
    if cmd is None:
        return name, True, "VALIDATE %-10s none (%s)" % (name, step[2])
    start = time.time()
    res = subprocess.run(cmd, shell=True, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    took = time.time() - start
    if res.returncode == 0:
        return name, True, "VALIDATE %-10s ok  (%.0f s)" % (name, took)
    tail = res.stdout.decode("utf-8", "replace").splitlines()[-TAIL:]
    return name, False, "\n".join(tail + ["VALIDATE %-10s FAILED, exit %s  (%.0f s)" % (name, res.returncode, took)])


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    args = sys.argv[1:]
    names = [step[0] for wave in WAVES for step in wave]
    unknown = [a for a in args if a != "all" and a not in names]
    if unknown:
        print("VALIDATE unknown step(s): " + ", ".join(unknown))
        return 2
    wanted = names if "all" in args else args or [n for n in names if n not in SLOW]
    failed = []
    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
        for wave in WAVES:
            for name, passed, text in pool.map(run, [step for step in wave if step[0] in wanted]):
                print(text, flush=True)
                if not passed:
                    failed.append(name)
    left = [n for n in names if n not in wanted]
    note = " (not run: %s)" % ", ".join(left) if left else ""
    print("VALIDATE RESULT " + ("red: " + ", ".join(failed) if failed else "green") + note)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
