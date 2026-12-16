"""
The ``branchly-cli`` command, for AI tools and scripts.

It suggests commit messages, and, when the user allowed it in the settings,
commits named files and uploads them. It only touches projects that are in
Branchly's list, never prints the GitHub token and never changes the list or the
settings.

The switches guard against a tool doing more than was meant. They are not a
barrier against a program that runs under the user's own account.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
from pathlib import Path

import i18n
import paths
from config.app_settings import AppSettings, load_settings
from constants import APP_NAME
from gitops import commit as commit_mod
from gitops import stage as stage_mod
from gitops.runner import repository_root, run
from gitops.status import RepositoryState, read_state
from models.repository import RepoEntry
from services import ai_drafts, pusher
from services.puller import RESULT_CURRENT, RESULT_PUSHED, PullJob
from services.registry import load_registry

COMMAND_NAME = "branchly-cli"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_NOT_ALLOWED = 3

# A token or password inside an address that git repeats in an error message.
_CREDENTIALS_IN_URL = re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^/@\s]+@", re.IGNORECASE)


class CliError(Exception):
    """
    Ends a command with a message and an exit code.
    """

    def __init__(self, message: str, code: int = EXIT_FAILED) -> None:
        """
        Args:
            message: What to tell the caller.
            code: Process exit code.
        """

        super().__init__(message)
        self.code = code


def _scrub(text: str) -> str:
    """
    Removes credentials from git's own words before they are printed.

    Args:
        text: Output of git.

    Returns:
        str: The text with any ``user:secret@`` part of an address replaced.
    """

    return _CREDENTIALS_IN_URL.sub(r"\1***@", text.strip())


def _project(repo_argument: str) -> RepoEntry:
    """
    Finds the listed project a folder belongs to.

    Args:
        repo_argument: Folder given on the command line, empty for the current one.

    Returns:
        RepoEntry: The project.

    Raises:
        CliError: When the folder is in no repository or not in the list.
    """

    folder = Path(repo_argument or ".").resolve()
    root = repository_root(folder)
    if root is None:
        raise CliError(f"{folder} is not inside a Git repository.")
    entry = load_registry().find(root)
    if entry is None:
        raise CliError(f"{root} is not in Branchly's project list. Add it in {APP_NAME} first.")
    return entry


def _state(root: Path) -> RepositoryState:
    """
    Reads a repository, or ends the command when that fails.

    Args:
        root: Working tree root.

    Returns:
        RepositoryState: Fresh state.

    Raises:
        CliError: When git cannot read the repository.
    """

    state = read_state(root)
    if not state.ok:
        raise CliError(i18n.t(state.error_key))
    return state


def relative_changed_paths(root: Path, state: RepositoryState, files: list[str]) -> list[str]:
    """
    Turns the files named on the command line into paths git reports as changed.

    All or nothing: one unknown name refuses the whole commit, so that a typing
    mistake cannot leave half of the intended work behind.

    Args:
        root: Working tree root.
        state: Fresh repository state.
        files: Names as typed, relative to the current folder or absolute.

    Returns:
        list[str]: Paths relative to the root, a rename with both of its names.

    Raises:
        CliError: When a name is not a changed file of this repository.
    """

    changed = {item.path: item for item in state.files}
    real_root = os.path.realpath(root)
    found: list[str] = []
    for name in files:
        absolute = os.path.abspath(name)
        # Resolve the folder, not the file: a changed symbolic link is itself the
        # thing to commit, not what it points at.
        absolute = os.path.join(os.path.realpath(os.path.dirname(absolute)), os.path.basename(absolute))
        relative = os.path.relpath(absolute, real_root).replace(os.sep, "/")
        item = changed.get(relative)
        if item is None:
            raise CliError(f"Not a changed file of this project: {name}")
        for path in (item.orig_path, item.path):
            if path and path not in found:
                found.append(path)
    return found


def _require(allowed: bool, what: str) -> None:
    """
    Ends the command when the user has not allowed an action.

    Args:
        allowed: The setting.
        what: The action, for the message.

    Returns:
        None

    Raises:
        CliError: When the setting is off.
    """

    if not allowed:
        raise CliError(
            f"Not allowed: AI tools may not {what}. "
            f"The user can change this in {APP_NAME} under Settings, AI access.",
            EXIT_NOT_ALLOWED,
        )


def _status(args: argparse.Namespace, settings: AppSettings) -> None:
    """
    Prints what there is to commit and what the command may do.

    Args:
        args: Parsed command line.
        settings: Current settings.

    Returns:
        None
    """

    entry = _project(args.repo)
    state = _state(Path(entry.path))
    print(
        json.dumps(
            {
                "project": entry.name,
                "path": str(entry.path),
                "branch": state.display_branch,
                "ahead": state.ahead,
                "behind": state.behind,
                "files": [{"path": item.path, "change": item.kind} for item in state.files],
                "allowed": {
                    "suggest": settings.ai_suggest,
                    "commit": settings.ai_commit,
                    "push": settings.ai_push,
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def _suggest(args: argparse.Namespace, settings: AppSettings) -> None:
    """
    Leaves a commit message for the window to show.

    Args:
        args: Parsed command line.
        settings: Current settings.

    Returns:
        None
    """

    _require(settings.ai_suggest, "suggest commit messages")
    entry = _project(args.repo)
    summary = ai_drafts.clean_text(args.message, ai_drafts.MAX_SUMMARY, single_line=True)
    if not summary:
        raise CliError("The commit message is empty.", EXIT_USAGE)
    ai_drafts.save(
        ai_drafts.AiDraft(
            repo=str(entry.path),
            summary=summary,
            description=args.description,
            author=args.by,
        )
    )
    print(f"Suggested for {entry.name}: {summary}")


def _commit(args: argparse.Namespace, settings: AppSettings) -> None:
    """
    Commits the named files, and uploads them when asked.

    Args:
        args: Parsed command line.
        settings: Current settings.

    Returns:
        None

    Raises:
        CliError: When not allowed, or when git refuses.
    """

    _require(settings.ai_commit, "commit")
    if args.push:
        _require(settings.ai_push, "upload")
    entry = _project(args.repo)
    root = Path(entry.path)
    state = _state(root)
    if args.push and state.ahead and not args.all:
        raise CliError(
            f"Nothing done: {state.ahead} earlier commit(s) are waiting and would be uploaded too. "
            "Commit without --push, or add --all if they are meant to go out."
        )
    if state.has_conflicts or state.operation_in_progress:
        raise CliError("A merge or another operation is unfinished. Finish it in Branchly first.")
    draft = commit_mod.CommitDraft(summary=args.message, description=args.description)
    if not draft.is_valid:
        raise CliError("The commit message is empty.", EXIT_USAGE)
    selected = relative_changed_paths(root, state, args.files)

    # A deletion or the old name of a rename that is staged already has nothing
    # left to add, and git refuses to add a name it can no longer see.
    staged_away = {
        item.path for item in state.files if item.index_code == "D" and not item.unstaged
    } | {item.orig_path for item in state.files if item.orig_path}
    to_stage = [path for path in selected if path not in staged_away]
    if to_stage:
        staged = stage_mod.stage_files(root, to_stage)
        if staged.failed:
            raise CliError(_scrub(staged.stderr or staged.stdout))
    result = commit_mod.commit_staged_paths(root, draft, selected)
    if result.failed:
        raise CliError(_scrub(result.stderr or result.stdout))
    ai_drafts.discard(root)
    ai_drafts.signal_change()
    print(f"Committed {len(args.files)} file(s) in {entry.name}: {draft.message.splitlines()[0]}")
    if args.push:
        _upload(entry)


def _upload(entry: RepoEntry) -> None:
    """
    Sends a project's unsent commits.

    Args:
        entry: Project to send.

    Returns:
        None

    Raises:
        CliError: When nothing could be sent.
    """

    result = pusher.push_one(PullJob(path=Path(entry.path), key=entry.key, name=entry.name))
    ai_drafts.signal_change()
    if result.state == RESULT_PUSHED:
        print(f"Uploaded {result.commits} commit(s) of {entry.name}.")
        return
    if result.state == RESULT_CURRENT:
        print(f"Nothing to upload for {entry.name}.")
        return
    reason = i18n.t(result.reason_key) if result.reason_key else "unknown reason"
    detail = f"\n{_scrub(result.detail)}" if result.detail else ""
    raise CliError(f"Not uploaded: {reason}{detail}")


def _push(args: argparse.Namespace, settings: AppSettings) -> None:
    """
    Uploads the unsent commits of a project.

    Args:
        args: Parsed command line.
        settings: Current settings.

    Returns:
        None
    """

    _require(settings.ai_push, "upload")
    entry = _project(args.repo)
    state = _state(Path(entry.path))
    if state.ahead > 1 and not args.all:
        listed = run(["log", "--format=  %h %s", "@{upstream}..HEAD"], cwd=entry.path, read_only=True)
        raise CliError(
            f"Nothing uploaded: {state.ahead} commits are waiting. "
            f"Add --all if all of them are meant to go out.\n{listed.stdout.rstrip()}"
        )
    _upload(entry)


def build_parser() -> argparse.ArgumentParser:
    """
    Describes the command line.

    Returns:
        argparse.ArgumentParser: The parser.
    """

    parser = argparse.ArgumentParser(
        prog=COMMAND_NAME,
        description=f"Lets AI tools work with the projects listed in {APP_NAME}.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, run, text: str) -> argparse.ArgumentParser:  # noqa: ANN001
        command = commands.add_parser(name, help=text, description=text)
        command.add_argument("--repo", default="", metavar="PATH", help="Project folder, default: here.")
        command.set_defaults(run=run)
        return command

    def add_all(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--all", action="store_true", help="Upload earlier waiting commits along with the new one."
        )

    def add_message(command: argparse.ArgumentParser) -> None:
        command.add_argument("-m", "--message", required=True, help="Commit title.")
        command.add_argument("-d", "--description", default="", help="Commit body.")

    add("status", _status, "Show changed files and what is allowed, as JSON.")
    suggest = add("suggest", _suggest, "Put a commit message into Branchly's commit box.")
    add_message(suggest)
    suggest.add_argument("--by", default="", metavar="NAME", help="Name of the tool, shown in Branchly.")
    commit = add("commit", _commit, "Commit exactly the named files.")
    add_message(commit)
    commit.add_argument("--push", action="store_true", help="Upload afterwards.")
    commit.add_argument("files", nargs="+", metavar="FILE")
    add_all(commit)
    add_all(add("push", _push, "Upload the unsent commits."))
    return parser


def main(argv: list[str] | None = None) -> int:
    """
    Runs one command.

    Args:
        argv: Arguments after the command name. Defaults to ``sys.argv[1:]``.

    Returns:
        int: Process exit code.
    """

    args = build_parser().parse_args(argv)
    i18n.set_language("en")
    try:
        args.run(args, load_settings())
    except CliError as error:
        print(str(error), file=sys.stderr)
        return error.code
    except OSError as error:
        print(f"Failed: {error}", file=sys.stderr)
        return EXIT_FAILED
    return EXIT_OK


def launcher_path() -> Path:
    """
    Returns where the command gets installed.

    Returns:
        Path: A folder that is on the search path of a usual desktop account.
    """

    if paths.is_windows():
        base = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
        return Path(base) / "Microsoft" / "WindowsApps" / f"{COMMAND_NAME}.bat"
    return Path.home() / ".local" / "bin" / COMMAND_NAME


def _launcher_text() -> str:
    """
    Builds the script that starts the command with Branchly's own interpreter.

    Returns:
        str: Content of the launcher.
    """

    if paths.IS_FROZEN:
        command = [str(paths.executable()), "cli"]
    else:
        interpreter = paths.venv_python_path(paths.project_root())
        python = str(interpreter) if interpreter.exists() else sys.executable
        command = [python, str(paths.project_root() / "run.py"), "cli"]
    if paths.is_windows():
        quoted = " ".join(f'"{part}"' for part in command)
        return f"@echo off\r\n{quoted} %*\r\n"
    return f'#!/bin/sh\nexec {shlex.join(command)} "$@"\n'


def install_launcher() -> Path:
    """
    Writes the command into the user's program folder.

    Returns:
        Path: The installed file.

    Raises:
        OSError: When it cannot be written.
    """

    # The Windows single-file program has no console, so the calling tool would
    # get neither output nor messages from it.
    if paths.IS_FROZEN and paths.is_windows():
        raise OSError(i18n.t("settings.ai_needs_source"))
    target = launcher_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_launcher_text(), encoding="utf-8", newline="")
    if not paths.is_windows():
        target.chmod(0o755)
    return target


def instructions() -> str:
    """
    Returns the text to paste into an AI tool's instruction file.

    Returns:
        str: How to use the command.
    """

    command = launcher_path()
    return (
        f"Git work in projects listed in {APP_NAME} goes through {command}:\n"
        f"- `{COMMAND_NAME} status` shows the changed files and what you are allowed to do.\n"
        f'- After finishing work: `{COMMAND_NAME} suggest --by "<your name>" -m "<commit title>"`.\n'
        f'- To commit, if allowed: `{COMMAND_NAME} commit -m "<commit title>" <file> <file>`, '
        "naming only the files you changed. Add `--push` to upload, if allowed.\n"
        "- `--all` also uploads earlier waiting commits. Use it only when the user asked for that.\n"
        "- Commit titles are English, `type(scope): subject`, without a co-author line.\n"
        "- Exit code 3 means the user has not allowed the action. Do not work around it.\n"
    )
