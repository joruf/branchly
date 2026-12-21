"""
A window that closes while an update check is still running must not take the
process down with it.
"""

from __future__ import annotations

import time
import unittest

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


if __name__ == "__main__":
    unittest.main()
