"""
The command for AI tools: what it may do, and what it refuses.
"""

from __future__ import annotations

import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from config.app_settings import AppSettings, save_settings
from services import ai_cli, ai_drafts
from services.registry import load_registry

from .support import requires_git, temp_repo, temp_repo_pair


class _Cli(unittest.TestCase):
    """
    Runs the command with a configuration folder of its own.
    """

    def setUp(self) -> None:
        base = TemporaryDirectory()
        self.addCleanup(base.cleanup)
        patched = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": base.name, "APPDATA": base.name})
        patched.start()
        self.addCleanup(patched.stop)

    def allow(self, **switches: bool) -> None:
        save_settings(AppSettings(**switches))

    def register(self, root: Path) -> None:
        registry = load_registry()
        registry.add(root)
        self.assertTrue(registry.save())

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = ai_cli.main(list(args))
        return code, out.getvalue(), err.getvalue()


@requires_git
class PermissionTests(_Cli):
    def test_commit_is_refused_until_it_is_allowed(self) -> None:
        with temp_repo() as repo:
            self.register(repo.root)
            repo.write("a.txt", "x\n")
            before = repo.head()

            code, _out, err = self.run_cli(
                "commit", "--repo", str(repo.root), "-m", "feat: a", str(repo.root / "a.txt")
            )

            self.assertEqual(ai_cli.EXIT_NOT_ALLOWED, code)
            self.assertIn("AI access", err)
            self.assertEqual(before, repo.head())

    def test_push_needs_its_own_switch(self) -> None:
        with temp_repo() as repo:
            self.register(repo.root)
            self.allow(ai_commit=True)
            repo.write("a.txt", "x\n")
            before = repo.head()

            code, _out, _err = self.run_cli(
                "commit", "--repo", str(repo.root), "--push", "-m", "feat: a", str(repo.root / "a.txt")
            )

            self.assertEqual(ai_cli.EXIT_NOT_ALLOWED, code)
            self.assertEqual(before, repo.head())

    def test_a_project_outside_the_list_is_refused(self) -> None:
        with temp_repo() as repo:
            self.allow(ai_commit=True)

            code, _out, err = self.run_cli("status", "--repo", str(repo.root))

            self.assertEqual(ai_cli.EXIT_FAILED, code)
            self.assertIn("not in Branchly's project list", err)

    def test_only_an_explicit_true_grants_a_permission(self) -> None:
        settings = AppSettings.from_dict({"ai_commit": "no", "ai_push": 1, "auto_pull": "yes"})

        self.assertEqual((False, False, False), (settings.ai_commit, settings.ai_push, settings.auto_pull))


@requires_git
class CommitTests(_Cli):
    def test_only_the_named_files_are_committed(self) -> None:
        with temp_repo() as repo:
            self.register(repo.root)
            self.allow(ai_commit=True)
            repo.commit_file("old.txt", "old\n")
            repo.write("mine.txt", "mine\n")
            repo.write("theirs.txt", "theirs\n")
            repo.git("add", "theirs.txt")
            (repo.root / "old.txt").unlink()

            code, _out, err = self.run_cli(
                "commit",
                "--repo",
                str(repo.root),
                "-m",
                "feat: add mine",
                str(repo.root / "mine.txt"),
                str(repo.root / "old.txt"),
            )

            self.assertEqual((ai_cli.EXIT_OK, ""), (code, err))
            names = repo.git("show", "--name-only", "--format=%s", "HEAD").stdout.split()
            self.assertEqual(["feat:", "add", "mine", "mine.txt", "old.txt"], names)
            self.assertIn("A  theirs.txt", repo.git("status", "--porcelain").stdout)

    def test_a_staged_deletion_can_be_committed(self) -> None:
        with temp_repo() as repo:
            self.register(repo.root)
            self.allow(ai_commit=True)
            repo.commit_file("gone.txt", "x\n")
            repo.git("rm", "-q", "gone.txt")

            code, _out, err = self.run_cli(
                "commit", "--repo", str(repo.root), "-m", "chore: drop", str(repo.root / "gone.txt")
            )

            self.assertEqual((ai_cli.EXIT_OK, ""), (code, err))
            self.assertEqual("", repo.git("status", "--porcelain").stdout)

    def test_one_unknown_name_refuses_the_whole_commit(self) -> None:
        with temp_repo() as repo:
            self.register(repo.root)
            self.allow(ai_commit=True)
            repo.write("a.txt", "x\n")
            before = repo.head()

            code, _out, err = self.run_cli(
                "commit",
                "--repo",
                str(repo.root),
                "-m",
                "feat: a",
                str(repo.root / "a.txt"),
                str(repo.root / ".." / "outside.txt"),
            )

            self.assertEqual(ai_cli.EXIT_FAILED, code)
            self.assertIn("outside.txt", err)
            self.assertEqual(before, repo.head())

    def test_commit_and_upload(self) -> None:
        with temp_repo_pair() as (first, _second, _server):
            self.register(first.root)
            self.allow(ai_commit=True, ai_push=True)
            first.write("a.txt", "x\n")

            code, out, err = self.run_cli(
                "commit", "--repo", str(first.root), "--push", "-m", "feat: a", str(first.root / "a.txt")
            )

            self.assertEqual((ai_cli.EXIT_OK, ""), (code, err))
            self.assertIn("Uploaded 1", out)


@requires_git
class UploadGuardTests(_Cli):
    def test_earlier_commits_need_an_explicit_all(self) -> None:
        with temp_repo_pair() as (first, _second, _server):
            self.register(first.root)
            self.allow(ai_commit=True, ai_push=True)
            first.commit_file("private.txt", "x\n", "wip: not yet")
            first.write("a.txt", "x\n")
            before = first.head()

            code, _out, err = self.run_cli(
                "commit", "--repo", str(first.root), "--push", "-m", "feat: a", str(first.root / "a.txt")
            )
            self.assertEqual((ai_cli.EXIT_FAILED, before), (code, first.head()))
            self.assertIn("--all", err)

            first.commit_file("more.txt", "x\n", "wip: more")
            code, _out, err = self.run_cli("push", "--repo", str(first.root))
            self.assertEqual(ai_cli.EXIT_FAILED, code)
            self.assertIn("wip: not yet", err)

            code, out, _err = self.run_cli("push", "--repo", str(first.root), "--all")
            self.assertEqual(ai_cli.EXIT_OK, code)
            self.assertIn("Uploaded 2", out)


@requires_git
class SuggestionTests(_Cli):
    def test_a_suggestion_is_stored_and_reported(self) -> None:
        with temp_repo() as repo:
            self.register(repo.root)

            code, _out, _err = self.run_cli(
                "suggest", "--repo", str(repo.root), "-m", "fix: a\nbug", "--by", "Tool"
            )

            self.assertEqual(ai_cli.EXIT_OK, code)
            draft = ai_drafts.load(load_registry().entries[0].path)
            assert draft is not None
            self.assertEqual(("fix: a bug", "Tool"), (draft.summary, draft.author))

    def test_status_names_the_files_and_the_switches(self) -> None:
        with temp_repo() as repo:
            self.register(repo.root)
            repo.write("a.txt", "x\n")

            code, out, _err = self.run_cli("status", "--repo", str(repo.root))

            data = json.loads(out)
            self.assertEqual(ai_cli.EXIT_OK, code)
            self.assertEqual(["a.txt"], [item["path"] for item in data["files"]])
            self.assertEqual({"suggest": True, "commit": False, "push": False}, data["allowed"])

    def test_a_broken_draft_file_is_ignored(self) -> None:
        with temp_repo() as repo:
            ai_drafts.save(ai_drafts.AiDraft(repo=str(repo.root), summary="ok"))
            for item in ai_drafts.drafts_dir().glob("*.json"):
                item.write_text("[1,", encoding="utf-8")

            self.assertIsNone(ai_drafts.load(repo.root))

    def test_an_address_with_a_password_is_never_printed(self) -> None:
        self.assertEqual(
            "fatal: https://***@github.com/o/r.git",
            ai_cli._scrub("fatal: https://user:secret@github.com/o/r.git"),
        )


if __name__ == "__main__":
    unittest.main()
