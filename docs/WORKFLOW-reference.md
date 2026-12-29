# Development workflow standard: reference

Version 0.8. Belongs to `WORKFLOW.md`, which holds the rules, and is stored next to it. Read only the section you
need: list the headings with a search for `^## ` and `^### `, then read that range.

| Section | Read it when |
|---|---|
| A, B | a project is set up or upgraded, or a new one starts |
| 4, 7 | a batch review, a critic or an explorer is started (the subagent reads its part itself) |
| 8 | the hooks, the check run or the validation script are set up or behave unexpectedly |
| 9 | the project binding is written |
| 14 | CI is set up |
| C | this standard is changed |

## A. If you are an AI session that was just handed this standard: set up first

Do not start feature work. Tell the owner you are adopting this standard, then do these steps. Steps 2 to 5 do not
depend on each other's result once the commands are known: do them in as few calls as possible.
A project that does not exist yet starts with section B and comes back here.

1. **Store the standard** unchanged in `docs/` of the repository (or the project's docs folder): `WORKFLOW.md`,
   `WORKFLOW-reference.md` and the picture `WORKFLOW.svg`. One copy only (R6).
2. **Inspect the project** to fill the binding (section 9): read `CLAUDE.md`, `README`, build files, `git log -n 20 --oneline`.
   Find: the validation script, or the commands for format, lint, types, build, tests, coverage and static security analysis to put into one (section 8.8); the dependency audit of the ecosystem; the version file; the
   docs that must follow behaviour changes; a knowledge-graph or index tool; the language of UI strings; the design
   system and a command that renders a page to a picture, if the project has a UI.
3. **Copy `dev_standard_hook.py`** from the source folder of the standard to `.claude/hooks/`, unchanged.
4. **Create the validation script** (`validate.py`, unless the owner wants another language) in the project root from section 8.8 and fill its steps with the commands you found.
   Then **create `.claude/dev-standard.json`** from section 8.2. Make sure `.gitignore` ignores `.env` and `.claude/settings.local.json`, and that git does not ignore the rest of `.claude/` (section 8.3).
5. **Register the hooks and the deny rules** in `.claude/settings.json` per section 8.3. Merge into existing entries;
   never overwrite what is already there. Keep the file valid JSON. The versioned file calls `python` without a path; what only this machine needs goes into `.claude/settings.local.json`.
   When upgrading from 0.6: replace standard, reference, picture and hook; remove every hook entry that calls
   `cockpit-hook.py` from the project and the user settings, and delete the data folder `dev-cockpit`
   (`%LOCALAPPDATA%\dev-cockpit`, other systems `~/.local/share/dev-cockpit`) if it exists. An existing validation
   script stays valid; the form of section 8.8 is faster.
   When upgrading from 0.5: also let git ignore `docs/handoff/`.
   When upgrading from 0.4: the same as from 0.5; the configuration stays as it is.
   When upgrading from 0.3: add the missing step names to the validation script, stop ignoring `.claude/` in git, and move machine paths to the local file.
   When upgrading from 0.2, the two entries `git` and `external` are replaced by the one entry `pre`.
   Once H4 is active the owner is asked to allow each of these edits. That is intended.
6. **Add the binding** (section 9) to the project's `CLAUDE.md`, plus one line:
   `Follow docs/WORKFLOW.md for every task. Every subagent prompt starts with the matching block from section 7.`
7. **Run the self-test** from section 8.4. Every case must give the stated result. Fix the setup until they do.
   The last case is `doctor`: it must print `STRUCTURE-OK`. Until it does, H5 keeps development closed.
8. **Opus Plan Mode, once per machine:** run `python install_opusplan.py --check` in the source folder of the standard.
   If it reports gaps, name them to the owner and run it without `--check` after their OK. It serves VS Code, the
   terminal and the desktop app (`Opus-Plan-Mode-einrichten.md`).
9. **Claude for Chrome, once per machine:** check whether the browser extension is installed. If not, open
   https://chromewebstore.google.com/detail/claude/fcoeoabgfenejglbffodgkkbkcdhcgfn in the owner's Chrome. The owner
   adds the extension and signs in; no script does that for them. Without Chrome on the machine, say so and ask first.
10. **Report** to the owner: files created or changed, the check command you chose, anything you could not determine,
   and that hooks apply to new sessions (or after reviewing them in `/hooks`). Then propose the commit (section 5).

## B. A new project: foundation first

Parallel work only pays off on a base that all agents share. Before the first feature, in this order. The owner
confirms steps 1 to 3 together, after the critic has read them in one round (section 4); steps 4 to 6 then run through:

| # | Step | Done when |
|---|---|---|
| 1 | **Spec**: goal, users, what is out of scope, acceptance for the first release. | `docs/spec.md` exists. |
| 2 | **Architecture**: areas, their interfaces, data model, external systems, trust boundaries. One decision record (ADR) per choice that is hard to undo. | `docs/architecture.md` and `docs/adr/0001-<topic>.md` exist. |
| 3 | **Design system** (projects with a UI): tokens for colour, spacing, type and radius, the base components, the page widths to support. | `DESIGN.md` and the token file exist (R15). |
| 4 | **Validation script and CI**: `validate` (default `validate.py`) in the project root runs the steps of section 8.8 (format, lint, types, build, tests, coverage, audit, sast); CI runs all of them (section 14). | The script is green on the empty project. |
| 5 | **Walking skeleton**: the thinnest path through all areas that runs end to end, built by ONE agent. | It starts, the check is green. |
| 6 | **Adopt the standard**: section A. | Self-test passed. |

Only then split work into packages (section 11). Areas and interfaces from step 2 are the cut lines.

## 4. Batch review: prompts and checklists

When the review runs, and what happens with its findings: `WORKFLOW.md` section 4. The subagent gets its prompt block
and the path of this file, and reads the checklists itself; the orchestrator does not load them.

**Batch reviewer**
```
Role: independent reviewer of a batch of commits. You do not edit files.
Input: docs/review-open.md (the entries), <path of the diff file>, the project binding in CLAUDE.md, section 4 of
<path of WORKFLOW-reference.md>. You run no commands; the diff file is complete. Read the diff by area, not file by file; open other code only to settle a finding.
Walk the code checklist for the whole diff, the security checklist for entries marked "security:", the design
checklist for entries marked "design:" with the rendered pictures and approved mockups you are given.
Judge the diff on its own merits; do not assume it is correct.
Output: findings as "[high|medium|low] file:line  problem" each with a "proposed fix" line, most severe first. Then one
line naming what you could not judge. No praise, no summary of the diff.
```

### 4.1 Code checklist

- Correctness: edge cases, empty input, error paths, concurrency, data loss.
- Seams between packages that were built at the same time: same assumptions on both sides of each contract?
- Reuse: does an equivalent already exist (R1, R6)? Two packages may have built the same helper.
- Tests: new behaviour covered, nothing weakened, skipped or deleted. Every `CHECK-NOTE` is justified or a finding.
- Engineering rules (section 15) and dead code.
- Docs, manual, version and changelog follow the behaviour.
- An entry of the list without `security:` although the diff touches one of its triggers is a high finding.

### 4.2 Security checklist

- **Input**: validated where it enters (type, length, range, allow-list)? Queries parameterized; nothing from input
  reaches a shell, an `eval`, a template or a file path unchecked.
- **Paths**: a path built from input is normalized and proven to stay under its base folder.
- **Access**: every route, action and file reachable only by those meant to, checked on the server.
- **Secrets and output**: none in the diff, logs or error messages; output shown in a page is encoded.
- **Dependencies**: R13 followed. The steps `audit` and `sast` ran (`validate.py all`).
- **Data**: personal or company data stored and sent only as far as needed (R14, GDPR Article 25).
- **Destructive paths**: confirmed, bounded, cannot run on the wrong target.
- **The session itself**: nothing weakens hooks, settings, checks or `ignore` lists (H4).
- **Code reachable from outside**: also walk the OWASP Top 10 categories.

Company frame for mapping: NIS2 and ISO/IEC 27001. This standard does not replace the company's own requirements.

### 4.3 Design checklist

- Tokens only; spacing and sizes sit on the scale. Existing components reused, a new one justified and documented.
- The page matches its approved mockup and looks like its neighbours: headings, button order, tables, icons, wording.
- States: empty, loading, error, long text, many items, no permission. Nothing overflows at the binding's widths.
- Contrast, visible focus, labels on inputs, keyboard reachable. UI strings in the binding's language.

### 4.4 The critic

```
Role: independent critic of a document before it is built. You do not edit files.
Input: the document, the task, the project binding, section 4.4 of <path of WORKFLOW-reference.md>. You may read code.
Check every claim that the plan depends on against the code. Security is not your scope.
Output: READY, READY-WITH-EDITS or NOT-READY; findings as "[high|medium|low] section or file:line  problem" each with
a "required edit" line.
```
- Does each step do what it says, also at the edges? Is the order buildable, each step green on its own?
- For a migration: is there a way back, and what happens to existing data?
- Over-built (R7) or under-built: a missing step, a file that `Touches` does not name?
- Could packages that the plan runs one after the other run at the same time?

## 7. Further prompt block

"All roles" and "Builder" stand in `WORKFLOW.md`, reviewer and critic in section 4.

**Explorer** (small model)
```
Role: read-only explorer. Answer the question with the files and lines that settle it.
Use the index the binding names first. Read excerpts, not whole files.
If you read anything from outside the repository, report only, change nothing.
Output: the answer, the evidence as file:line, what you could not find.
```

## 8. Hooks

### 8.1 `.claude/hooks/dev_standard_hook.py`

The code is the file `dev_standard_hook.py` in the source folder of the standard; a project carries an unchanged copy at this path.
Python 3.8 or newer, standard library only. `tests/run.py` in the source folder tests the source or a copy:
`python tests/run.py <path to the copy>`.

### 8.2 `.claude/dev-standard.json`

```json
{
  "check": "{python} validate.py",
  "ignore": ["docs/*", "*.md"],
  "secret_ignore": [],
  "design": { "files": ["*.css", "*.html"], "allow": ["<path of the token file>"] }
}
```

- `check`: **one script in the repository, not a long command line.** It is always called `validate`, in the language the project chooses (section 8.8). The default is `validate.py`
  in the project root, so the value is `{python} validate.py`; `{python}` stands for the interpreter that runs the hook, so the versioned
  file names no machine path. Write `{python}` without quotes; the hook adds them. The script runs the quick steps of section 8.8, even when one fails, prints one line per step, and exits
  non-zero when any step failed. CI (section 14) and the batch review call the same script with `all`, which adds the slow steps. Nothing is ready to commit before it is green (section 5). A project that already has
  such an entry point under another name keeps it (R6).
- `ignore`: project-relative globs whose changes do not need a check run. Files named here can be written while a run is going.
- `secret_ignore`: globs the secret scan skips, for example test fixtures with fake keys. Keep it short.
- `design`: leave it out when the project has no UI. `files` are scanned for raw colour values, `allow` names the token
  file(s) where raw values belong. An optional `"pattern"` replaces the built-in regular expression.
- `"check": null` opts a project out of H3. Only the owner sets it (H4).

### 8.3 `.claude/settings.json` (merge into existing entries)

`.claude/settings.json`, `.claude/dev-standard.json` and `.claude/hooks/` are **versioned with the project**: every clone gets the
same guards, and a change to them is reviewed like code (H4, section 12). `<PYTHON>` is `python` there (or `python3`),
without a path. Whatever belongs to one machine, an absolute interpreter path, personal hooks, personal permissions,
goes into `.claude/settings.local.json`, which git ignores. Claude Code merges both files. The four hooks of this standard are registered in the versioned file; `doctor` counts only that one,
because a registration in the local or the user-level file would not reach a clone.
A permission allow-list in the versioned file holds read-only and check commands only. Commands that change,
install or publish stay off it, so each of them asks the owner.

```json
{
  "permissions": {
    "deny": ["Read(./.env)", "Read(./**/.env)"]
  },
  "hooks": {
    "SessionStart": [
      { "hooks": [{ "type": "command", "command": "<PYTHON> \"$CLAUDE_PROJECT_DIR/.claude/hooks/dev_standard_hook.py\" start", "timeout": 15 }] }
    ],
    "PreToolUse": [
      { "matcher": "Read|Write|Edit|NotebookEdit|Bash|PowerShell",
        "hooks": [{ "type": "command", "command": "<PYTHON> \"$CLAUDE_PROJECT_DIR/.claude/hooks/dev_standard_hook.py\" pre", "timeout": 15 }] }
    ],
    "PostToolUse": [
      { "matcher": "Write|Edit|NotebookEdit",
        "hooks": [{ "type": "command", "command": "<PYTHON> \"$CLAUDE_PROJECT_DIR/.claude/hooks/dev_standard_hook.py\" dirty", "timeout": 10 }] }
    ],
    "Stop": [
      { "hooks": [{ "type": "command", "command": "<PYTHON> \"$CLAUDE_PROJECT_DIR/.claude/hooks/dev_standard_hook.py\" stop", "timeout": 20 }] }
    ]
  }
}
```

If the shell on the machine does not expand `$CLAUDE_PROJECT_DIR`, use the absolute path of the script instead.
`start` tells a new session what the project folder lacks (H5). `pre` runs the command log, H1, H2, H5, H4 and R12 in one process.

### 8.4 Self-test

The full test suite is `python tests/run.py <path to the hook>` in the source folder of the standard. The lines below
are the short form for a machine that has only the project. Run from the project root. `S` stands for the script path. Expected result in brackets: an exit code, or `ask`, which
means exit code 0 and a JSON answer on stdout that contains `"permissionDecision": "ask"`.

```
echo {"tool_input":{"command":"git commit -m x"}}          | <PYTHON> S git       [2]   (no Conventional Commits title)
echo {"tool_input":{"command":"git commit -m 'fix: accept empty input'"}} | <PYTHON> S git [ask]   (in the project folder, without uncommitted changes)
echo {"tool_input":{"command":"git commit --amend -m 'fix: a'"}} | <PYTHON> S git  [2]
echo {"tool_input":{"command":"git -C repo push"}}         | <PYTHON> S git       [0]
echo {"tool_input":{"command":"git push -f"}}              | <PYTHON> S git       [2]
echo {"tool_input":{"command":"git push origin :old"}}     | <PYTHON> S git       [2]   (deletes a branch on the remote)
echo {"tool_input":{"command":"git add -A"}}               | <PYTHON> S git       [2]
echo {"tool_input":{"command":"git add src/a.py"}}         | <PYTHON> S git       [ask]
echo {"tool_input":{"command":"git add src"}}              | <PYTHON> S git       [2]   (a folder, not a file)
echo {"tool_input":{"command":"git add src/a.py; git commit -m 'fix: a'"}} | <PYTHON> S git [ask]   (the combined form)
echo {"tool_input":{"command":"git add src/a.py; git commit -m 'fix: a'; git push"}} | <PYTHON> S git [2]
echo {"tool_input":{"command":"git commit -m 'fix: a' --amend"}} | <PYTHON> S git  [2]
echo {"tool_input":{"command":"git reset --soft HEAD~1"}}  | <PYTHON> S git       [2]
echo {"tool_input":{"command":"git revert HEAD"}}          | <PYTHON> S git       [2]
echo {"tool_input":{"command":"git status --short"}}       | <PYTHON> S git       [0]
echo {"tool_input":{"command":"git log --grep=commit"}}    | <PYTHON> S git       [0]
echo {"tool_input":{"command":"git restore src/a.py"}}     | <PYTHON> S git       [2]
echo {"tool_input":{"command":"git checkout -- src/a.py"}} | <PYTHON> S git       [2]
echo {"tool_input":{"command":"git checkout -b feature"}}  | <PYTHON> S git       [0]
echo {"tool_input":{"command":"git stash"}}                | <PYTHON> S git       [2]
echo {"tool_input":{"command":"git stash list"}}           | <PYTHON> S git       [0]
echo {"tool_input":{"command":"git branch -D old"}}        | <PYTHON> S git       [2]
echo {"tool_input":{"command":"gh pr create --fill"}}      | <PYTHON> S git       [2]
echo {"tool_input":{"file_path":"J:\\x\\a.txt"}}           | <PYTHON> S external  [2]   (Windows)
echo {"tool_input":{"command":"ls J:\\x"}}                 | <PYTHON> S external  [0]
echo {"tool_input":{"command":"rm J:\\x\\a.txt"}}          | <PYTHON> S external  [2]   (Windows)
echo {"tool_input":{"command":"cp a.txt J:\\x\\"}}         | <PYTHON> S external  [2]   (Windows)
echo {"tool_input":{"command":"cp J:\\x\\a.txt ."}}        | <PYTHON> S external  [0]
echo {"tool_input":{"file_path":"/media/u/x/a.txt"}}       | <PYTHON> S external  [2]   (Linux)
echo {"tool_input":{"command":"rm /mnt/x/a.txt"}}          | <PYTHON> S external  [2]   (Linux)
echo {"tool_input":{"command":"cat /mnt/x/a.txt"}}         | <PYTHON> S external  [0]
echo {"tool_input":{"file_path":"C:\\p\\.env"}}            | <PYTHON> S guard     [2]
echo {"tool_input":{"file_path":"C:\\p\\.env.example"}}    | <PYTHON> S guard     [0]
echo {"tool_input":{"command":"cat .env"}}                 | <PYTHON> S guard     [2]
echo {"tool_input":{"file_path":".claude/settings.json"}}  | <PYTHON> S guard     [ask]
echo {"tool_input":{"command":"rm .claude/dev-standard.json"}} | <PYTHON> S guard [ask]
echo {"tool_input":{"file_path":"src/a.py"}}               | <PYTHON> S guard     [0]
echo {"tool_input":{"command":"git push"}}                 | <PYTHON> S pre       [0]
echo this is not json                                      | <PYTHON> S pre       [2]   (fail closed)
<PYTHON> S doctor                                                                [0]   prints STRUCTURE-OK
```

Then the commit gate: with an uncommitted change and no check run, `git commit -m 'fix: a'` gives [2]; after a green
check run it gives [ask], also for a second commit of the files the same run covered; after a further change [2] again.

Then the Stop path: edit a non-ignored file and end the turn (passes). Start `<PYTHON> S check` with a failing check
and end the turn (blocks). Edit again and end the turn (passes, the result no longer belongs to the files).

### 8.5 Running the checks

**One run per batch**, after the packages are integrated: start `<PYTHON> .claude/hooks/dev_standard_hook.py check` from
the project root **in the background**, with its output in a log file in the scratchpad. The last line is
`CHECK-EXIT <code>`. Green: read only that line and the `CHECK-NOTE` lines. Red: read the failing step, not the whole log.
Targeted tests may run in the foreground at any time.

A run covers the files as they were when it started. All commits made from these files need no further run. A change to
a file outside the `ignore` list, also while the run is going, makes a new run necessary for the commit.

Before the project's command the runner scans the added lines of the uncommitted change itself:

| Line in the output | Meaning | Effect |
|---|---|---|
| `CHECK-FAIL R12 file:line` | looks like a secret: private key, access token, hard-coded credential | run fails (exit 3). Remove it and tell the owner, who rotates it. The value is never printed. |
| `CHECK-FAIL R15 file:line` | raw colour value outside the token file (only with `design` in the config) | run fails (exit 3). Use a token. |
| `CHECK-NOTE file:line` | a check is switched off: `noqa`, `type: ignore`, `eslint-disable`, `@ts-ignore`, a skipped test, `#pragma warning disable` | run does not fail. The handover names it, the batch review judges it. |

### 8.6 The command log

Every Bash and PowerShell command of a session is appended, before it runs, to a local file with time, session id and
the command text: `%LOCALAPPDATA%\dev-standard\logs\<project>-<id>.jsonl` (other systems: `~/.local/state/dev-standard/logs/`).
It is never written into the repository and never onto an external drive. It answers "what did the session run"
after the fact. It is not rotated; the owner deletes old files.

### 8.7 Limits to know

- H5 is enforced by the project's own hooks. In a folder where nothing is installed yet, nothing can block; there the
  owner hands the session the standard, and section A is the first thing it does. A user-level start hook (8.8) closes that gap.

- The hooks are a guard rail against mistakes, not a wall against intent. H1, H2, H4 and R12 read the **command text**:
  a script that the command starts is not seen. The file-tool checks (Write, Edit, Read) are exact.
- H2 on Linux knows the folders `/media`, `/run/media`, `/mnt` and gvfs, and the network file systems in the mount table
  (nfs, cifs, sshfs and the like). A local disk mounted anywhere else counts as a system disk. Links are followed in
  file-tool paths and absolute command words, not in relative ones: `cd /mnt/x; rm a.txt` is not seen, and neither is
  `cd J:\; del a.txt` on Windows. Only the write verbs, redirects and copy commands the hook knows count as writes;
  `rsync`, `dd`, `chmod`, `unzip -d` or `cp -t <folder>` are not among them.
- H3 compares the git state (path, size, time of every uncommitted file). A file changed by a shell command **while** a
  check is running counts as checked for H3; the commit gate of H1 does not accept such a run. Without git, H3 only sees edits made through the Write, Edit and NotebookEdit tools.
- A check command that rewrites tracked files changes the git state itself; put such paths into `ignore`.
- A file that was committed or set back to its committed state leaves the list the commit gate compares. Setting a
  file back through the shell after a green run is therefore not noticed.
- Nothing reports unchecked changes at the end of a turn: they show in the handover and stop at the commit gate.
- After three blocked attempts H3 lets the turn end and tells the owner instead.
- If the Python interpreter named in `settings.json` is missing, no hook runs at all. Section 14 is the answer to that.
- `git checkout <ref> <file>` without `--` overwrites a file and is not recognized by H1.
- H1 reads git as an allow list of plain calls. What it cannot read it blocks, which also hits harmless shell
  commands that carry the word git as text. A wrapper script or another program that calls git is not seen, and
  neither is a program name that is assembled by the shell.
- The validation script itself is not a guarded file: a change that weakens a step is visible in the diff the
  owner confirms, and the batch review checks for it.
- In the combined form with `;` the commit runs even when the `git add` before it failed, and then takes what
  was staged earlier. With `&&` it does not run. The question to the owner names the files of the call
  and files that are already staged.
- H1 checks the form of a commit and the state of the validation run. It cannot see which reviews are owed or what
  the owner approved in the chat: the question it raises for `git add` and `git commit` is where the owner checks that.
  A permission mode that answers such questions by itself (`auto`, `bypassPermissions`, `dontAsk`) has no human gate.
  The hook reads `permission_mode` from the call and, in those modes, turns every question into a block, so nothing
  that needs the owner passes unseen. Auto mode is therefore allowed as a default; for a commit or another guarded
  step the owner switches to the default mode.

### 8.8 The validation script and the setup gate

The validation script in the project root is the one entry point for "is this ready to commit". **Its name is always
`validate`; the language is the project's choice**: `validate.py` is the default and is shown here, `validate.sh`,
`validate.bat`, `validate.cmd` or `validate.ps1` are just as valid. One per project (R6). The contract below the code
holds for every language; `"check"` in `.claude/dev-standard.json` then calls that file
(for example `bash validate.sh` or `validate.bat`).

```python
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
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.abspath(__file__))
PY = '"%s"' % sys.executable
TAIL = 60  # lines of a failed step that are printed
SLOW = ("coverage", "audit", "sast")

# (name, command run from the project root)  or  (name, None, why this project has no such step).
# The names structure, format, lint, types, build, tests, coverage, audit and sast must all appear. Steps that use
# each other's output or write to the same files stand in different waves.
WAVES = [
    [
        ("structure", PY + " .claude/hooks/dev_standard_hook.py doctor"),
        ("format", "<command that reports drift and rewrites nothing>"),
        ("lint", "<command>"),
        ("types", "<command>"),
        ("audit", "<scan of the dependencies for known vulnerabilities>"),
        ("sast", "<static security analysis of the project's own code>"),
    ],
    [("build", None, "<reason, for a step this project does not have>")],
    [("tests", "<command, with the parallel option of the test runner>")],
    [("coverage", "<command that fails below the floor the project sets>")],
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
```

Rules for the script:
- **`structure` is in the first wave** and runs the hook's `doctor`. A folder that is not complete can never be green.
- The step names `format`, `lint`, `types`, `build`, `tests`, `coverage`, `audit` and `sast` always appear, each with a command
  or with `None` and the reason; `doctor` looks for each name as a quoted label (`"format"`), in any language. `format` reports drift and never rewrites. `coverage` fails
  below a floor the project sets; when the test command measures it, the step says so as its reason. `audit` scans the
  dependencies for known vulnerabilities, `sast` analyses the project's own code for security defects.
  More steps with project names are fine (migrations, design lint of a framework).
- A step that is red on the existing code when it is introduced is entered with `None` and the measured number of findings
  as its reason, and the owner decides when it becomes binding. It is never left out and never weakened silently.
- Every step runs even after a failure, prints one `VALIDATE <step> ok|FAILED` line, and the last line starts with
  `VALIDATE RESULT green` or `VALIDATE RESULT red: <steps>`. Exit code 0 only when all are green. Output of green
  steps is not printed: whoever reads the log pays for every line.
- The slow steps `coverage`, `audit` and `sast` run with `all`: in CI and before the batch review. Without CI the
  orchestrator starts `validate.py all` in the background together with the batch review. A project whose slow steps
  take a few seconds empties `SLOW`.
- Runs without installing anything first (the Python form: stdlib only), started from any folder, no questions, no window, no writes to tracked files, nothing sent anywhere.
- Named steps (`validate tests`) are for the builder's quick loop. Only a run started by the hook's `check` counts for the commit.
- A script that does not sit in the project root is named with `"validate": "<path>"` in `.claude/dev-standard.json`.

What `doctor` requires before development may start (H5):

| Item | Requirement |
|---|---|
| git | the folder is a git repository |
| `docs/WORKFLOW.md` | present, and its version equals the hook's version |
| `WORKFLOW-reference.md` | next to it, with the same version |
| `WORKFLOW.svg` | next to it |
| `CLAUDE.md` | contains the project binding and points to `docs/WORKFLOW.md` |
| `.claude/dev-standard.json` | valid, with `check`, and `check` calls the validation script |
| `validate.*` | exactly one in the project root, in any language; it runs `doctor` and names the eight steps |
| `.claude/settings.json` | the versioned file registers the hooks `start`, `pre`, `dirty`, `stop` |
| `.claude/` | git does not ignore `settings.json`, `dev-standard.json` and the hook |
| `.gitignore` | ignores `.env`, `.claude/settings.local.json` and the handoff folder `docs/handoff/` |
| token file | exists, when `design.allow` names one |

While an item is missing, only setup files can be edited: `docs/`, `CLAUDE.md`, `README`, `DESIGN.md`, `validate.*`,
`.gitignore`, `.claude/`. `doctor` prints one `STRUCTURE-FAIL <item>: <how to fix it>` line per gap.

**First start in a folder that has nothing yet.** Once per machine: the folder where the owner keeps this standard also
holds the hook as a file, `dev_standard_hook.py`, next to `WORKFLOW.md` and this file. Its `start` is registered under `SessionStart`
in the user-level `~/.claude/settings.json`, with the absolute path of that file. A new session in a folder without
its own hook is then told, before it does anything, that the folder is not set up and where the standard is.
In a folder that has its own hook the user-level one stays silent, unless the project's hook, standard or picture
differ from the files in that source folder: then it prints one `DEV STANDARD DRIFT` line per file, and the session
tells the owner instead of updating anything by itself (section C). Line endings do not count as a difference. It only informs; the blocking part (H5) arrives
with the project's own hooks, which section A installs.

## 9. Project binding (template)

Each project adds this to its own `CLAUDE.md`. Under 25 lines; it is loaded in every session, so every line counts.

```
## Project binding
check:       <same command as in .claude/dev-standard.json; which steps have no tool and why>
architecture: <document that describes the units, their contracts and boundaries (R20), or "none yet">
version:     <file that carries MAJOR.MINOR.PATCH and what raises it (R19), or "none">
docs:        <docs, manual and changelog files to update when behaviour changes>
index:       <knowledge graph or search command to try first, or "none">
ui language: <language of user-visible strings; code and comments stay English>
design:      <design system document and token file, or "none" (no UI)>
render:      <command that renders a page to a picture file without showing a window, the widths, or "none">
shared:      <files only the orchestrator edits during a parallel build>
cut lines:   <areas that can be built at the same time without sharing a file>
secrets:     <where secrets live (never in the repository) and how code gets them>
models:      <which model does what (R16), and where it is set>
local rules: <anything specific: restart a server after a change, forbidden folders, ...>
```

## 14. Second line: CI

Local hooks stop mistakes on one machine. They do not run when the interpreter is missing, in another tool, or for a
colleague who has not set them up. Every repository whose remote offers CI gets both of these, and the main branch
accepts only changes whose run is green:

1. the workflow below. It runs the same `validate` as the local check, with `all`, and so carries the slow steps that
   a local run leaves out;
2. an automated dependency update (second template). A human merges its pull requests, after a green run and a look
   at each bump: green proves that the steps ran, not that the bump is harmless (R13).

The CI configuration is reviewed like security-relevant code (section 12). Its rules:
- every action is pinned to a full commit SHA, not to a tag;
- `permissions` start read-only, and a job gets only what it needs;
- checkout sets `persist-credentials: false`;
- credentials for private sources are short-lived and scoped to the one step that needs them;
- `pull_request_target` is not used;
- a red run on the main branch is fixed before the next task starts.

On another CI platform the equivalent controls apply.

```yaml
# .github/workflows/check.yml (template; the check command of .claude/dev-standard.json with "all", {python} written as python)
name: check
on: [push, pull_request]
permissions:
  contents: read
jobs:
  check:
    runs-on: <runner>
    steps:
      - uses: actions/checkout@<full commit SHA of the release in use>
        with:
          persist-credentials: false
      - run: <check command with all steps, normally: python validate.py all>
```

```yaml
# .github/dependabot.yml (template)
version: 2
updates:
  - package-ecosystem: "<pip | npm | nuget | ...>"
    directory: "/"
    schedule:
      interval: "weekly"
  - package-ecosystem: "github-actions"
    directory: "/"
    schedule:
      interval: "weekly"
```

Branch protection on the main branch requires the job. The AI does not change workflow files or branch rules
without the owner (R9). A project whose check needs software a hosted runner does not have (a licensed product, a
local installation) says so in the binding and uses a runner of its own, or stays local and says that in the handover.
Until CI exists, the handover says under Evidence that the check ran locally only.

## C. Changing this standard

The standard is a project of its own: a git repository with `WORKFLOW.md`, this file, the picture, the hook, the Opus
Plan Mode (`install_opusplan.py`, `opusplan/`, `agents/`), `tests/` and `CHANGELOG.md`.

- A change is made in the source first and then copied unchanged into each project. A project never edits its copies.
  The user-level start hook reports a project whose copies differ from the source.
- A new rule enters **on trial**: in one project, and marked as a trial in the changelog. After three tasks or two
  weeks the owner decides: keep, change or drop.
- Every change to the hook is tested with `python tests/run.py`. Several changes are bundled into one version, and one
  review with the security checklist (4.2) reads them before that version is copied into projects.
- The changelog records what changed with each version. `WORKFLOW.md` and this file describe only what holds (R18).
