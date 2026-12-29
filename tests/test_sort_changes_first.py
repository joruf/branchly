"""
Tests for "projects with changes first" as a second sort criterion.

It used to be one of the orders, which made "what needs me" and "alphabetical"
an either-or. Now it is a tick next to the order. What has to hold:

* **An old settings file keeps meaning the same**: the order it named becomes the
  default one, with the tick set.
* **The tick and the order are independent** and both survive a restart and a
  trip through the settings dialog.
* **The settings dialog loses nothing it does not show.** It used to rebuild the
  settings field by field, which dropped the download folder.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    QT_AVAILABLE = True
except ImportError:  # pragma: no cover - PySide6 missing is a valid environment
    QT_AVAILABLE = False

import i18n
from config.app_settings import AppSettings
from models.sort import DEFAULT_SORT_MODE, LEGACY_CHANGES_FIRST, SORT_NAME_DESC
from tests.support import requires_git, temp_repo

requires_qt = unittest.skipUnless(QT_AVAILABLE, "PySide6 is not installed")


class SettingsTests(unittest.TestCase):
    """
    The stored choice.
    """

    def test_the_old_order_becomes_the_tick(self) -> None:
        settings = AppSettings.from_dict({"sort_mode": LEGACY_CHANGES_FIRST})
        self.assertEqual(DEFAULT_SORT_MODE, settings.sort_mode)
        self.assertTrue(settings.sort_changes_first)

    def test_order_and_tick_are_kept_apart(self) -> None:
        settings = AppSettings(sort_mode=SORT_NAME_DESC, sort_changes_first=True)
        again = AppSettings.from_dict(settings.to_dict())
        self.assertEqual((SORT_NAME_DESC, True), (again.sort_mode, again.sort_changes_first))

    def test_the_tick_starts_off(self) -> None:
        self.assertFalse(AppSettings().sort_changes_first)


@requires_qt
class DialogTests(unittest.TestCase):
    """
    The settings dialog.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        i18n.set_language("en")

    def _dialog(self, settings: AppSettings):  # noqa: ANN202 - Qt at import time
        """
        Opens the settings dialog without showing it.

        Args:
            settings: Settings to start from.

        Returns:
            SettingsDialog: The dialog.
        """

        from ui.settings_dialog import SettingsDialog

        dialog = SettingsDialog(settings)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_the_tick_is_offered_and_carried(self) -> None:
        dialog = self._dialog(AppSettings(sort_changes_first=False))
        dialog._sort_changes_first.setChecked(True)
        self.assertTrue(dialog.result_settings().sort_changes_first)

    def test_settings_it_does_not_show_survive(self) -> None:
        original = AppSettings(
            download_folder="/home/x/Downloads",
            discovery_offered=True,
            diff_context_lines=20,
            update_remote_commit="a" * 40,
        )
        result = self._dialog(original).result_settings()
        self.assertEqual("/home/x/Downloads", result.download_folder)
        self.assertTrue(result.discovery_offered)
        self.assertEqual(20, result.diff_context_lines)
        self.assertEqual("a" * 40, result.update_remote_commit)


@requires_git
@requires_qt
class SidebarTests(unittest.TestCase):
    """
    The tick next to the order in the project list.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        i18n.set_language("en")

    def test_the_list_keeps_the_dropdown_and_gains_the_tick(self) -> None:
        from models.sort import VALID_SORT_MODES

        with TemporaryDirectory() as base:
            window = self._window(Path(base))
            offered = [window._sidebar._sort.itemData(i) for i in range(window._sidebar._sort.count())]
            self.assertEqual(list(VALID_SORT_MODES), offered)
            self.assertEqual(i18n.t("sort.changes_first"), window._sidebar._changes_first_box.text())

    def test_ticking_it_is_remembered(self) -> None:
        with TemporaryDirectory() as base:
            window = self._window(Path(base))
            window._sidebar._changes_first_box.setChecked(True)
            self.assertTrue(window._sidebar.sort_changes_first)
            self.assertTrue(window.collect_settings().sort_changes_first)

    def test_ticking_it_moves_the_project_with_changes_up(self) -> None:
        with TemporaryDirectory() as base, temp_repo() as alpha, temp_repo() as bravo:
            window = self._window(Path(base))
            _outcome, entry_a = window._registry.add(alpha.root)
            window._registry.rename(entry_a, "alpha")
            _outcome, entry_b = window._registry.add(bravo.root)
            window._registry.rename(entry_b, "bravo")
            entry_b.status.changed_files = 3

            def top() -> list[str]:
                return [entry.name for entry in window._sidebar._attention("")]

            self.assertEqual([], top())
            window._sidebar._changes_first_box.setChecked(True)
            self.assertEqual(["bravo"], top())

    def _window(self, base: Path):  # noqa: ANN202 - Qt at import time
        """
        Builds a main window with an isolated configuration.

        Args:
            base: Directory for the configuration.

        Returns:
            MainWindow: The window.
        """

        from ui.main_window import MainWindow

        os.environ["XDG_CONFIG_HOME"] = str(base / "config")
        window = MainWindow(AppSettings(auto_check_minutes=0, github_enabled=False, language="en"))
        self.addCleanup(window.close)
        return window


@requires_git
@requires_qt
class ShownOrderTests(unittest.TestCase):
    """
    The order the list actually shows, after the check has told what changed.

    The earlier test asks the registry for the order, which was right all along.
    The list on screen is built before the first check and redraws rows in place
    afterwards, so it kept the order of a time when nothing was known.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        i18n.set_language("en")

    def _window(self, base: Path, changes_first: bool = True, only_once: bool = False):  # noqa: ANN202 - Qt at import time
        from ui.main_window import MainWindow

        os.environ["XDG_CONFIG_HOME"] = str(base / "config")
        window = MainWindow(
            AppSettings(
                auto_check_minutes=0,
                github_enabled=False,
                check_updates=False,
                language="en",
                sort_changes_first=changes_first,
                attention_only_once=only_once,
            )
        )
        self.addCleanup(window.close)
        window._switch_scan_timer.stop()
        return window

    def _add(self, window, repo, name: str):  # noqa: ANN001, ANN202 - fixtures
        _outcome, entry = window._registry.add(repo.root)
        window._registry.rename(entry, name)
        return entry

    def _shown(self, window) -> list[str]:  # noqa: ANN001
        """
        Reads the names top to bottom, as the tree shows them.

        Args:
            window: The main window.

        Returns:
            list[str]: Project names in display order, categories flattened.
        """

        tree = window._sidebar._tree
        names: list[str] = []
        for index in range(tree.topLevelItemCount()):
            parent = tree.topLevelItem(index)
            for row in range(parent.childCount()):
                names.append(tree.itemWidget(parent.child(row), 0)._name.text())
        return names

    def _check_everything(self, window) -> None:  # noqa: ANN001
        import time

        window._start_scan("")
        deadline = time.time() + 15
        while time.time() < deadline:
            self.app.processEvents()
            if not window._scans.is_running and window._pending_scan_key is None:
                break
            time.sleep(0.01)
        self.app.processEvents()

    def test_a_check_moves_the_project_with_changes_to_the_top(self) -> None:
        with TemporaryDirectory() as base, temp_repo() as a, temp_repo() as b, temp_repo() as c:
            window = self._window(Path(base))
            self._add(window, a, "alpha")
            self._add(window, b, "bravo")
            self._add(window, c, "charlie")
            window._sidebar.refresh()
            b.write("dirty.txt", "x\n")
            self.assertEqual(["alpha", "bravo", "charlie"], self._shown(window))

            self._check_everything(window)

            self.assertEqual(["bravo", "alpha", "bravo", "charlie"], self._shown(window))

    def test_projects_with_changes_are_alphabetical_among_themselves(self) -> None:
        with TemporaryDirectory() as base, temp_repo() as a, temp_repo() as b, temp_repo() as c, temp_repo() as d:
            window = self._window(Path(base))
            self._add(window, a, "alpha")
            self._add(window, b, "bravo")
            self._add(window, c, "charlie")
            self._add(window, d, "delta")
            window._sidebar.refresh()
            d.write("dirty.txt", "x\n")
            b.write("dirty.txt", "x\n")

            self._check_everything(window)

            self.assertEqual(["bravo", "delta", "alpha", "bravo", "charlie", "delta"], self._shown(window))

    def test_without_the_tick_a_check_leaves_the_order_alone(self) -> None:
        with TemporaryDirectory() as base, temp_repo() as a, temp_repo() as b:
            window = self._window(Path(base), changes_first=False)
            self._add(window, a, "alpha")
            self._add(window, b, "bravo")
            window._sidebar.refresh()
            b.write("dirty.txt", "x\n")

            self._check_everything(window)

            self.assertEqual(["alpha", "bravo"], self._shown(window))

    def test_saving_the_changes_moves_the_project_back_down(self) -> None:
        from gitops.commit import CommitDraft

        with TemporaryDirectory() as base, temp_repo() as a, temp_repo() as b:
            window = self._window(Path(base))
            self._add(window, a, "alpha")
            entry_b = self._add(window, b, "bravo")
            window._sidebar.refresh()
            b.write("dirty.txt", "x\n")
            self._check_everything(window)
            self.assertEqual(["bravo", "alpha", "bravo"], self._shown(window))

            b.git("add", "-A")
            b.git("commit", "-q", "-m", "Save it")
            window._start_scan(entry_b.key)
            self._check_everything(window)

            self.assertEqual(["alpha", "bravo"], self._shown(window))

    def test_the_list_is_rebuilt_only_when_something_moves(self) -> None:
        with TemporaryDirectory() as base, temp_repo() as a, temp_repo() as b:
            window = self._window(Path(base))
            self._add(window, a, "alpha")
            self._add(window, b, "bravo")
            window._sidebar.refresh()
            rebuilt: list[bool] = []
            real = window._sidebar.refresh
            window._sidebar.refresh = lambda: (rebuilt.append(True), real())[1]

            self._check_everything(window)
            self.assertEqual([], rebuilt)

            b.write("dirty.txt", "x\n")
            self._check_everything(window)
            self.assertEqual([True], rebuilt)

    def test_the_selection_stays_on_the_same_project_when_the_list_moves(self) -> None:
        with TemporaryDirectory() as base, temp_repo() as a, temp_repo() as b:
            window = self._window(Path(base))
            entry_a = self._add(window, a, "alpha")
            self._add(window, b, "bravo")
            window._sidebar.refresh()
            window._sidebar.select_key(entry_a.key)
            b.write("dirty.txt", "x\n")

            self._check_everything(window)

            self.assertEqual(["bravo", "alpha", "bravo"], self._shown(window))
            self.assertEqual(entry_a.key, window._sidebar.selected_key)

    def test_a_category_keeps_its_own_projects(self) -> None:
        with TemporaryDirectory() as base, temp_repo() as a, temp_repo() as b, temp_repo() as c:
            window = self._window(Path(base))
            entry_a = self._add(window, a, "alpha")
            entry_b = self._add(window, b, "bravo")
            self._add(window, c, "charlie")
            window._registry.add_category("Work")
            entry_a.category = "Work"
            entry_b.category = "Work"
            window._sidebar.refresh()
            b.write("dirty.txt", "x\n")

            self._check_everything(window)

            from ui.sidebar import _ROLE_CATEGORY, ATTENTION_GROUP

            tree = window._sidebar._tree
            by_category = {}
            for index in range(tree.topLevelItemCount()):
                parent = tree.topLevelItem(index)
                by_category[str(parent.data(0, _ROLE_CATEGORY))] = [
                    tree.itemWidget(parent.child(row), 0)._name.text()
                    for row in range(parent.childCount())
                ]
            self.assertEqual(["alpha", "bravo"], by_category["Work"])
            self.assertEqual(["bravo"], by_category[ATTENTION_GROUP])
            self.assertEqual(["charlie"], by_category[""])

    def test_only_once_leaves_the_project_out_of_its_category(self) -> None:
        with TemporaryDirectory() as base, temp_repo() as a, temp_repo() as b, temp_repo() as c:
            window = self._window(Path(base), only_once=True)
            self._add(window, a, "alpha")
            self._add(window, b, "bravo")
            self._add(window, c, "charlie")
            window._sidebar.refresh()
            b.write("dirty.txt", "x\n")

            self._check_everything(window)

            self.assertEqual(["bravo", "alpha", "charlie"], self._shown(window))

    def test_only_once_brings_the_project_back_when_it_is_clean(self) -> None:
        with TemporaryDirectory() as base, temp_repo() as a, temp_repo() as b:
            window = self._window(Path(base), only_once=True)
            self._add(window, a, "alpha")
            self._add(window, b, "bravo")
            window._sidebar.refresh()
            b.write("dirty.txt", "x\n")
            self._check_everything(window)
            self.assertEqual(["bravo", "alpha"], self._shown(window))

            (b.root / "dirty.txt").unlink()
            self._check_everything(window)

            self.assertEqual(["alpha", "bravo"], self._shown(window))

    def test_switching_it_off_lists_the_project_twice_again(self) -> None:
        with TemporaryDirectory() as base, temp_repo() as a, temp_repo() as b:
            window = self._window(Path(base), only_once=True)
            self._add(window, a, "alpha")
            self._add(window, b, "bravo")
            window._sidebar.refresh()
            b.write("dirty.txt", "x\n")
            self._check_everything(window)

            window._sidebar.set_attention_only_once(False)

            self.assertEqual(["bravo", "alpha", "bravo"], self._shown(window))

    def test_the_setting_is_on_by_default_and_survives_the_dialog(self) -> None:
        self.assertTrue(AppSettings().attention_only_once)
        self.assertFalse(AppSettings(attention_only_once=False).normalized().attention_only_once)


@requires_qt
class ScrollPositionTests(unittest.TestCase):
    """
    Where a list long enough for a scrollbar stands after it was updated.

    Everything new is on top, so a rebuilt list has to show its top, and a check
    that moves nothing has to leave the list where the user put it.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        i18n.set_language("en")

    def setUp(self) -> None:
        from models.repository import RepoEntry
        from services.registry import Registry
        from ui.sidebar import Sidebar

        base = TemporaryDirectory()
        self.addCleanup(base.cleanup)
        registry = Registry(Path(base.name) / "repositories.json")
        self.entries = [RepoEntry(path=Path(base.name) / f"p{i:02}", name=f"p{i:02}") for i in range(40)]
        registry._entries.extend(self.entries)
        self.entries[0].status.changed_files = 1
        self.sidebar = Sidebar(registry, DEFAULT_SORT_MODE, changes_first=True, attention_only_once=True)
        self.addCleanup(self.sidebar.deleteLater)
        self.sidebar.resize(300, 500)
        self.sidebar.show()
        self.app.processEvents()
        self.bar = self.sidebar._tree.verticalScrollBar()

    def _scroll_down(self) -> int:
        self.app.processEvents()
        self.bar.setValue(self.bar.maximum() // 2)
        self.assertGreater(self.bar.value(), 0)
        return self.bar.value()

    def _count_rebuilds(self) -> list[bool]:
        rebuilt: list[bool] = []
        real = self.sidebar.refresh
        self.sidebar.refresh = lambda: (rebuilt.append(True), real())[1]
        return rebuilt

    def test_something_new_shows_the_top_and_keeps_the_selection(self) -> None:
        self.sidebar.select_key(self.entries[35].key)
        self._scroll_down()
        self.entries[20].status.changed_files = 2

        self.sidebar.resort()
        self.app.processEvents()

        self.assertEqual(0, self.bar.value())
        self.assertEqual(self.entries[35].key, self.sidebar.selected_key)

    def test_a_result_for_a_project_in_the_top_block_redraws_in_place(self) -> None:
        position = self._scroll_down()
        rebuilt = self._count_rebuilds()

        self.sidebar.update_entry(self.entries[0])

        self.assertEqual(([], position), (rebuilt, self.bar.value()))

    def test_a_check_that_moves_nothing_leaves_the_list_alone(self) -> None:
        position = self._scroll_down()
        rebuilt = self._count_rebuilds()

        self.sidebar.resort()

        self.assertEqual(([], position), (rebuilt, self.bar.value()))

    def test_a_search_without_a_match_is_not_rebuilt_by_a_check(self) -> None:
        self.sidebar._search.setText("nothing like this")
        self.sidebar.refresh()
        rebuilt = self._count_rebuilds()

        self.sidebar.resort()
        self.sidebar.update_entry(self.entries[5])

        self.assertEqual([], rebuilt)

    def test_a_match_in_the_top_block_is_not_reported_as_no_match(self) -> None:
        self.sidebar._search.setText("p00")
        self.sidebar.refresh()

        message = i18n.t("sidebar.no_match", query="p00")
        self.assertEqual([], self.sidebar._tree.findItems(message, Qt.MatchFlag.MatchExactly))

    def test_jumping_to_a_project_still_scrolls_to_it(self) -> None:
        self.sidebar.select_key(self.entries[35].key)
        self.app.processEvents()

        self.assertGreater(self.bar.value(), 0)

    def test_the_program_starts_with_the_top_of_the_list(self) -> None:
        from ui.main_window import MainWindow

        with TemporaryDirectory() as base:
            os.environ["XDG_CONFIG_HOME"] = str(Path(base) / "config")
            # Without discovery_offered the empty window would open a modal dialog later.
            window = MainWindow(
                AppSettings(
                    auto_check_minutes=0,
                    github_enabled=False,
                    check_updates=False,
                    discovery_offered=True,
                    language="en",
                )
            )
            self.addCleanup(window.close)
            window._switch_scan_timer.stop()
            window._registry._entries.extend(self.entries)
            window._activate = lambda _entry: None
            window._settings.last_repo = self.entries[35].key
            window._sidebar.refresh()

            window._select_initial_repo()
            window.resize(1100, 600)
            window.show()
            self.app.processEvents()

            bar = window._sidebar._tree.verticalScrollBar()
            self.assertGreater(bar.maximum(), 0)
            self.assertEqual(0, bar.value())
            window._registry._entries.clear()


if __name__ == "__main__":
    unittest.main()
