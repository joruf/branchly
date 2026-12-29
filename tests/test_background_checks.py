"""
Keeping the list up to date by itself: folder checks, focus, automatic updates
and suggested commit messages.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import i18n
from config.app_settings import AppSettings
from models.repository import RepoEntry, RepoStatus
from services import ai_drafts, scanner

from .support import requires_git, temp_repo, temp_repo_pair

try:
    from PySide6.QtWidgets import QApplication

    requires_qt = unittest.skipUnless(True, "")
except ImportError:  # pragma: no cover - only without the dependency
    requires_qt = unittest.skip("PySide6 is not installed")


def _result(status: RepoStatus) -> scanner.ScanResult:
    return scanner.ScanResult(key="k", status=status)


class ApplyResultTests(unittest.TestCase):
    def _entry(self, **status: object) -> RepoEntry:
        entry = RepoEntry(path=Path("/nowhere"), name="p")
        entry.status = RepoStatus(**status)
        return entry

    def test_a_folder_check_keeps_what_the_server_said(self) -> None:
        entry = self._entry(head="a", incoming=3, checked_at=1.0, online_checked_at=1.0)

        scanner.apply_result(entry, _result(RepoStatus(head="a", checked_at=2.0)))

        self.assertEqual(3, entry.status.incoming)

    def test_a_moved_project_forgets_it(self) -> None:
        entry = self._entry(head="a", incoming=3, checked_at=1.0, online_checked_at=1.0)

        scanner.apply_result(entry, _result(RepoStatus(head="b", checked_at=2.0)))

        self.assertEqual(0, entry.status.incoming)

    def test_a_slow_server_answer_does_not_bring_back_old_files(self) -> None:
        entry = self._entry(head="a", changed_files=2, checked_at=5.0)

        scanner.apply_result(
            entry, _result(RepoStatus(head="a", incoming=1, checked_at=4.0, online_checked_at=6.0))
        )

        self.assertEqual((2, 1), (entry.status.changed_files, entry.status.incoming))


@requires_git
@requires_qt
class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        i18n.set_language("en")

    def _window(self, **settings: object):  # noqa: ANN202 - Qt at import time
        from ui.main_window import MainWindow

        base = TemporaryDirectory()
        self.addCleanup(base.cleanup)
        patched = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": base.name})
        patched.start()
        self.addCleanup(patched.stop)
        values = {
            "auto_check_minutes": 0,
            "server_check_minutes": 0,
            "github_enabled": False,
            "check_updates": False,
            "language": "en",
            "sort_changes_first": True,
            **settings,
        }
        window = MainWindow(AppSettings(**values))
        self.addCleanup(window.close)
        return window

    def _settle(self, window) -> None:  # noqa: ANN001
        for _round in range(6):
            window._scans.wait()
            window._server_scans.wait()
            window._auto_pulls.wait()
            self.app.processEvents()

    def _headings(self, window) -> list[str]:  # noqa: ANN001
        tree = window._sidebar._tree
        return [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())]

    def test_focus_finds_changes_in_a_project_that_is_not_open(self) -> None:
        with temp_repo() as a, temp_repo() as b:
            window = self._window()
            _outcome, first = window._registry.add(a.root)
            _outcome, second = window._registry.add(b.root)
            window._sidebar.refresh()
            window._activate(first)
            self._settle(window)
            self.assertNotIn("With changes  (1)", self._headings(window))
            b.write("new.txt", "x\n")

            window._focus_throttle.reset()
            window._refresh_on_focus()
            self._settle(window)

            self.assertEqual("With changes  (1)", self._headings(window)[0])
            self.assertTrue(second.status.is_dirty)

    def test_a_postponed_folder_check_stays_a_folder_check(self) -> None:
        with temp_repo() as repo:
            window = self._window()
            window._registry.add(repo.root)
            self._settle(window)
            asked: list[bool] = []
            window._scans.start = lambda requests: asked.append(requests[0].check_online) or False
            window._scans._running = True

            window._start_scan("", online=False)
            window._scans._running = False
            window._run_pending_scan()

            self.assertEqual([False, False], asked)

    def test_no_action_starts_on_a_project_being_updated(self) -> None:
        with temp_repo() as repo:
            window = self._window()
            _outcome, entry = window._registry.add(repo.root)
            window._auto_pull_keys = {entry.key}
            ran: list[bool] = []

            started = window._start_task(entry, "tasks.saving", lambda: ran.append(True), lambda _r: None)

            self.assertEqual((False, []), (started, ran))

    def test_no_direct_action_runs_on_a_project_being_updated(self) -> None:
        with temp_repo() as repo:
            window = self._window()
            _outcome, entry = window._registry.add(repo.root)
            window._entry = entry
            self.assertFalse(window._busy_guard())

            window._auto_pull_keys = {entry.key}

            self.assertTrue(window._busy_guard())

    def test_news_on_the_server_is_pulled_only_with_the_switch(self) -> None:
        for switch in (False, True):
            with self.subTest(switch=switch), temp_repo_pair() as (mine, other, _server):
                other.commit_file("news.txt", "x\n")
                other.git("push", "-q")
                window = self._window(auto_pull=switch)
                window._registry.add(mine.root)

                window._start_server_scan()
                self._settle(window)

                self.assertEqual(switch, (mine.root / "news.txt").exists())

    def test_unsaved_work_is_never_pulled_into(self) -> None:
        with temp_repo_pair() as (mine, other, _server):
            other.commit_file("news.txt", "x\n")
            other.git("push", "-q")
            mine.write("draft.txt", "unsaved\n")
            window = self._window(auto_pull=True)
            window._registry.add(mine.root)
            window._start_scan("", online=False)
            self._settle(window)

            window._start_server_scan()
            self._settle(window)

            self.assertFalse((mine.root / "news.txt").exists())

    def test_a_suggestion_fills_the_empty_box_only(self) -> None:
        with temp_repo() as repo:
            window = self._window()
            _outcome, entry = window._registry.add(repo.root)
            repo.write("a.txt", "x\n")
            window._activate(entry)
            ai_drafts.save(ai_drafts.AiDraft(repo=str(entry.path), summary="feat: a", author="<b>x"))

            window._reload_current()
            self.assertEqual("feat: a", window._changes.commit_draft().summary)
            self.assertFalse(window._changes._ai_hint.isHidden())

            window._changes._summary.setText("my own words")
            ai_drafts.save(ai_drafts.AiDraft(repo=str(entry.path), summary="feat: b"))
            window._reload_current()
            self.assertEqual("my own words", window._changes.commit_draft().summary)

    def test_discard_removes_the_suggestion(self) -> None:
        with temp_repo() as repo:
            window = self._window()
            _outcome, entry = window._registry.add(repo.root)
            repo.write("a.txt", "x\n")
            ai_drafts.save(ai_drafts.AiDraft(repo=str(entry.path), summary="feat: a"))
            window._activate(entry)

            window._discard_ai_draft()

            self.assertEqual("", window._changes.commit_draft().summary)
            self.assertIsNone(ai_drafts.load(entry.path))


if __name__ == "__main__":
    unittest.main()
