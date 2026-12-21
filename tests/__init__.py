"""Test suite. Run with: python -m unittest discover -s tests"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from ui.main_window import MainWindow
except ImportError:  # pragma: no cover - PySide6 missing is a valid environment
    MainWindow = None

if MainWindow is not None:
    # A window built by a test would otherwise ask GitHub for updates on a worker
    # thread; a slow network then outlives the test and the process aborts on exit.
    MainWindow._start_update_check = lambda self: None
