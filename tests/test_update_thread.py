"""
A window that closes while an update check is still running must not take the
process down with it.
"""

from __future__ import annotations

import threading
import time
import unittest
from unittest import mock

try:
    from PySide6.QtCore import QObject, QThread
    from PySide6.QtWidgets import QApplication

    QT_AVAILABLE = True
except ImportError:  # pragma: no cover - PySide6 missing is a valid environment
    QT_AVAILABLE = False

requires_qt = unittest.skipUnless(QT_AVAILABLE, "PySide6 is not installed")


@requires_qt
class RetiredThreadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_a_running_thread_is_kept_until_it_finishes(self) -> None:
        from ui import update_dialog

        parent = QObject()
        thread = QThread(parent)
        thread.start()
        update_dialog.retire_thread(thread, None)

        self.assertIsNone(thread.parent())
        self.assertEqual(1, len(update_dialog._RETIRED))

        thread.quit()
        thread.wait(2000)
        deadline = time.monotonic() + 2
        while update_dialog._RETIRED and time.monotonic() < deadline:
            self.app.processEvents()
        self.assertEqual([], update_dialog._RETIRED)

    def test_closing_the_dialog_keeps_a_check_that_is_still_waiting(self) -> None:
        from ui import update_dialog

        release = threading.Event()
        answer = object()

        def slow_check() -> object:
            release.wait(5)
            return answer

        shown: list[object] = []
        def record(_dialog: object, info: object) -> None:
            shown.append(info)

        with (
            mock.patch.object(update_dialog.updater, "check", slow_check),
            mock.patch.object(update_dialog, "RELEASE_WAIT_MS", 20),
            mock.patch.object(update_dialog.UpdateDialog, "_show_info", record),
        ):
            dialog = update_dialog.UpdateDialog()
            dialog.reject()
            self.assertEqual(1, len(update_dialog._RETIRED))

            release.set()
            deadline = time.monotonic() + 3
            while update_dialog._RETIRED and time.monotonic() < deadline:
                self.app.processEvents()

        self.assertEqual(([], []), (update_dialog._RETIRED, shown))


if __name__ == "__main__":
    unittest.main()
