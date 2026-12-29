#!/usr/bin/env python3
"""Dev workflow standard 0.8: hooks and check runner. Python 3.8+, stdlib only.

  start     SessionStart                                                tells the session what the folder lacks
  pre       PreToolUse   Read|Write|Edit|NotebookEdit|Bash|PowerShell   log, H1, H2, setup gate, H4, R12 in one process
  doctor    run by the validation script as its first step: is the project folder complete?
  dirty     PostToolUse  Write|Edit|NotebookEdit                        bookkeeping for H3
  stop      Stop                                                        H3
  check     started by the AI in the background: built-in scans, then the project's check command
  git | external | guard   the single rules of "pre", kept for the self-test

Exit code 2 blocks; stderr goes to the AI. The PreToolUse rules fail closed: an unreadable payload blocks.
Config: <project>/.claude/dev-standard.json
  {"check": "<command>, {python} = this interpreter" or null, "ignore": ["docs/*", "*.md"],
   "secret_ignore": ["tests/fixtures/*"], "design": {"files": ["*.css"], "allow": ["static/tokens.css"]}}
"""
import fnmatch
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time

VERSION = "0.8"
# Step names every validation script carries, each with a command or with a reason why the project has none.
STEP_NAMES = ("format", "lint", "types", "build", "tests", "coverage", "audit", "sast")
# What is versioned with the project, so that every clone gets the same guards.
VERSIONED = (".claude/settings.json", ".claude/dev-standard.json", ".claude/hooks/dev_standard_hook.py")

# H1 treats git as an allow list. A command that names git must be one of the three commit shapes as a whole, or
# every git call in it must be a plain "git [-C <dir>] <subcommand>" with a subcommand from GIT_KNOWN, and then the
# deny rules below cut the forms of those subcommands that push, rewrite history or discard work. Whatever cannot be
# read that way is blocked: options with values, quoted or computed subcommands, aliases, unknown commands.
GIT = r"(?<![\w.-])(?i:git(?:\.exe)?)(?![\w.\\/-])"
VAL = r"(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s\"'`;&|()]+)"
SAFE = r"(?:[ \t]+(?:-C[ \t]+" + VAL + r"|--no-pager|-P))*"
SUB = GIT + SAFE + r"[ \t]+"
CALL = re.compile(GIT + r"([^\n;&|]*)")
HEAD = re.compile(SAFE + r"[ \t]+([a-z][a-z-]*)(?=[ \t)]|$)")
GIT_KNOWN = frozenset((
    "add", "apply", "blame", "branch", "cat-file", "check-attr", "check-ignore", "checkout", "clean", "commit", "config",
    "count-objects", "describe", "diff", "diff-tree", "fetch", "for-each-ref", "grep", "help", "init", "log", "ls-files",
    "ls-tree", "merge-base", "name-rev", "push", "reflog", "remote", "reset", "rev-list", "rev-parse", "shortlog", "show",
    "show-ref", "stash", "status", "switch", "tag", "var", "version", "worktree"))
GIT_RULES = [
    (SUB + r"push\b[^\n;&|]*\s[\"']?(?:-[a-zA-Z]*[fd]|--(?:delete|mirror|prune|force)|[+:])", "git push that overwrites or deletes on the remote"),
    (SUB + r"reset\b(?!\s+--\s+\S)", "git reset, except 'git reset -- <file>' to unstage"),
    (SUB + r"clean\b(?![^\n;&|]*(?:\s-[a-zA-Z]*n|--dry-run))", "git clean without -n"),
    (SUB + r"(?:checkout|switch)\b[^\n;&|]*(?:\s--(?=\s|$)|\s\.(?=\s|$)|\s-[a-zA-Z]*[fBC]|--discard-changes|--force)",
     "git checkout or switch that discards work or moves a branch"),
    (SUB + r"stash\b(?!\s+(?:list|show)\b)", "git stash"),
    (SUB + r"branch\b[^\n;&|]*\s-[a-zA-Z]*[DfMC]", "git branch -D / -f / -M / -C"),
    (SUB + r"apply\b[^\n;&|]*--(?:index|cached)", "git apply into the index"),
    (SUB + r"tag\b[^\n;&|]*\s-[a-zA-Z]*[df]", "git tag -d / -f"),
    (SUB + r"config\b(?![^\n;&|]*(?:--get|--list|\s-l\b))", "git config that writes"),
    (SUB + r"remote\s+(?:add|remove|rm|rename|set-url|set-head|set-branches|prune|update)\b", "git remote that writes"),
    (SUB + r"reflog\s+(?:expire|delete)\b", "git reflog expire / delete"),
    (SUB + r"worktree\s+(?:add|remove|move|prune|repair)\b", "git worktree that writes"),
    (GIT + r"[^\n;&|]*(?:--force|--no-verify)", "--force / --no-verify"),
    (r"\bGIT_(?:CONFIG\w*|DIR|WORK_TREE|INDEX_FILE|EXEC_PATH)\b", "git steered through its environment"),
    (r"\bgh\s+(?:pr\s+(?:create|merge|close)|release\s+(?:create|delete)|repo\s+delete)\b",
     "gh pr / release / repo"),
]
# The three commit shapes. Blanks and tabs only, so a line break cannot smuggle a second command in. The title takes
# no quote of any kind, no backslash, no "$" and no backtick: PowerShell treats typographic quotes as delimiters.
FILES = r"((?:[ \t]+[\w.][\w./\\-]*)+)"
TITLE = "[^\"'\\n\\r$`\\\\‘-‟]*"
QUOTED = "(?:\"(" + TITLE + ")\"|'(" + TITLE + ")')"
OK_ADD = re.compile(r"[ \t]*git[ \t]+add" + FILES + r"[ \t]*")
OK_COMMIT = re.compile(r"[ \t]*git[ \t]+commit[ \t]+-m[ \t]+" + QUOTED + r"[ \t]*")
OK_BOTH = re.compile(r"[ \t]*git[ \t]+add" + FILES + r"[ \t]*(&&|;)[ \t]*git[ \t]+commit[ \t]+-m[ \t]+" + QUOTED + r"[ \t]*")
CONVENTIONAL = re.compile(r"(?:feat|fix|test|refactor|docs|chore|build|ci|perf)(?:\([\w./-]+\))?!?: \S.{0,90}$")

SYSTEM_DRIVE = (os.environ.get("SystemDrive") or "C:").upper()
DRIVE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]):[\\/]")
MOUNT = re.compile(r"(?<![\w/.:])/([A-Za-z])/")
UNC = re.compile(r"\\\\[^\\/\s\"']+[\\/]")
# Linux has no drive letters. External are the folders where removable media and manual or desktop mounts appear, and
# every mount of a network file system, wherever it sits (the root file system excepted).
EXTERNAL_DIRS = re.compile(r"/(?:media|mnt|run/media|run/user/[^/]+/gvfs)(?:/|$)|/(?:home/[^/]+|root)/\.gvfs(?:/|$)")
NETWORK_FS = frozenset((
    "nfs", "nfs4", "cifs", "smb3", "smbfs", "afs", "ceph", "glusterfs", "davfs", "sshfs", "fuse.sshfs", "fuse.ceph",
    "fuse.glusterfs", "fuse.davfs2", "fuse.rclone", "fuse.curlftpfs", "fuse.gvfsd-fuse"))
MOUNTS_FILE = "/proc/self/mounts"
REDIRECT = re.compile(r">>?\s*[\"']?([^\s\"']+)")
MUTATE = re.compile(
    r"\b(?:rm|del|erase|rmdir|mkdir|mv|move|ren|rename|touch|tee|truncate|ln|set-content|"
    r"add-content|out-file|new-item|remove-item|move-item|rename-item|clear-content)\b|sed\s+-i", re.I)
# "md" and "rd" are also file extensions and parts of names ("docs/a.md"), so they count only as the command that
# starts a segment.
MUTATE_CMD = re.compile(r"^\s*(?:cmd(?:\.exe)?\s+/[ck]\s+)?(?:md|rd)\b", re.I)
COPY = re.compile(r"\b(?:cp|copy|copy-item|robocopy|xcopy)\b", re.I)

# The guards: the project's hook and settings, the state files, and this hook in the folder of the standard. Matched
# by name, so any checkout of that folder counts; the running copy itself is added in guarded_path().
GUARDED = re.compile(r"\.claude[\\/]+(?:settings(?:\.local)?\.json|dev-standard\.json|hooks(?![\w.-]))|"
                     r"dev-standard[\\/]+(?:[0-9a-f]{16}\.json|dev_standard_hook\.py)|"
                     r"(?<![\w.-])\.git[\\/]+(?:hooks|config)(?![\w-])", re.I)
OWN_HOOK = os.path.abspath(__file__)
USER_SETTINGS = os.path.join(os.path.expanduser("~"), ".claude", "settings.json")
# Shell words that change the working folder for the commands after them, and what splits a segment into tokens.
CD_WORDS = frozenset(("cd", "chdir", "pushd", "set-location", "push-location", "sl"))
SHELL_TOKEN = re.compile(r"\"[^\"]*\"|'[^']*'|[^\s\"'`;&|()<>,=]+")
# A git command that can put the content of a guarded file in place without a write verb.
GIT_PLACES = re.compile(r"(?<![\w.-])git(?:\.exe)?\b[^\n;&|]*?\s(?:checkout|apply)\b", re.I)

ENV_FILE = re.compile(r"(?<![\w.\-])\.env(?:\.(?!example\b|sample\b|template\b|dist\b)[\w-]+)?(?![\w.\-])", re.I)
SECRETS = [
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("API key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{24,}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("hard-coded credential", re.compile(
        r"\b(?:password|passwd|pwd|secret|token|api[_-]?key)\b\s*[:=]\s*[\"'][^\"'\s]{12,}[\"']", re.I)),
]
WEAKENED = re.compile(
    r"@ts-ignore|@ts-nocheck|eslint-disable|#\s*noqa|#\s*type:\s*ignore|pytest\.mark\.(?:skip|xfail)|"
    r"\[Ignore\b|\b(?:it|test|describe)\.skip\(|#pragma\s+warning\s+disable", re.I)
SETUP_FILE = re.compile(r"(?:\.claude/|docs/|CLAUDE\.md$|README|DESIGN\.md$|validate\.\w+$|\.gitignore$)", re.I)
RAW_COLOR =r":[^;{}]*#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b"


# Permission modes in which a question is not answered by a person: an "ask" would decide itself.
SELF_ANSWERING = ("auto", "bypassPermissions", "dontAsk")
MODE = ""


def payload(strict=False):
    global MODE
    try:
        p = json.load(sys.stdin)
        if isinstance(p, dict):
            MODE = str(p.get("permission_mode") or "")
            return p
    except Exception:
        pass
    if strict:
        block("dev-standard hook: the tool call could not be read, so it is blocked (fail closed). "
              "Tell the owner; do not work around it.")
    return {}


def block(msg):
    sys.stderr.write(msg + "\n")
    sys.exit(2)


def ask(msg):
    if MODE in SELF_ANSWERING:
        block("%s%s[permission mode '%s' answers questions by itself, so there is no human gate: the call is blocked. "
              "Tell the owner what you need; the owner switches to the default mode for this step.]" % (msg, "\n", MODE))
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": msg}}))
    sys.exit(0)


def failclosed(fn):
    """Wraps a PreToolUse entry point: an exception that escapes it blocks (exit 2). Python's own exit code for an
    uncaught exception is 1, which Claude Code treats as a non-blocking error, so the call would run."""
    def run():
        try:
            return fn()
        except SystemExit:
            raise
        except BaseException as e:
            sys.stderr.write("dev-standard hook: a rule failed (%s), so the call is blocked (fail closed). Tell the "
                             "owner; do not work around it.\n" % type(e).__name__)
            sys.exit(2)
    return run


def find_root(start):
    d = os.path.abspath(start)
    while True:
        if os.path.isfile(os.path.join(d, ".claude", "dev-standard.json")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return os.path.abspath(start)
        d = parent


def root_of(p):
    return find_root(os.environ.get("CLAUDE_PROJECT_DIR") or p.get("cwd") or os.getcwd())


def config(r):
    try:
        with open(os.path.join(r, ".claude", "dev-standard.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def root_key(r):
    return hashlib.sha1(r.lower().encode("utf-8")).hexdigest()[:16]


def state_file(r):
    d = os.path.join(tempfile.gettempdir(), "dev-standard")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, root_key(r) + ".json")


def load_state(r):
    try:
        with open(state_file(r), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(r, st):
    tmp = state_file(r) + ".%d.tmp" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f)
    os.replace(tmp, state_file(r))


def git(r, *args):
    """Output of a read-only git call, or None when git or the repository is missing."""
    try:
        res = subprocess.run(["git", "-C", r, "-c", "core.quotepath=off"] + list(args),
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
    except Exception:
        return None
    return res.stdout.decode("utf-8", "replace") if res.returncode == 0 else None


def ignored(rel, cfg, key="ignore"):
    return rel.startswith(".claude/") or any(fnmatch.fnmatch(rel, g) for g in (cfg or {}).get(key) or [])


def changed_files(r, cfg):
    """Uncommitted files that need a check run as [(status, path)], or None without git."""
    raw = git(r, "status", "--porcelain", "-z", "--untracked-files=all")
    if raw is None:
        return None
    files, parts, i = [], raw.split("\0"), 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if len(entry) < 4:
            continue
        status, rel = entry[:2], entry[3:]
        if status[0] in "RC":
            i += 1
        if not ignored(rel, cfg):
            files.append((status, rel))
    return sorted(files)


def file_marks(r, files):
    """{path: size and time} of the files. Without the status letters: staging is no change of content."""
    marks = {}
    for _, rel in files:
        try:
            s = os.stat(os.path.join(r, rel))
            marks[rel] = "%d:%d" % (s.st_size, s.st_mtime_ns)
        except OSError:
            marks[rel] = "gone"
    return marks


def fingerprint(r, files):
    h = hashlib.sha1()
    for rel, mark in sorted(file_marks(r, files).items()):
        h.update(("%s|%s\n" % (rel, mark)).encode("utf-8"))
    return h.hexdigest() if files else ""


def run_covers(r, files, ck):
    """True when the check run saw every uncommitted file as it is. A file that left the list was committed, so one
    run covers all commits of a batch."""
    seen = ck.get("marks") or {}
    return all(seen.get(rel) == mark for rel, mark in file_marks(r, files).items())


def mount_table():
    """{mount point: file system type}; of two mounts on one point the later one covers the earlier one."""
    table = {}
    try:
        with open(MOUNTS_FILE, encoding="utf-8", errors="surrogateescape") as f:
            for line in f:
                fields = line.split()
                if len(fields) > 2:  # blanks and the like are written as octal escapes
                    point = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[1])
                    table[point] = fields[2]
    except OSError:
        pass  # no mount table: the folders of EXTERNAL_DIRS still count
    return table


def external_place(path, mounts):
    """True when the absolute, normalized Linux path lies in an external place. Reads the text only."""
    if EXTERNAL_DIRS.match(path):
        return True
    point = path
    while point != "/":
        if point in mounts:
            return mounts[point] in NETWORK_FS
        point = os.path.dirname(point)
    return False


def external_path(path, mounts):
    """external_place for the path and for wherever its symlinks lead. Every step is judged by its text before the file
    system is asked about it, so a dead share is never touched."""
    path = "/" + os.path.normpath(path).lstrip("/")
    for _ in range(40):
        if external_place(path, mounts):
            return True
        parts, done = path.split("/")[1:], "/"
        for i, part in enumerate(parts):
            done = os.path.join(done, part)
            try:
                target = os.readlink(done)
            except (OSError, ValueError):
                continue  # not a link, or not there
            path = os.path.normpath(os.path.join(os.path.dirname(done), target, *parts[i + 1:]))
            break
        else:
            return False
    return False


def is_external(text):
    """True when the text, a path or a piece of a shell command, names a place on an external drive."""
    if os.name != "nt":
        mounts = mount_table()
        # The whole text may be one path with blanks; otherwise every shell word is looked at, "of=/mnt/x" included.
        for word in [text] + SHELL_TOKEN.findall(text):
            word = word.strip().strip("\"'").replace("\\ ", " ")
            if word.startswith("-") and "/" in word:  # -t/mnt/x
                word = word[word.index("/"):]
            word = os.path.expandvars(os.path.expanduser(word))
            if word.startswith("/") and len(word) < 4096 and external_path(word, mounts):
                return True
        return False
    for rx in (DRIVE, MOUNT):
        for m in rx.finditer(text):
            if m.group(1).upper() + ":" != SYSTEM_DRIVE:
                return True
    return bool(UNC.search(text))


def risky_write(cmd, hit):
    """The command segment that writes to a place for which hit(text) is true, else None."""
    for seg in re.split(r"[;&|\n]+", cmd):
        if not hit(seg):
            continue
        if any(hit(m.group(1)) for m in REDIRECT.finditer(seg)):
            return seg.strip()
        if MUTATE.search(seg) or MUTATE_CMD.match(seg):
            return seg.strip()
        if COPY.search(seg):
            rest, word = seg, r"\S+"
            if os.name != "nt":  # "2>/dev/null" is not the target, and "My\ Stick" is one word
                rest, word = re.sub(r"(?<!\S)\d*>>?\s*[^\s]*", "", seg), r"(?:\\ |\S)+"
            toks = re.findall(r"\"[^\"]*\"|'[^']*'|" + word, rest)
            if toks and hit(toks[-1]):
                return seg.strip()
    return None


def tool_path(ti):
    return ti.get("file_path") or ti.get("notebook_path")


def log_rule(p):
    """Append every shell command to a local log. Never blocks."""
    cmd = (p.get("tool_input") or {}).get("command")
    if not cmd:
        return
    try:
        r = root_of(p)
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "state")
        d = os.path.join(base, "dev-standard", "logs")
        os.makedirs(d, exist_ok=True)
        name = "%s-%s.jsonl" % (re.sub(r"[^\w.-]", "_", os.path.basename(r)), root_key(r)[:8])
        with open(os.path.join(d, name), "a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "session": p.get("session_id"),
                                "tool": p.get("tool_name"), "command": cmd}) + "\n")
        st = load_state(r)
        if "pre_fp" not in st:
            files = changed_files(r, config(r))
            if files is not None:
                st["pre_fp"] = fingerprint(r, files)
                save_state(r, st)
    except Exception:
        pass


def commit_blocker(r):
    """Why the current state may not be committed yet, or None."""
    cfg = config(r)
    if cfg is None:
        return "the check config .claude/dev-standard.json is missing or unreadable"
    if not cfg.get("check"):
        return None
    files = changed_files(r, cfg)
    if files is None:
        return "git status could not be read"
    if not files:
        return None
    if any(status[0] not in " ?" and status[1] != " " for status, _ in files):
        return ("a staged file differs from its working copy, and the checks saw the working copy. Stage it again by "
                "path, then run the checks")
    st = load_state(r)
    ck = st.get("check") or {}
    if st.get("changed", 0) > ck.get("started", 0):
        return "files changed after the last validation run started. Start the checks and wait for green"
    if ck.get("finished") and ck.get("fp_end") != ck.get("fp"):
        return "files changed while the validation run was going. Start the checks again and wait for green"
    if not run_covers(r, files, ck):
        return "no validation run covers the current state of the files. Start the checks and wait for green"
    if not ck.get("finished"):
        return "the validation run is still running. Wait for CHECK-EXIT 0"
    if ck.get("code") != 0:
        return "the last validation run failed (exit code %s). Fix the cause first" % ck.get("code")
    return None


def inside(path, r):
    a, b = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(r))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def toplevel(d):
    out = git(d, "rev-parse", "--show-toplevel")
    return os.path.normcase(os.path.realpath(out.strip())) if out and out.strip() else None


def git_rule(p):
    """Blocks what the AI never does. Returns the question to the owner for a commit that passed the gates."""
    cmd = (p.get("tool_input") or {}).get("command") or ""
    if re.search(r"\bgh\s", cmd):
        for rx, name in GIT_RULES[-1:]:
            if re.search(rx, cmd):
                block("H1: blocked (%s). The owner does that (standard section 5)." % name)
    if not re.search(GIT, cmd):
        return None
    add, commit, both = OK_ADD.fullmatch(cmd), OK_COMMIT.fullmatch(cmd), OK_BOTH.fullmatch(cmd)
    if not (add or commit or both):
        for rx, name in GIT_RULES:
            if re.search(rx, cmd):
                block("H1: blocked (%s). The AI never pushes, changes history or discards uncommitted work; "
                      "the owner does (standard section 5)." % name)
        subs = []
        for call in CALL.finditer(cmd):
            rest = call.group(1).rstrip()
            if not rest:
                continue
            head = HEAD.match(rest)
            if not head or head.group(1) not in GIT_KNOWN:
                block("H1: blocked (a git call that cannot be read as 'git [-C <dir>] <known subcommand> ...': %s). "
                      "Write the command plainly, without -c, quotes around git or the subcommand, variables or "
                      "aliases. To search for text that contains the word git, use the search tool, not the shell "
                      "(standard section 5)." % (call.group(0).strip()[:80]))
            subs.append(head.group(1))
        if not any(sub in ("add", "commit") for sub in subs):
            return None
    r = root_of(p)
    shapes = ("Allowed, each as the whole command and from the project folder: git add <file> <file> (files of the "
              "project, no option, no folder, no wildcard, no blank in a path); git commit -m \"<type>(<scope>): "
              "<subject>\" with one line, types feat, fix, test, refactor, docs, chore, build, ci, perf; or both in one "
              "call, git add <file> <file> && git commit -m \"<title>\" (';' in place of '&&' in PowerShell) "
              "(standard section 5).")
    if not (add or commit or both):
        block("H1: blocked (git add / commit in a form that cannot be checked). " + shapes)
    cwd = p.get("cwd") or r
    top = toplevel(cwd)
    if not inside(cwd, r) or top is None or top != toplevel(r):
        block("H1: blocked (git add / commit outside the project's own repository). " + shapes)
    files = (add or both).group(1).split() if (add or both) else []
    for tok in files:
        full = os.path.join(cwd, tok)
        if "\\" in tok and p.get("tool_name") == "Bash":
            block("H1: blocked (git add: write '%s' with forward slashes). %s" % (tok, shapes))
        known = os.path.isfile(full)
        if not known and not os.path.exists(full):
            listed = (git(cwd, "ls-files", "--error-unmatch", "--", tok) or "").split("\n")
            known = len([line for line in listed if line.strip()]) == 1
        if not known or not inside(full, r):
            block("H1: blocked (git add: '%s' is not a file of this project). %s" % (tok, shapes))
    if add:
        return "H1: the AI is about to stage files. Confirm only if they are the scope you approved: " + " ".join(files)
    title = (commit.group(1) or commit.group(2) or "") if commit else (both.group(3) or both.group(4) or "")
    if not CONVENTIONAL.match(title):
        block("H1: blocked (commit title is not a one-line Conventional Commits title). " + shapes)
    why = commit_blocker(r)
    if why:
        block("H1: blocked (git commit): %s (standard section 5)." % why)
    question = ("H1: the AI is about to commit. Title: %s. Files: %s. Confirm only if title and files are the scope you approved."
                % (title, " ".join(files) if files else "what is staged"))
    if both:
        # git commit takes everything in the index, also files this call does not name.
        named = {os.path.relpath(os.path.join(os.path.realpath(cwd), tok), os.path.realpath(top)).replace("\\", "/")
                 for tok in files}
        staged = git(top, "diff", "--cached", "--name-only", "--no-renames", "-z")
        if staged is None:
            question += " Note: the index could not be read, so other staged files may join this commit."
        else:
            others = sorted({name for name in staged.split("\0") if name} - named)
            if others:
                question += " Note: other files are already staged and join this commit: " + ", ".join(others[:5])
                question += " and %d more." % (len(others) - 5) if len(others) > 5 else "."
    return question


def external_rule(p):
    ti = p.get("tool_input") or {}
    path = tool_path(ti)
    if path and p.get("tool_name") != "Read" and is_external(os.path.abspath(path)):
        block("H2: blocked, '%s' is on an external drive. External drives are read-only. "
              "Write to a local folder and tell the owner the path." % path)
    cmd = ti.get("command")
    if cmd:
        seg = risky_write(cmd, is_external)
        if seg:
            block("H2: blocked, this looks like a write to an external drive: %s\n"
                  "External drives are read-only. Copy to a local folder and work there." % seg)


def same_path(a, b):
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except (OSError, ValueError):
        return False


def path_candidates(tok, cwd):
    """The absolute paths a shell word may mean, taken from cwd when relative; a wildcard also gives what it matches.
    Empty when the word is no path (an option, empty, too long)."""
    tok = tok.strip().strip("\"'")
    if tok.startswith("-"):  # -Path:x is an option with a value, -f is only an option
        tok = tok.split(":", 1)[1].strip("\"'") if ":" in tok else ""
    if not tok or len(tok) > 500 or "\x00" in tok:
        return []
    try:
        full = os.path.normpath(os.path.join(cwd, os.path.expandvars(os.path.expanduser(tok))))
        found = [full]
        # No file system access on an external drive, not even to expand a wildcard (a dead share can hang).
        if any(ch in full for ch in "*?[") and not is_external(full):
            found += glob.glob(full)[:200]
        return found
    except (OSError, ValueError):
        return []


def guarded_path(tok, cwd):
    """True when a file name, as written in a tool call or a shell command, is one of the guard files."""
    for full in path_candidates(tok, cwd):
        try:
            if GUARDED.search(full.replace("\\", "/")):
                return True
            if not is_external(full) and (same_path(full, OWN_HOOK) or same_path(full, USER_SETTINGS)):
                return True
        except (OSError, ValueError):
            continue
    return False


def shell_segments(cmd, cwd):
    """(segment, words, working folder) for every segment of a shell command. A cd or Set-Location moves the folder
    for the segments after it, so 'cd .claude; rm settings.json' is read as the guard file it is."""
    where = cwd
    for seg in re.split(r"[;&|\n]+", cmd):
        words = [w.strip("\"'") for w in SHELL_TOKEN.findall(seg)]
        yield seg, words, where
        if words and words[0].lower() in CD_WORDS:
            target = next((w for w in words[1:] if w and not w.startswith("-") and w.lower() != "/d"), None)
            moved = path_candidates(target, where)[:1] if target else []
            where = moved[0] if moved else where


def patch_hits_guard(words, where):
    """True when a patch file named among the words changes a guard file. Paths in a patch start at the repository
    root, so both the working folder and the repository root are tried. A patch read from stdin cannot be seen."""
    top = toplevel(where)
    for w in words:
        for full in path_candidates(w, where)[:1]:
            try:
                if not os.path.isfile(full) or os.path.getsize(full) > 1000000:
                    continue
                with open(full, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            for m in re.finditer(r"^(?:diff --git a/(\S+) b/(\S+)|\+\+\+ (?:b/)?(\S+)|--- (?:a/)?(\S+))", text, re.M):
                for name in filter(None, m.groups()):
                    if guarded_path(name, where) or (top and guarded_path(name, top)):
                        return True
    return False


def guarded_write(cmd, cwd):
    """The command segment that changes a guard file, else None. Relative names are resolved against the working
    folder. Only what can be read from the text is seen: a write verb (or a redirect, a copy, a git checkout or apply)
    and a name that is, or resolves to, a guard file. A script that builds the name itself gets past this."""
    for seg, words, where in shell_segments(cmd, cwd):
        def hit(text, where=where):
            return bool(GUARDED.search(text)) or guarded_path(text, where)
        if any(hit(m.group(1)) for m in REDIRECT.finditer(seg)):
            return seg.strip()
        if (MUTATE.search(seg) or MUTATE_CMD.match(seg)) and (GUARDED.search(seg) or any(hit(w) for w in words)):
            return seg.strip()
        if COPY.search(seg) and words and hit(words[-1]):
            return seg.strip()
        if GIT_PLACES.search(seg) and (any(hit(w) for w in words) or patch_hits_guard(words, where)):
            return seg.strip()
    return None


def guard_rule(p):
    ti = p.get("tool_input") or {}
    path, cmd = tool_path(ti), ti.get("command")
    cwd = p.get("cwd") or os.getcwd()
    if path and ENV_FILE.fullmatch(os.path.basename(path)):
        block("R12: blocked, '%s' is a secrets file. It is never read, printed or edited by the AI. "
              "Ask the owner for the one value you need, or use a .env.example." % path)
    if cmd and ENV_FILE.search(cmd):
        block("R12: blocked, the command names a .env file. Secrets files are never read or printed by the AI.")
    if path and p.get("tool_name") != "Read" and guarded_path(path, cwd):
        ask("H4: '%s' belongs to the guards (hooks, settings, check config). Only the owner may allow this edit." % path)
    if cmd:
        seg = guarded_write(cmd, cwd)
        if seg:
            ask("H4: this command changes the guards (hooks, settings, check config): %s" % seg)


def read_text(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read()
    except Exception:
        return ""


def hook_commands(path):
    """All hook command lines registered in one settings file, joined."""
    try:
        hooks = json.loads(read_text(path)).get("hooks") or {}
        return "\n".join(h.get("command", "") for groups in hooks.values() for g in groups for h in g.get("hooks") or [])
    except Exception:
        return ""


def structure(r):
    """What the project folder lacks before development may start, as [(item, how to fix it)]."""
    miss = []
    cfg = config(r)
    repo = git(r, "rev-parse", "--git-dir") is not None
    if not repo:
        miss.append(("git", "this folder is not a git repository; the owner runs 'git init'"))
    std = next((p for p in (os.path.join(r, "docs", "WORKFLOW.md"), os.path.join(r, "WORKFLOW.md"))
                if os.path.isfile(p)), None)
    if not std:
        miss.append(("docs/WORKFLOW.md", "store the standard there, unchanged (WORKFLOW-reference.md section A, step 1)"))
    else:
        if "Version %s" % VERSION not in read_text(std)[:600]:
            miss.append(("docs/WORKFLOW.md", "its version differs from the hook (%s); store the current standard "
                         "and the current hook file" % VERSION))
        if not os.path.isfile(os.path.join(os.path.dirname(std), "WORKFLOW.svg")):
            miss.append(("WORKFLOW.svg", "store the picture next to WORKFLOW.md"))
        ref = os.path.join(os.path.dirname(std), "WORKFLOW-reference.md")
        if not os.path.isfile(ref):
            miss.append(("WORKFLOW-reference.md", "store the reference part of the standard next to WORKFLOW.md, unchanged"))
        elif "Version %s" % VERSION not in read_text(ref)[:600]:
            miss.append(("WORKFLOW-reference.md", "its version differs from the hook (%s); store the current file" % VERSION))
    claude = read_text(os.path.join(r, "CLAUDE.md"))
    if "Project binding" not in claude or "WORKFLOW.md" not in claude:
        miss.append(("CLAUDE.md", "add the project binding (section 9) and the line that points to docs/WORKFLOW.md"))
    if cfg is None or "check" not in cfg:
        miss.append((".claude/dev-standard.json", "create it from WORKFLOW-reference.md section 8.2"))
    found = sorted(f for f in os.listdir(r) if re.match(r"validate\.\w+$", f, re.I))
    if len(found) > 1 and not (cfg or {}).get("validate"):
        miss.append(("validate", "more than one validation script (%s); keep one (R6)" % ", ".join(found)))
    script = (cfg or {}).get("validate") or (found[0] if found else "validate.py")
    body = read_text(os.path.join(r, script))
    if not body:
        miss.append((script, "create the validation script from WORKFLOW-reference.md section 8.8"))
    elif "doctor" not in body:
        miss.append((script, "its first step must run the hook's 'doctor' (WORKFLOW-reference.md section 8.8)"))
    else:
        # As a quoted label, the way a step is declared. A bare word would also match a comment or ".format(".
        lacking = [n for n in STEP_NAMES if not re.search(r"[\"']%s[\"']" % n, body, re.I)]
        if lacking:
            miss.append((script, "it must declare the step(s) %s as quoted labels, each with a command or with the "
                         "reason why the project has none (WORKFLOW-reference.md section 8.8)" % ", ".join(lacking)))
    if cfg and cfg.get("check") and script not in cfg["check"]:
        miss.append((".claude/dev-standard.json", "\"check\" must call %s and nothing else" % script))
    # Only the versioned file counts: a registration in the local or the user-level file would not reach a clone.
    cmds = hook_commands(os.path.join(r, ".claude", "settings.json"))
    if repo:
        if git(r, "check-ignore", "-q", ".claude/settings.local.json") is None:
            miss.append((".gitignore", "it must ignore .claude/settings.local.json, the place for machine paths"))
        hidden = [v for v in VERSIONED if git(r, "check-ignore", "-q", v) is not None]
        if hidden:
            miss.append((".claude", "git ignores %s; the guards are versioned with the project, machine paths go "
                         "into .claude/settings.local.json (WORKFLOW-reference.md section 8.3)" % ", ".join(hidden)))
    for sub in ("start", "pre", "dirty", "stop"):
        if not re.search(r"dev_standard_hook\.py\"?\s+%s\b" % sub, cmds):
            miss.append((".claude/settings.json", "the hook '%s' is not registered (WORKFLOW-reference.md section 8.3)" % sub))
    handoff = os.path.relpath(os.path.join(os.path.dirname(std or os.path.join(r, "docs", "x")), "handoff"), r)
    handoff = handoff.replace("\\", "/")
    if repo and git(r, "check-ignore", "-q", handoff + "/x.md") is None:
        miss.append((".gitignore", "it must ignore %s/, the folder of the session handoffs (standard section 5.1)" % handoff))
    if repo and git(r, "check-ignore", "-q", ".env") is None:
        miss.append((".gitignore", "it must ignore .env (R12)"))
    for rel in ((cfg or {}).get("design") or {}).get("allow") or []:
        if not any(ch in rel for ch in "*?[") and not os.path.isfile(os.path.join(r, rel)):
            miss.append((rel, "the token file named in \"design\" does not exist (R15)"))
    return miss


def structure_text(miss):
    return "\n".join("  - %s: %s" % m for m in miss)


def structure_rule(p):
    """No development before the project folder is complete: only setup files may be edited until then."""
    path = tool_path(p.get("tool_input") or {})
    if not path or p.get("tool_name") == "Read":
        return
    r = root_of(p)
    rel = os.path.relpath(os.path.abspath(path), r).replace("\\", "/")
    if rel.startswith("..") or os.path.isabs(rel) or SETUP_FILE.match(rel):
        return
    miss = structure(r)
    if miss:
        block("Setup: blocked, the project folder is not complete, so development has not started. Missing:\n%s\n"
              "Finish the setup first (WORKFLOW-reference.md section A, for a new project section B). Until then only setup files "
              "may be edited: docs/, CLAUDE.md, README, DESIGN.md, validate.*, .gitignore, .claude/."
              % structure_text(miss))


def doctor_cmd():
    r = find_root(os.getcwd())
    miss = structure(r)
    for m in miss:
        print("STRUCTURE-FAIL %s: %s" % m)
    print("STRUCTURE-OK" if not miss else "STRUCTURE-RED %d item(s)" % len(miss))
    return 4 if miss else 0


def same_text(a, b):
    """True when two files carry the same text; line endings and a BOM do not count, git may rewrite them."""
    def norm(path):
        with open(path, "rb") as f:
            data = f.read()
        return data[3:].replace(b"\r\n", b"\n") if data.startswith(b"\xef\xbb\xbf") else data.replace(b"\r\n", b"\n")
    return norm(a) == norm(b)


def drift(r, source):
    """Files of the project that differ from the source folder of the standard. Never raises."""
    out = []
    try:
        docs = next((d for d in (os.path.join(r, "docs"), r) if os.path.isfile(os.path.join(d, "WORKFLOW.md"))), None)
        pairs = [(os.path.join(r, ".claude", "hooks", "dev_standard_hook.py"), "dev_standard_hook.py")]
        if docs:
            pairs += [(os.path.join(docs, n), n) for n in ("WORKFLOW.md", "WORKFLOW-reference.md", "WORKFLOW.svg")]
        for mine, name in pairs:
            theirs = os.path.join(source, name)
            if os.path.isfile(mine) and os.path.isfile(theirs) and not same_text(mine, theirs):
                out.append(os.path.relpath(mine, r).replace("\\", "/"))
    except Exception:
        return []
    return out


def start_hook():
    """SessionStart: stdout becomes context for the session."""
    r = root_of(payload())
    own = os.path.join(r, ".claude", "hooks", "dev_standard_hook.py")
    here = os.path.abspath(__file__)
    if os.path.normcase(here) != os.path.normcase(os.path.abspath(own)):
        # Registered at user level: the project's own start hook speaks when there is one.
        if not os.path.isfile(own):
            print("DEV STANDARD: this folder is not set up under the development workflow standard. If this session "
                  "is going to develop software here, tell the owner and set the folder up BEFORE any feature work: "
                  "read %s and follow its section A (for a new project section B first); the rules are in WORKFLOW.md beside it. "
                  "For anything that is not software development, ignore this note."
                  % os.path.join(os.path.dirname(here), "WORKFLOW-reference.md"))
        else:
            for rel in drift(r, os.path.dirname(here)):
                print("DEV STANDARD DRIFT: %s differs from the source of the standard in %s. Tell the owner in one line; "
                      "do not update it by yourself." % (rel, os.path.dirname(here)))
        return 0
    miss = structure(r)
    if miss:
        print("DEV STANDARD: this project folder is not set up completely. Do NOT start feature work. Tell the owner, "
              "then finish the setup first (docs/WORKFLOW-reference.md section A; for a new project section B). Missing:\n%s\n"
              "Edits to other project files are blocked until this list is empty." % structure_text(miss))
    return 0


def pre_hook():
    p = payload(strict=True)
    log_rule(p)
    try:
        question = git_rule(p)
        external_rule(p)
        structure_rule(p)
        guard_rule(p)
    except Exception as e:
        block("dev-standard hook: a rule failed (%s), so the call is blocked (fail closed). Tell the owner; do not "
              "work around it." % type(e).__name__)
    if question:
        ask(question)
    return 0


def dirty_hook():
    p = payload()
    path = tool_path(p.get("tool_input") or {})
    if not path:
        return 0
    r = root_of(p)
    rel = os.path.relpath(os.path.abspath(path), r).replace("\\", "/")
    if rel.startswith("..") or os.path.isabs(rel) or ignored(rel, config(r)):
        return 0
    st = load_state(r)
    st["changed"] = time.time()
    save_state(r, st)
    return 0


def stop_hook():
    p = payload()
    r = root_of(p)
    st = load_state(r)
    cfg = config(r)
    ck = st.get("check") or {}
    tool_edit = st.get("changed", 0) > ck.get("started", 0)
    files = changed_files(r, cfg)
    if files is None:
        opened, covered = bool(st.get("changed")), not tool_edit
    else:
        fp = fingerprint(r, files)
        if "pre_fp" in st and st.pop("pre_fp") != fp:
            st["open"] = True
        if st.get("changed", 0) > st.get("seen", 0):
            st["open"], st["seen"] = True, st["changed"]
        if not files:
            st["open"] = False
        opened = bool(st.get("open"))
        covered = (run_covers(r, files, ck) or fp == ck.get("fp_end")) and not tool_edit
    if not opened:
        save_state(r, st)
        return 0
    if cfg is None:
        save_state(r, st)
        block("H3: project files changed but .claude/dev-standard.json is missing. The owner creates it with "
              "{\"check\": \"<command>\"} (or {\"check\": null} to opt out); then start the checks.")
    if not cfg.get("check"):
        save_state(r, st)
        return 0
    run = '"%s" "%s" check' % (sys.executable, os.path.abspath(__file__))
    problem = None
    # Unchecked changes do not block the end of a turn: one run covers the whole batch, and the commit gate (H1)
    # demands it. Only a red result for the files as they are has to be dealt with.
    if not covered:
        pass
    elif ck.get("finished") and ck.get("code") != 0:
        problem = "the last check run FAILED (exit code %s). Fix the cause, then start the checks again: %s" % (
            ck.get("code"), run)
    elif ck.get("finished"):
        st["open"] = False
    if not problem:
        st["blocks"] = 0
        save_state(r, st)
        return 0
    st["blocks"] = st.get("blocks", 0) + 1
    if st["blocks"] > 3:
        st["blocks"] = 0
        save_state(r, st)
        print(json.dumps({"systemMessage": "H3 not satisfied after 3 attempts: " + problem}))
        return 0
    save_state(r, st)
    block("H3: " + problem)


def added_lines(r, files):
    """(path, line number, text) for every added or new line of the uncommitted change."""
    rel, n = None, 0
    for line in (git(r, "diff", "HEAD", "-U0", "--no-color") or "").splitlines():
        if line.startswith("+++ "):
            rel = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            n = int(m.group(1)) if m else 0
        elif line.startswith("+") and rel:
            yield rel, n, line[1:]
            n += 1
    for status, rel in files:
        full = os.path.join(r, rel)
        if status != "??" or not os.path.isfile(full) or os.path.getsize(full) > 1000000:
            continue
        try:
            with open(full, encoding="utf-8") as f:
                for n, text in enumerate(f, 1):
                    yield rel, n, text.rstrip("\n")
        except Exception:
            continue


def scans(r, cfg):
    """Built-in checks on the uncommitted change. Returns the number of failures."""
    files = changed_files(r, {}) or []
    design = cfg.get("design") or {}
    color = re.compile(design.get("pattern") or RAW_COLOR)
    failures = 0
    for rel, n, text in added_lines(r, files):
        if rel.startswith(".claude/hooks/"):
            continue
        if not ignored(rel, cfg, "secret_ignore"):
            for name, rx in SECRETS:
                if rx.search(text):
                    print("CHECK-FAIL R12 %s:%d  looks like a secret (%s). Remove it; the owner rotates it." % (rel, n, name))
                    failures += 1
        if (any(fnmatch.fnmatch(rel, g) for g in design.get("files") or [])
                and not any(fnmatch.fnmatch(rel, g) for g in design.get("allow") or []) and color.search(text)):
            print("CHECK-FAIL R15 %s:%d  raw colour value, use a design token." % (rel, n))
            failures += 1
        if WEAKENED.search(text):
            print("CHECK-NOTE %s:%d  a check is switched off here; the reviewer must judge it." % (rel, n))
    return failures


def check_cmd():
    r = find_root(os.getcwd())
    cfg = config(r)
    if not cfg or not cfg.get("check"):
        print("No check command in .claude/dev-standard.json")
        return 2
    st = load_state(r)
    files = changed_files(r, cfg) or []
    st["check"] = {"started": time.time(), "finished": None, "code": None,
                   "fp": fingerprint(r, files), "marks": file_marks(r, files)}
    save_state(r, st)
    failures = scans(r, cfg)
    sys.stdout.flush()
    # {python} is the interpreter that runs this hook, so the versioned config carries no machine path.
    code = subprocess.call(cfg["check"].replace("{python}", '"%s"' % sys.executable), shell=True, cwd=r)
    if failures and code == 0:
        code = 3
    st = load_state(r)
    st.setdefault("check", {}).update(finished=time.time(), code=code,
                                      fp_end=fingerprint(r, changed_files(r, cfg) or []))
    save_state(r, st)
    print("CHECK-EXIT %s" % code)
    return code


def single(rule):
    def run():
        question = rule(payload(strict=True))
        if question:
            ask(question)
        return 0
    return run


if __name__ == "__main__":
    cmds = {"start": start_hook, "pre": failclosed(pre_hook), "git": failclosed(single(git_rule)),
            "external": failclosed(single(external_rule)), "guard": failclosed(single(guard_rule)),
            "dirty": dirty_hook, "stop": stop_hook, "check": check_cmd,
            "doctor": doctor_cmd}
    fn = cmds.get(sys.argv[1] if len(sys.argv) > 1 else "")
    if fn is None:
        sys.stderr.write("usage: dev_standard_hook.py start|pre|git|external|guard|dirty|stop|check|doctor\n")
        sys.exit(1)
    sys.exit(fn() or 0)
