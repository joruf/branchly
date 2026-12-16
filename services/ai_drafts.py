"""
Commit messages an AI tool left for Branchly to show.

One small JSON file per project in the configuration folder. The command line
writes them, the window reads them, and neither needs the other to be running.
The content comes from outside the program, so it is checked for type and size
when it is read.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

import paths

MAX_SUMMARY = 200
MAX_DESCRIPTION = 5000
MAX_AUTHOR = 40
_MAX_FILE_BYTES = 64 * 1024

# Rewritten after every change made from outside, so that a watching window also
# notices a commit for which no draft existed.
_SIGNAL_NAME = ".changed"


@dataclass(frozen=True, slots=True)
class AiDraft:
    """
    A suggested commit message.

    Attributes:
        repo: Working tree root the message belongs to.
        summary: First line of the message.
        description: Optional body.
        author: Name of the tool that suggested it, empty when it gave none.
        created: Epoch timestamp of the suggestion.
    """

    repo: str
    summary: str
    description: str = ""
    author: str = ""
    created: float = 0.0


def drafts_dir() -> Path:
    """
    Returns the folder the drafts live in.

    Returns:
        Path: ``drafts`` inside the configuration directory.
    """

    return paths.user_config_dir() / "drafts"


def _path_for(repo: Path | str) -> Path:
    """
    Returns the draft file of one project.

    Args:
        repo: Working tree root.

    Returns:
        Path: A file name derived from the resolved path.
    """

    resolved = os.path.realpath(str(repo))
    digest = hashlib.sha256(resolved.encode("utf-8", "surrogateescape")).hexdigest()[:32]
    return drafts_dir() / f"{digest}.json"


def _write_atomic(target: Path, text: str) -> None:
    """
    Replaces a file in one step, so a reader never sees half of it.

    Args:
        target: File to write.
        text: Content.

    Returns:
        None

    Raises:
        OSError: When the folder or the file cannot be written.
    """

    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = target.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, target)


def clean_text(value: object, limit: int, single_line: bool = False) -> str:
    """
    Reduces outside input to plain text of a bounded length.

    Args:
        value: Candidate text.
        limit: Longest accepted length.
        single_line: Whether line breaks are folded into spaces.

    Returns:
        str: The text without control characters, empty when it is not a string.
    """

    if not isinstance(value, str):
        return ""
    kept = "".join(char for char in value if char in "\n\t" or char.isprintable())
    if single_line:
        kept = " ".join(kept.split())
    return kept.strip()[:limit]


def save(draft: AiDraft) -> None:
    """
    Stores a suggestion, replacing an earlier one for the same project.

    Args:
        draft: Suggestion to keep.

    Returns:
        None

    Raises:
        OSError: When the file cannot be written.
    """

    payload = {
        "repo": draft.repo,
        "summary": clean_text(draft.summary, MAX_SUMMARY, single_line=True),
        "description": clean_text(draft.description, MAX_DESCRIPTION),
        "author": clean_text(draft.author, MAX_AUTHOR, single_line=True),
        "created": draft.created or time.time(),
    }
    _write_atomic(_path_for(draft.repo), json.dumps(payload, ensure_ascii=False))


def load(repo: Path | str) -> AiDraft | None:
    """
    Reads the suggestion waiting for a project.

    Args:
        repo: Working tree root.

    Returns:
        AiDraft | None: The suggestion, or None when there is none or the file is
            unreadable, too large or malformed.
    """

    source = _path_for(repo)
    try:
        if source.stat().st_size > _MAX_FILE_BYTES:
            return None
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    summary = clean_text(data.get("summary"), MAX_SUMMARY, single_line=True)
    if not summary:
        return None
    created = data.get("created")
    return AiDraft(
        repo=str(repo),
        summary=summary,
        description=clean_text(data.get("description"), MAX_DESCRIPTION),
        author=clean_text(data.get("author"), MAX_AUTHOR, single_line=True),
        created=float(created) if isinstance(created, (int, float)) else 0.0,
    )


def discard(repo: Path | str) -> None:
    """
    Removes the suggestion of a project.

    Args:
        repo: Working tree root.

    Returns:
        None
    """

    try:
        _path_for(repo).unlink(missing_ok=True)
    except OSError:
        # A draft that cannot be removed is only offered again, which is harmless.
        pass


def signal_change() -> None:
    """
    Tells a watching window that a project was changed from outside.

    Returns:
        None
    """

    try:
        _write_atomic(drafts_dir() / _SIGNAL_NAME, str(time.time()))
    except OSError:
        # The window still notices on its next check.
        pass
