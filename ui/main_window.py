"""
The main window.

This is the only module that knows about every other one, and its job is wiring:
turn a signal from a panel into a call on the git layer, then push the result back
into the panels. Nothing here parses git output or builds a query — that belongs
to ``gitops`` and ``services``.

Two rules it enforces on behalf of the whole program:

* Anything that can lose work asks first, in a sentence that says what would be
  lost. That check lives here because this is where the user's intent arrives.
* Long-running git calls go to a worker, so the window never freezes. Scans run
  in ``services.scheduler``; clone and token checks own their dialogs' threads.
"""

from __future__ import annotations

import html
import shutil
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QFileSystemWatcher, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import i18n
import paths
from config.app_settings import AppSettings, save_settings
from config.theme import (
    THEME_DARK,
    THEME_LIGHT,
    available_themes,
    build_application_stylesheet,
    get_theme_colors,
    set_current_theme,
)
from constants import (
    APP_AUTHOR,
    APP_AUTHOR_GITHUB,
    APP_COMPANY,
    APP_COMPANY_URL,
    APP_NAME,
    APP_TITLE,
    APP_VERSION_LABEL,
)
from github_api import token as token_store
from github_api.client import GitHubClient
from gitops import blobs
from gitops import branch as branch_mod
from gitops import conflict as conflict_mod
from gitops import diff as diff_mod
from gitops import ignore as ignore_mod
from gitops import remote as remote_mod
from gitops.commit import CommitDraft
from gitops.history import read_history
from gitops.refname import suggest_branch_name
from gitops.remote_url import github_slug
from gitops.runner import GitResult
from gitops.status import RepositoryState, git_dir, read_state
from models.repository import RepoEntry
from services import (
    ai_drafts,
    divergence as divergence_mod,
    git_credentials,
    github_discovery,
    github_rename,
    open_with,
    puller,
    remote_link,
    scanner,
    updater,
)
from services import committer as committer_mod
from services import revert as revert_mod
from services import adopt as adopt_mod
from services import unrelated as unrelated_mod
from services.registry import ADD_DUPLICATE, ADD_NOT_A_REPOSITORY, ADD_OK, load_registry
from services.scheduler import (
    AutoCheckScheduler,
    PullCoordinator,
    RefreshThrottle,
    ScanCoordinator,
)
from services.tasks import BackgroundTasks
from ui import changes_panel as changes_panel_mod
from ui.changes_panel import ChangesPanel
from ui.clone_dialog import CloneDialog
from ui.commit_files_dialog import CommitFilesDialog, ViewOptions
from ui.conflict_dialog import ConflictDialog
from ui.diff_view import DiffView
from ui.discover_dialog import DiscoverDialog
from ui.adopt_dialog import AdoptDialog
from ui.divergence_dialog import MODE_ADOPT, DivergenceDialog
from ui.unrelated_dialog import ADOPT_RESULT, UnrelatedDialog
from ui.github_dialogs import CreateRepositoryDialog
from ui.github_discover_dialog import GitHubDiscoverDialog
from ui.github_lists import GitHubContext
from ui.github_panel import GitHubPanel
from ui.github_worker import ApiRunner
from ui.gitignore_dialog import GitignoreDialog
from ui.graph_view import GraphView
from ui.link_remote_dialog import AFTER_FETCH, LinkRemoteDialog
from ui.pull_all_dialog import MODE_PULL, MODE_PUSH, BulkMode, PullAllDialog
from ui.revert_dialog import RevertDialog
from ui.settings_dialog import SettingsDialog
from ui.sidebar import Sidebar
from ui.signin_dialog import SignInDialog
from ui.tag_dialog import TagDialog
from ui.update_dialog import UpdateDialog, build_update_thread, describe_update, retire_thread
from ui.widgets import FlowLayout, InlineMessage, refresh_theme_aware

TAB_CHANGES = 0
TAB_GRAPH = 1
TAB_GITHUB = 2

# Delay before the startup update check runs. Long enough that the first scan and
# the first repository are already on screen: news about Branchly itself is never
# more urgent than the window being usable.
UPDATE_CHECK_DELAY_MS = 4000

# Long enough for the window to be painted first, so the search dialog opens
# on top of something rather than into a grey rectangle.
DISCOVERY_OFFER_DELAY_MS = 700

# What each theme is called in the Appearance menu, and what the entry explains.
THEME_LABEL_KEYS: dict[str, str] = {
    THEME_DARK: "theme.dark",
    THEME_LIGHT: "theme.light",
}
THEME_TIP_KEYS: dict[str, str] = {
    THEME_DARK: "tip.theme_dark",
    THEME_LIGHT: "tip.theme_light",
}

# How long the window stays quiet after a focus-driven refresh. Alt-tabbing
# between an editor and Branchly a dozen times must not mean a dozen rounds of
# reading the working tree.
FOCUS_REFRESH_COOLDOWN_SECONDS = 2.0

# Settle time after the selected repository changed. Arrowing down the project
# list would otherwise start a scan for every repository passed on the way.
SWITCH_SCAN_DEBOUNCE_MS = 300

# The servers are asked a moment after the folders were read on startup.
SERVER_CHECK_DELAY_MS = 3000

ACTION_UPDATE_INSTALL = "update.install"
ACTION_UPDATE_LATER = "update.later"
ACTION_PUSH_REJECTED_FIX = "push_rejected_fix"

# The hourglass of an action under way, two pictures that take turns, and how long
# each stays. Slow enough to be calm, quick enough to be seen to move.
HOURGLASS_FRAMES = ("\u23f3", "\u231b")
HOURGLASS_INTERVAL_MS = 500


class MainWindow(QMainWindow):
    """
    The application window.
    """

    def __init__(self, settings: AppSettings) -> None:
        """
        Args:
            settings: Settings already applied to theme and language.
        """

        super().__init__()
        self._settings = settings
        self._registry = load_registry()
        self._entry: RepoEntry | None = None
        # What was typed into the commit box, per project, while switching
        # between projects. Memory only: a half written message is worth keeping
        # for the session, not across a restart.
        self._drafts: dict[str, CommitDraft] = {}
        # Per project, the suggested message last put into the box, to tell it
        # apart from something the user typed.
        self._ai_applied: dict[str, tuple[str, str]] = {}
        # Projects the running background pull has moved so far.
        self._auto_pulled = 0
        # Projects it has not finished yet. No action of the user's may start on
        # one of them, or two git processes would write to the same folder.
        self._auto_pull_keys: set[str] = set()
        self._state: RepositoryState | None = None
        self._github = GitHubClient(token_store.load() if settings.github_enabled else "")
        # The sidebar badge is fetched here rather than in the panel: it has to
        # keep working while the user is looking at a different tab.
        self._github_runner = ApiRunner(self)
        self._pending_github_key = ""
        self._viewer_login = ""
        self._update_thread = None
        self._update_worker = None
        self._discovery_offered_this_run = False
        self._focus_throttle = RefreshThrottle(FOCUS_REFRESH_COOLDOWN_SECONDS)
        # Set the moment the window starts closing. Refreshing now happens on
        # focus and on every project switch, so without this a scan could still
        # be started after closeEvent already waited for the running ones, and
        # Qt aborts the process when a thread outlives its pool.
        self._closing = False
        # Set when a scan was asked for while another batch was running, so it
        # can be made good once that batch is done rather than silently lost.
        self._pending_scan_key: str | None = None
        # Whether the postponed look at every project should ask the servers too.
        self._pending_scan_online = False
        # Per file, the blocks the user took out of the next commit. Stored the
        # way the file selection is stored, as the exceptions rather than the
        # rule: everything counts until somebody says otherwise, and a key that
        # no longer matches any block is simply ignored, so a file changing under
        # the selection cleans it up by itself.
        self._hunk_selection: dict[str, set[str]] = {}
        self._update_info: updater.UpdateInfo | None = None
        self._restart_after_update = False
        # Last diverged project the user dismissed without fixing: key plus the
        # ahead/behind counts at that moment. Reloads must not reopen the same
        # dialog; selecting the project again, or a changed count, may.
        self._divergence_dismissed: tuple[str, int, int] | None = None
        # The same for a project and server with no shared history: the project
        # and the two newest versions the question was asked about.
        self._unrelated_dismissed: tuple[str, str, str] | None = None

        self.setWindowTitle(APP_TITLE)
        self.resize(1360, 860)

        self._build_ui()
        self._build_menu()
        self._wire()

        self._restore_geometry()
        self._sidebar.refresh()
        # Establish the diff panel's target list before anything is selected, so
        # the first file shown is compared against the last commit rather than
        # against whatever happened to be first in the dropdown.
        self._on_tab_changed(TAB_CHANGES)
        self._select_initial_repo()

        self._configure_checks()
        self._scheduler.trigger_soon()
        if self._settings.check_online_automatically:
            QTimer.singleShot(SERVER_CHECK_DELAY_MS, self._start_server_scan)
        self._watch_ai_drafts()
        if self._settings.check_updates:
            QTimer.singleShot(UPDATE_CHECK_DELAY_MS, self._maybe_check_updates)

    # --------------------------------------------------------------------- build

    def _build_ui(self) -> None:
        """
        Assembles the panels.

        Returns:
            None
        """

        self._splitter = QSplitter(Qt.Orientation.Horizontal, self)

        self._sidebar = Sidebar(
            self._registry,
            self._settings.sort_mode,
            self._splitter,
            changes_first=self._settings.sort_changes_first,
            attention_only_once=self._settings.attention_only_once,
        )
        self._sidebar.setMinimumWidth(260)
        self._splitter.addWidget(self._sidebar)

        right = QWidget(self._splitter)
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        right_layout.addWidget(self._build_repo_bar(right))

        # Its own strip rather than sharing the repository notice below: news about
        # Branchly itself must not be wiped out by the next repository selection.
        self._update_banner = InlineMessage("", "", "success", right)
        self._update_banner.setVisible(False)
        right_layout.addWidget(self._update_banner)

        self._notice = InlineMessage("", "", "info", right)
        self._notice.setVisible(False)
        right_layout.addWidget(self._notice)
        self._notice.action_clicked.connect(self._on_notice_action)

        content = QSplitter(Qt.Orientation.Horizontal, right)

        self._tabs = QTabWidget(content)
        self._changes = ChangesPanel(self._tabs)
        self._graph = GraphView(self._tabs)
        self._pull_requests = GitHubPanel(self._github, self._settings.show_avatars, self._tabs)
        self._tabs.addTab(self._changes, i18n.t("changes.title"))
        self._tabs.addTab(self._graph, i18n.t("changes.graph"))
        self._tabs.addTab(self._pull_requests, i18n.t("github.title"))
        content.addWidget(self._tabs)

        self._diff = DiffView(
            self._settings.diff_mode,
            self._settings.diff_ignore_whitespace,
            self._settings.diff_word_level,
            self._settings.diff_full_context,
            self._settings.diff_context_lines,
            content,
        )
        content.addWidget(self._diff)
        content.setStretchFactor(0, 4)
        content.setStretchFactor(1, 6)
        self._content = content

        right_layout.addWidget(content, 1)
        self._splitter.addWidget(right)
        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)
        self._splitter.setSizes([300, 1060])

        self.setCentralWidget(self._splitter)
        self.setStatusBar(QStatusBar(self))

        self._scans = ScanCoordinator(self)
        self._scheduler = AutoCheckScheduler(self)
        # Asking the servers takes far longer than reading the folders, so it has
        # batches and a timer of its own and never delays a look at the disk.
        self._server_scans = ScanCoordinator(self)
        self._server_scheduler = AutoCheckScheduler(self)
        self._auto_pulls = PullCoordinator(self, work=puller.pull_one)

        # Slow actions run here, off the window's thread, with an hourglass that
        # shows them without getting in the way of anything else.
        self._tasks = BackgroundTasks(self)
        self._tasks.changed.connect(self._update_busy_ui)
        self._hourglass_frame = 0
        self._hourglass_timer = QTimer(self)
        self._hourglass_timer.setInterval(HOURGLASS_INTERVAL_MS)
        self._hourglass_timer.timeout.connect(self._turn_hourglass)
        self._busy_label = QLabel("", self)
        self._busy_label.setContentsMargins(0, 0, 8, 0)
        self._busy_label.setVisible(False)
        self.statusBar().addPermanentWidget(self._busy_label)

        self._switch_scan_timer = QTimer(self)
        self._switch_scan_timer.setSingleShot(True)
        self._switch_scan_timer.setInterval(SWITCH_SCAN_DEBOUNCE_MS)
        self._switch_scan_timer.timeout.connect(self._scan_current)

    def _build_repo_bar(self, parent: QWidget) -> QWidget:
        """
        Builds the bar above the tabs holding the sync buttons.

        Args:
            parent: Parent widget.

        Returns:
            QWidget: The bar.
        """

        holder = QWidget(parent)
        holder.setObjectName("PanelHeader")
        row = QHBoxLayout(holder)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(8)

        self._repo_label = QLabel("", holder)
        self._repo_label.setToolTip(i18n.t("tip.current_repo"))
        self._repo_label.setObjectName("Heading")
        row.addWidget(self._repo_label)

        self._branch_label = QLabel("", holder)
        self._branch_label.setToolTip(i18n.t("tip.branch_current"))
        self._branch_label.setObjectName("Muted")
        row.addWidget(self._branch_label)
        row.addStretch(1)

        # Five buttons in a plain row set a floor under the window's width that
        # no amount of dragging could get past, and a window that cannot be
        # resized loses its maximise button. They wrap onto a second line
        # instead.
        actions = QWidget(holder)
        buttons = FlowLayout(actions, spacing=8)
        buttons.setContentsMargins(0, 0, 0, 0)
        row.addWidget(actions)

        # Only uploading stays in the bar, and for every project at once: the
        # current one alone is the "Upload" step under the commit box and an
        # entry in the Branch menu. Fetching, pulling and the branch actions live
        # in that menu too, which is where somebody looks for them anyway.
        self._push_button = QPushButton(i18n.t("push_all.button"), actions)
        self._push_button.setToolTip(i18n.t("tip.push_all_button"))
        self._push_button.setObjectName("Primary")
        self._push_button.clicked.connect(self._push_all)
        buttons.addWidget(self._push_button)
        return holder

    def _build_menu(self) -> None:
        """
        Builds the menu bar.

        Returns:
            None
        """

        bar = self.menuBar()

        file_menu = bar.addMenu(i18n.t("menu.file"))
        settings_action = QAction(i18n.t("menu.settings"), self)
        settings_action.setShortcut(QKeySequence.StandardKey.Preferences)
        settings_action.triggered.connect(self._open_settings)
        file_menu.addAction(settings_action)
        file_menu.addSeparator()
        quit_action = QAction(i18n.t("menu.quit"), self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        view_menu = bar.addMenu(i18n.t("menu.view"))
        # Qt hides action tooltips in a menu unless asked, and the entry itself
        # is drawn from the submenu's own action rather than from the submenu.
        view_menu.setToolTipsVisible(True)
        appearance = view_menu.addMenu(i18n.t("menu.appearance"))
        appearance.setToolTipsVisible(True)
        appearance.menuAction().setToolTip(i18n.t("tip.menu_appearance"))
        # Checkable and grouped, so the menu says which one is on rather than
        # only offering the switch.
        self._theme_group = QActionGroup(self)
        self._theme_group.setExclusive(True)
        self._theme_actions: dict[str, QAction] = {}
        for name in available_themes():
            action = QAction(i18n.t(THEME_LABEL_KEYS.get(name, name)), self)
            action.setCheckable(True)
            action.setChecked(name == self._settings.theme)
            action.setToolTip(i18n.t(THEME_TIP_KEYS.get(name, "tip.menu_appearance")))
            action.triggered.connect(lambda _checked=False, theme=name: self._choose_theme(theme))
            self._theme_group.addAction(action)
            appearance.addAction(action)
            self._theme_actions[name] = action

        repo_menu = bar.addMenu(i18n.t("menu.repository"))
        repo_menu.addAction(i18n.t("sidebar.add_repo"), self._prompt_add_repo)
        repo_menu.addAction(i18n.t("sidebar.clone_repo"), lambda: self._open_clone_dialog())
        repo_menu.addAction(i18n.t("github.repo_new"), self._create_github_repository)
        repo_menu.addAction(i18n.t("discover.menu"), self._discover_repositories)
        github_discover = repo_menu.addAction(i18n.t("github_discover.menu"), self._discover_github)
        github_discover.setToolTip(i18n.t("tip.github_discover_menu"))
        repo_menu.addSeparator()
        refresh_action = QAction(i18n.t("action.refresh"), self)
        refresh_action.setShortcut(QKeySequence.StandardKey.Refresh)
        refresh_action.triggered.connect(self._reload_current)
        repo_menu.addAction(refresh_action)
        # Checking and updating every project are the two buttons at the bottom
        # of the project list, where they are always on screen. A second copy in
        # a menu is a second place to keep correct for no gain.
        repo_menu.addSeparator()
        repo_menu.addAction(i18n.t("repo.open_folder"), self._open_current_folder)
        repo_menu.addAction(i18n.t("repo.open_remote"), self._open_current_remote)
        repo_menu.setToolTipsVisible(True)
        self._gitignore_action = QAction(i18n.t("gitignore.menu"), self)
        self._gitignore_action.setToolTip(i18n.t("tip.gitignore_menu"))
        self._gitignore_action.triggered.connect(self._edit_gitignore)
        repo_menu.addAction(self._gitignore_action)
        repo_menu.aboutToShow.connect(self._refresh_project_menu)
        self._refresh_project_menu()

        branch_menu = bar.addMenu(i18n.t("menu.branch"))
        branch_menu.setToolTipsVisible(True)
        # These four used to sit as buttons across the top of every project as
        # well. The menu is now the only place they live, so the explanations
        # that hung on the buttons move here.
        new_branch = branch_menu.addAction(i18n.t("branch.new"), self._prompt_new_branch)
        new_branch.setToolTip(i18n.t("tip.branch_new"))
        switch_branch = branch_menu.addAction(
            i18n.t("branch.switch"), self._prompt_switch_branch
        )
        switch_branch.setToolTip(i18n.t("tip.branch_switch"))
        branch_menu.addAction(i18n.t("branch.rename"), self._prompt_rename_branch)
        self._delete_branch_action = QAction(i18n.t("branch.delete"), self)
        self._delete_branch_action.setToolTip(i18n.t("tip.branch_delete"))
        self._delete_branch_action.triggered.connect(self._prompt_delete_branch)
        branch_menu.addAction(self._delete_branch_action)
        branch_menu.addSeparator()

        self._stash_action = QAction(i18n.t("stash.push"), self)
        self._stash_action.setToolTip(i18n.t("tip.stash_push"))
        self._stash_action.triggered.connect(self._stash_changes)
        branch_menu.addAction(self._stash_action)
        self._stash_pop_action = QAction(i18n.t("stash.pop"), self)
        self._stash_pop_action.setToolTip(i18n.t("tip.stash_pop"))
        self._stash_pop_action.triggered.connect(self._stash_restore)
        branch_menu.addAction(self._stash_pop_action)
        branch_menu.addAction(i18n.t("tag.menu"), self._open_tags)
        branch_menu.addSeparator()

        self._fetch_action = branch_menu.addAction(i18n.t("sync.fetch"), self._do_fetch)
        self._fetch_action.setToolTip(i18n.t("tip.fetch"))
        self._pull_action = branch_menu.addAction(
            i18n.t("sync.pull_generic"), self._do_pull
        )
        self._pull_action.setToolTip(i18n.t("tip.pull"))
        push_one = branch_menu.addAction(i18n.t("sync.push_generic"), self._do_push)
        push_one.setToolTip(i18n.t("tip.push"))
        # Sending every project sits right under sending this one, where
        # somebody looking for "send" finds both.
        push_all = branch_menu.addAction(i18n.t("push_all.menu"), self._push_all)
        push_all.setToolTip(i18n.t("tip.push_all_menu"))
        force_action = QAction(i18n.t("sync.force_push"), self)
        force_action.setToolTip(i18n.t("tip.force_push"))
        force_action.triggered.connect(self._do_force_push)
        branch_menu.addAction(force_action)
        branch_menu.addAction(i18n.t("repo.connection"), self._edit_current_connection)
        self._unrelated_action = QAction(i18n.t("unrelated.menu"), self)
        self._unrelated_action.setToolTip(i18n.t("tip.unrelated_menu"))
        self._unrelated_action.triggered.connect(lambda: self._offer_unrelated_fix(force=True))
        branch_menu.addAction(self._unrelated_action)
        self._adopt_action = QAction(i18n.t("adopt.menu"), self)
        self._adopt_action.setToolTip(i18n.t("tip.adopt_menu"))
        self._adopt_action.triggered.connect(lambda: self._offer_adopt_fix(force=True))
        branch_menu.addAction(self._adopt_action)
        branch_menu.addSeparator()

        self._abort_action = QAction(i18n.t("merge.abort"), self)
        self._abort_action.setToolTip(i18n.t("tip.merge_abort"))
        self._abort_action.triggered.connect(self._abort_operation)
        branch_menu.addAction(self._abort_action)
        branch_menu.aboutToShow.connect(self._refresh_branch_menu)

        account_menu = bar.addMenu(i18n.t("menu.account"))
        account_menu.setToolTipsVisible(True)
        self._signin_action = QAction(i18n.t("signin.menu"), self)
        self._signin_action.setToolTip(i18n.t("tip.signin"))
        self._signin_action.triggered.connect(self._open_signin)
        account_menu.addAction(self._signin_action)
        self._signout_action = QAction(i18n.t("signin.menu_out"), self)
        self._signout_action.setToolTip(i18n.t("tip.signout"))
        self._signout_action.triggered.connect(self._sign_out)
        account_menu.addAction(self._signout_action)
        account_menu.addSeparator()
        # Not an action, a line of text: who is signed in is the first thing
        # anybody opens this menu to find out.
        self._account_label = QAction("", self)
        self._account_label.setEnabled(False)
        account_menu.addAction(self._account_label)
        self._refresh_account_menu()

        help_menu = bar.addMenu(i18n.t("menu.help"))
        help_menu.addAction(i18n.t("menu.manual"), self._open_manual)
        help_menu.addSeparator()
        help_menu.addAction(i18n.t("menu.check_updates"), self._open_update_dialog)
        help_menu.addSeparator()
        help_menu.addAction(i18n.t("menu.about"), self._show_about)

    def _wire(self) -> None:
        """
        Connects every panel signal to its handler.

        Returns:
            None
        """

        self._sidebar.repo_selected.connect(self._on_repo_selected)
        self._sidebar.check_requested.connect(self._start_scan)
        self._sidebar.pull_all_requested.connect(self._pull_all)
        self._sidebar.update_requested.connect(self._update_one)
        self._sidebar.gitignore_requested.connect(self._edit_gitignore_of)
        self._sidebar.add_requested.connect(self._prompt_add_repo)
        self._sidebar.clone_requested.connect(self._open_clone_dialog)
        self._sidebar.registry_changed.connect(self._save_registry)
        self._sidebar.open_folder_requested.connect(self._open_folder_of)
        self._sidebar.open_remote_requested.connect(self._open_remote_of)
        self._sidebar.connection_requested.connect(self._edit_connection)
        self._sidebar.revert_all_requested.connect(self._revert_all)
        self._sidebar.rename_requested.connect(self._prompt_rename_repo)
        self._sidebar.remove_requested.connect(self._prompt_remove_repo)

        self._changes.file_selected.connect(self._show_file_diff)
        self._changes.commit_requested.connect(self._do_commit)
        self._changes.commit_and_push_requested.connect(self._do_commit_and_push)
        self._changes.push_requested.connect(self._do_push)
        self._changes.discard_requested.connect(self._confirm_discard)
        self._changes.open_file_requested.connect(self._open_repo_file)
        self._changes.reveal_file_requested.connect(self._reveal_repo_file)
        self._changes.resolve_requested.connect(self._open_conflict_assistant)
        self._changes.ignore_requested.connect(self._add_to_gitignore)
        self._changes.project_action_requested.connect(self._on_project_action)
        self._changes.selection_changed.connect(self._remember_selection)

        self._diff.options_changed.connect(self._persist_diff_options)
        self._diff.reload_requested.connect(self._reload_diff)
        self._diff.target_changed.connect(lambda _target: self._reload_diff())
        self._diff.open_file_requested.connect(self._open_repo_file)
        self._diff.reveal_file_requested.connect(self._reveal_repo_file)
        self._diff.hunk_toggled.connect(self._on_hunk_toggled)
        self._changes.partial_cleared.connect(self._on_partial_cleared)

        self._graph.commit_selected.connect(self._show_commit_diff)
        self._graph.checkout_requested.connect(self._confirm_checkout_commit)
        self._graph.branch_from_requested.connect(self._prompt_branch_from)
        self._graph.merge_requested.connect(self._do_merge)
        self._graph.cherry_pick_requested.connect(self._do_cherry_pick)
        self._graph.revert_requested.connect(self._confirm_revert)
        self._graph.reset_requested.connect(self._confirm_reset)
        self._graph.tag_requested.connect(self._prompt_tag)
        self._graph.compare_requested.connect(self._show_range_diff)
        self._graph.files_requested.connect(self._show_commit_files)
        self._graph.reload_requested.connect(self._reload_graph)

        self._pull_requests.open_url_requested.connect(self._open_url)
        self._pull_requests.checkout_branch_requested.connect(self._checkout_branch)
        self._pull_requests.refresh_requested.connect(self._reload_github)
        self._pull_requests.repository_removed.connect(self._on_remote_repo_deleted)
        self._pull_requests.signin_requested.connect(self._open_signin)

        self._tabs.currentChanged.connect(self._on_tab_changed)

        self._scans.result_ready.connect(self._on_scan_result)
        self._scans.progress.connect(self._sidebar.set_scan_progress)
        self._scans.batch_finished.connect(self._on_scan_batch_finished)
        self._scheduler.due.connect(lambda: self._start_scan("", online=False))
        self._server_scans.result_ready.connect(self._on_scan_result)
        self._server_scans.batch_finished.connect(self._on_server_batch_finished)
        self._server_scheduler.due.connect(self._start_server_scan)
        self._auto_pulls.result_ready.connect(self._on_auto_pull_result)
        self._auto_pulls.batch_finished.connect(self._on_auto_pulls_finished)
        self._changes.ai_discard_requested.connect(self._discard_ai_draft)

        self._update_banner.action_clicked.connect(self._on_update_banner_action)

    # ----------------------------------------------------------------- selection

    def _select_initial_repo(self) -> None:
        """
        Selects whatever was open when the window last closed.

        Returns:
            None
        """

        target = self._settings.last_repo
        if target:
            entry = self._registry.find(target)
            if entry is not None:
                # The list opens at its top, where everything new stands.
                self._sidebar.select_key(entry.key, reveal=False)
                self._activate(entry)
                return
        entries = self._registry.entries
        if entries:
            self._sidebar.select_key(entries[0].key)
            self._activate(entries[0])
        else:
            self._show_empty_state()

    def select_startup_repo(self, path: str) -> None:
        """
        Selects a repository given on the command line, adding it if needed.

        Args:
            path: Directory inside a repository.

        Returns:
            None
        """

        entry = self._registry.find(path)
        if entry is None:
            outcome, entry = self._registry.add(path)
            if outcome not in {ADD_OK, ADD_DUPLICATE} or entry is None:
                return
            self._save_registry()
            self._sidebar.refresh()
        self._sidebar.select_key(entry.key)
        self._activate(entry)

    def _on_repo_selected(self, key: str) -> None:
        """
        Handles a project being picked in the sidebar.

        Args:
            key: Registry key.

        Returns:
            None
        """

        for entry in self._registry.entries:
            if entry.key == key:
                self._activate(entry)
                return

    def _activate(self, entry: RepoEntry) -> None:
        """
        Makes a repository the current one and loads its state.

        Args:
            entry: Repository to open.

        Returns:
            None
        """

        previous = self._entry
        switching = previous is None or previous.key != entry.key
        if switching:
            if previous is not None:
                self._stash_draft(previous.key)
            self._changes.set_draft(self._drafts.get(entry.key, CommitDraft(summary="")))
            # Selecting the project again is allowed to re-offer a dismissed fix.
            if (
                self._divergence_dismissed is not None
                and self._divergence_dismissed[0] == entry.key
            ):
                self._divergence_dismissed = None
            if (
                self._unrelated_dismissed is not None
                and self._unrelated_dismissed[0] == entry.key
            ):
                self._unrelated_dismissed = None
        self._entry = entry
        # Before the panels are read, so that they show whether this project has
        # an action under way and not whatever the previous one had.
        self._paint_busy()
        self._registry.touch(entry)
        self._settings.last_repo = str(entry.path)
        self._graph.clear_comparison_mark()

        if not entry.exists:
            self._show_notice("repo.missing", "repo.missing_hint", "danger", path=str(entry.path))
            self._changes.set_state(None)
            self._diff.clear()
            self._graph.set_history(read_history(entry.path))
            return

        self._reload_current(restore_selection=True)
        self._reload_github()
        # The panels above read the working tree; this brings the badges and the
        # server's answer up to date as well.
        self._schedule_current_scan()
        # A project with no history in common with its server cannot be fixed by
        # the divergence dialog, so that question is asked first.
        if not self._offer_unrelated_fix():
            self._offer_divergence_fix()

    def _stash_draft(self, key: str) -> None:
        """
        Keeps what the commit box holds for a project being left.

        Args:
            key: Registry key of the project.

        Returns:
            None
        """

        draft = self._changes.commit_draft()
        if draft.summary or draft.description or draft.amend:
            self._drafts[key] = draft
        else:
            self._drafts.pop(key, None)

    def _show_empty_state(self) -> None:
        """
        Puts the window into its "no projects yet" state.

        Returns:
            None
        """

        if self._entry is not None:
            self._stash_draft(self._entry.key)
        self._changes.clear_draft()
        self._entry = None
        self._state = None
        self._repo_label.setText(i18n.t("sidebar.empty_title"))
        self._branch_label.setText("")
        self._show_notice("sidebar.empty_title", "sidebar.empty_hint", "info")
        self._changes.set_state(None)
        self._diff.clear()
        self._set_sync_enabled(False)

    # ------------------------------------------------------------------ reloading

    def _reload_current(self, restore_selection: bool = False) -> None:
        """
        Reads the current repository's state and refreshes the panels.

        Args:
            restore_selection: Whether to apply the deselection stored for this
                repository. True when switching to it, False for a plain
                refresh, where whatever is ticked right now must stay ticked.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        state = read_state(entry.path)
        self._state = state

        self._repo_label.setText(entry.name)
        self._offer_ai_draft()
        if not state.ok:
            self._branch_label.setText("")
            self._show_notice("error.title", state.error_key, "danger")
            self._changes.set_state(None)
            self._set_sync_enabled(False)
            return

        self._branch_label.setText(state.display_branch)
        self._changes.set_state(
            state,
            state.display_branch,
            deselected=set(entry.deselected_paths) if restore_selection else None,
            root=Path(entry.path),
        )
        self._update_notice(state)
        self._update_sync_buttons(state)
        self._reload_graph()

        if state.has_conflicts:
            self._tabs.setCurrentIndex(TAB_CHANGES)

        if not self._changes.current_path():
            self._diff.clear()

    def _update_notice(self, state: RepositoryState) -> None:
        """
        Shows or hides the strip above the tabs.

        Args:
            state: Current repository state.

        Returns:
            None
        """

        if state.has_conflicts:
            self._hide_notice()
            return
        if state.detached:
            self._show_notice("status.detached", "status.detached_hint", "warning")
            return
        entry = self._entry
        if entry is not None and not entry.remote_url and not remote_mod.has_remote(entry.path):
            self._show_notice("sync.no_remote", "sync.no_remote_hint", "info")
            return
        if entry is not None and unrelated_mod.detect(entry.path, state) is not None:
            # Stays on screen after the dialog was cancelled: this is the reason
            # an upload is refused, and it should not have to be remembered.
            self._show_notice("unrelated.notice", "unrelated.notice_hint", "warning")
            return
        self._hide_notice()

    def _hide_notice(self) -> None:
        """
        Clears buttons and hides the strip above the tabs.

        Returns:
            None
        """

        self._notice.clear_actions()
        self._notice.setVisible(False)

    def _show_notice(
        self, title_key: str, detail_key: str = "", token: str = "info", **params: object
    ) -> None:
        """
        Shows the message strip above the tabs.

        Args:
            title_key: Translation key for the headline.
            detail_key: Translation key for the explanation.
            token: Theme token naming the accent colour.
            **params: Placeholder values.

        Returns:
            None
        """

        self._notice.clear_actions()
        self._notice.set_message(
            i18n.t(title_key, **params),
            i18n.t(detail_key, **params) if detail_key else "",
            token,
        )
        self._notice.setVisible(True)

    def _show_push_rejected_notice(self) -> None:
        """
        Explains a refused upload and offers the fix on the same strip.

        Returns:
            None
        """

        self._show_notice("sync.push_rejected", "sync.push_rejected_hint", "warning")
        self._notice.add_action(
            i18n.t("sync.push_rejected_action"),
            ACTION_PUSH_REJECTED_FIX,
            primary=True,
            tip=i18n.t("tip.push_rejected_action"),
        )

    def _on_notice_action(self, action_id: str) -> None:
        """
        Carries out a button on the repository notice strip.

        Args:
            action_id: Which button.

        Returns:
            None
        """

        if action_id == ACTION_PUSH_REJECTED_FIX:
            self._fix_push_rejected()

    def _fix_push_rejected(self) -> None:
        """
        Brings in the server's commits and sends ours afterwards.

        When both sides moved, that is the divergence dialog. When only the
        server is ahead, a normal fetch-and-integrate is enough, then upload.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        credentials = self._credentials(entry)

        def upload_if_ahead() -> None:
            state = self._state
            if self._is_current(entry) and state is not None and state.ahead > 0 and not state.has_conflicts:
                self._do_push()

        def fetched(_result: GitResult) -> None:
            self._after_task(entry, scan=False)
            if not self._is_current(entry):
                return
            if divergence_mod.should_offer(self._state):
                self._offer_divergence_fix(force=True)
                return
            self._pull(upload_if_ahead)

        self._start_task(
            entry,
            "tasks.fetching",
            lambda: remote_mod.fetch(entry.path, credentials=credentials),
            fetched,
        )

    def _set_sync_enabled(self, enabled: bool) -> None:
        """
        Enables or disables the branch and sync buttons together.

        The upload button works on every project, so one project that cannot be
        read does not switch it off; only an empty project list does.

        Args:
            enabled: Whether they are usable.

        Returns:
            None
        """

        del enabled
        self._update_push_all_button()

    def _update_sync_buttons(self, state: RepositoryState) -> None:
        """
        Relabels the sync buttons with the counts they would move.

        Args:
            state: Current repository state.

        Returns:
            None
        """

        entry = self._entry
        has_remote = bool(entry and remote_mod.has_remote(entry.path))
        self._changes.set_remote(has_remote)
        if entry is not None:
            # The bar counts every project, so this one's count goes in first.
            entry.status.ahead = state.ahead
        self._update_push_all_button()

    def _update_push_all_button(self) -> None:
        """
        Labels the upload button with the commits waiting across every project.

        The counts come from the last check of each project, so a project not
        checked yet counts as nothing waiting. The button stays usable either
        way: the run itself finds out what is really there.

        Returns:
            None
        """

        waiting = sum(max(0, entry.status.ahead) for entry in self._registry.entries)
        self._push_button.setEnabled(bool(self._registry.entries))
        self._push_button.setText(
            i18n.t("push_all.button_count", count=waiting) if waiting else i18n.t("push_all.button")
        )

    def _reload_graph(self) -> None:
        """
        Reads the history again and hands it to the graph.

        Returns:
            None
        """

        entry = self._entry
        if entry is None or not entry.exists:
            return
        history = read_history(entry.path)
        branch = self._state.display_branch if self._state else ""
        self._graph.set_history(history, branch)

    def _on_tab_changed(self, index: int) -> None:
        """
        Adjusts the diff panel to the newly visible tab.

        Args:
            index: Index of the new tab.

        Returns:
            None
        """

        if index == TAB_CHANGES:
            self._diff.set_target_choices(
                [
                    diff_mod.TARGET_WORKTREE_HEAD,
                    diff_mod.TARGET_WORKTREE_INDEX,
                    diff_mod.TARGET_INDEX_HEAD,
                ]
            )
            path = self._changes.current_path()
            if path:
                self._show_file_diff(path, False)
            else:
                self._diff.clear()
            return
        if index == TAB_GRAPH:
            self._diff.set_target_choices([diff_mod.TARGET_COMMITS])
            oid = self._graph.selected_oid()
            if oid:
                self._show_commit_diff(oid)
            return
        if index == TAB_GITHUB:
            self._reload_github()

    # ---------------------------------------------------------------------- diff

    def _show_file_diff(self, path: str, untracked: bool) -> None:
        """
        Shows the diff of one working-tree file.

        Args:
            path: Repository-relative path.
            untracked: Whether git does not track the file yet.

        Returns:
            None
        """

        entry = self._entry
        if entry is None or not path:
            self._diff.clear()
            return

        if untracked:
            parsed = diff_mod.untracked_file_diff(entry.path, path, self._diff.word_level)
            if parsed.binary:
                self._show_binary_comparison(entry, path, untracked=True)
                return
            self._diff.show_diff(parsed)
            return

        parsed = diff_mod.file_diff(
            entry.path,
            path,
            self._diff.target,
            self._diff.ignore_whitespace,
            self._diff.word_level,
            context_lines=self._diff.context_lines,
        )
        if parsed.binary:
            # Every file git calls binary gets the two versions compared, not
            # only the ones that happen to be pictures: a new version of a PDF
            # is a change, and saying "not a text file" says nothing about it.
            self._show_binary_comparison(entry, path, untracked=False)
            return
        self._apply_hunk_selection(parsed)
        self._diff.show_diff(parsed)

    def _apply_hunk_selection(self, parsed: object) -> None:
        """
        Marks which blocks of a file go into the next commit.

        Only a comparison against the last saved version can be turned into a
        commit, so only that one gets the ticks. Looking at two commits or at
        what is already staged is reading, not deciding.

        Args:
            parsed: The file's parsed diff, marked in place.

        Returns:
            None
        """

        parsed.selectable = self._diff.target == diff_mod.TARGET_WORKTREE_HEAD
        if not parsed.selectable:
            return
        deselected = self._hunk_selection.get(parsed.path or self._changes.current_path(), set())
        for hunk in parsed.hunks:
            hunk.selected = hunk.key not in deselected

    def _on_hunk_toggled(self, key: str) -> None:
        """
        Takes one block out of the next commit, or puts it back.

        Args:
            key: Identifier of the block, from ``DiffHunk.key``.

        Returns:
            None
        """

        path = self._changes.current_path()
        if not path:
            return
        chosen = self._hunk_selection.setdefault(path, set())
        if key in chosen:
            chosen.discard(key)
        else:
            chosen.add(key)
        if not chosen:
            self._hunk_selection.pop(path, None)

        # A file with nothing left in it is not part of the commit, and the tick
        # in the list has to say so rather than claiming the whole file.
        self._changes.set_partial(self._partial_paths())
        self._reload_diff()

    def _partial_paths(self) -> dict[str, bool]:
        """
        Reports which files are only partly in the next commit.

        Returns:
            dict[str, bool]: Path mapped to whether anything of it is left in.
        """

        entry = self._entry
        if entry is None:
            return {}
        found: dict[str, bool] = {}
        for path, deselected in self._hunk_selection.items():
            if not deselected:
                continue
            parsed = diff_mod.file_diff(entry.path, path, diff_mod.TARGET_WORKTREE_HEAD)
            keys = {hunk.key for hunk in parsed.hunks}
            live = keys & deselected
            if not live:
                continue
            found[path] = bool(keys - live)
        return found

    def _on_partial_cleared(self, path: str) -> None:
        """
        Drops a file's block selection because its tick box was clicked.

        Args:
            path: The file whose box was clicked.

        Returns:
            None
        """

        if self._hunk_selection.pop(path, None) is None:
            return
        if path == self._changes.current_path():
            self._reload_diff()

    def _forget_hunk_selection(self, paths: list[str]) -> None:
        """
        Drops the block selection of files that are settled.

        Args:
            paths: Paths whose selection no longer means anything.

        Returns:
            None
        """

        for path in paths:
            self._hunk_selection.pop(path, None)

    def _show_binary_comparison(self, entry: RepoEntry, path: str, untracked: bool) -> None:
        """
        Puts both versions of a non-text file side by side.

        Args:
            entry: Repository the file belongs to.
            path: Repository-relative path.
            untracked: Whether git does not track the file yet, in which case
                there is no older version to look for.

        Returns:
            None
        """

        # The single-file view only ever compares against the working tree, the
        # index or HEAD; two selected commits go through the multi-file path.
        self._diff.show_comparison(
            blobs.compare(entry.path, path, target=self._diff.target, untracked=untracked)
        )

    def _reload_diff(self) -> None:
        """
        Produces the current diff again with the current options.

        Returns:
            None
        """

        if self._tabs.currentIndex() == TAB_GRAPH:
            oid = self._graph.selected_oid()
            if oid:
                self._show_commit_diff(oid)
            return
        path = self._changes.current_path()
        if path:
            untracked = any(
                item.path == path and item.untracked for item in (self._state.files if self._state else [])
            )
            self._show_file_diff(path, untracked)

    def _show_commit_diff(self, oid: str) -> None:
        """
        Shows everything one commit changed.

        Args:
            oid: Object id.

        Returns:
            None
        """

        entry = self._entry
        if entry is None or not oid:
            return
        # Filling the graph selects its first row, which fires this. While the
        # changes tab is in front, that must not replace the file diff the user
        # is looking at.
        if self._tabs.currentIndex() != TAB_GRAPH:
            return
        diffs = diff_mod.commit_diff(
            entry.path,
            oid,
            self._diff.ignore_whitespace,
            self._diff.word_level,
            context_lines=self._diff.context_lines,
        )
        self._diff.show_many(diffs, oid[:7])

    def _show_commit_files(self, oid: str) -> None:
        """
        Opens the list of files of one commit, to save or restore old versions.

        Args:
            oid: Object id.

        Returns:
            None
        """

        entry = self._entry
        commit = self._graph.commit_of(oid)
        if entry is None or not entry.exists or commit is None:
            return
        options = ViewOptions(
            mode=self._diff.mode,
            ignore_whitespace=self._diff.ignore_whitespace,
            word_level=self._diff.word_level,
            full_context=self._diff.full_context,
            context_lines=self._diff.context_lines,
        )
        dialog = CommitFilesDialog(
            Path(entry.path), commit, entry.name, options, self._settings.download_folder, self
        )
        dialog.exec()

        if dialog.download_folder and dialog.download_folder != self._settings.download_folder:
            self._settings.download_folder = dialog.download_folder
            save_settings(self._settings)

        restored = dialog.restored
        if not restored:
            return
        # The restored files are new changes, so an old deselection or block
        # selection about them no longer means anything.
        self._changes.forget_selection(restored)
        entry.forget_selection(restored)
        self._forget_hunk_selection(restored)
        self._save_registry()
        self._tabs.setCurrentIndex(TAB_CHANGES)
        self._reload_current()
        self._start_scan(entry.key)
        self.statusBar().showMessage(
            i18n.plural(
                len(restored), "snapshot.restored_one", "snapshot.restored_many", short=commit.short
            ),
            8000,
        )

    def _show_range_diff(self, older: str, newer: str) -> None:
        """
        Shows everything that changed between two commits.

        Args:
            older: Older revision.
            newer: Newer revision.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        diffs = diff_mod.range_diff(
            entry.path,
            older,
            newer,
            self._diff.ignore_whitespace,
            self._diff.word_level,
            context_lines=self._diff.context_lines,
        )
        self._diff.set_target_choices([diff_mod.TARGET_COMMITS])
        self._diff.show_many(diffs, f"{older[:7]} → {newer[:7]}")

    def _persist_diff_options(self) -> None:
        """
        Copies the diff panel's options into the settings.

        Returns:
            None
        """

        self._settings.diff_mode = self._diff.mode
        self._settings.diff_ignore_whitespace = self._diff.ignore_whitespace
        self._settings.diff_word_level = self._diff.word_level
        self._settings.diff_full_context = self._diff.full_context
        self._settings.diff_context_lines = self._diff.context_lines

    # -------------------------------------------------------------------- commit

    # ------------------------------------------------------------- slow actions

    def _start_task(self, entry: RepoEntry, label_key: str, work, done) -> bool:  # noqa: ANN001
        """
        Runs a slow action for a project off the window's thread.

        Args:
            entry: The project.
            label_key: Translation key for what is being done, shown next to the
                hourglass.
            work: The git work. It runs on a thread and must not touch the
                interface.
            done: Called with the work's result, on the window's thread.

        Returns:
            bool: True when it started. False when the project already has an
                action under way, which is then said in the status bar.
        """

        if entry.key in self._auto_pull_keys:
            self.statusBar().showMessage(
                i18n.t("tasks.busy", name=entry.name, action=i18n.t("tasks.pulling")), 5000
            )
            return False
        started = self._tasks.submit(
            entry.key,
            label_key,
            work,
            done,
            failed=lambda error: self._task_failed(entry, error),
        )
        if not started and not self._closing:
            running = self._tasks.label_for(entry.key)
            self.statusBar().showMessage(
                i18n.t("tasks.busy", name=entry.name, action=i18n.t(running) if running else ""),
                5000,
            )
        return started

    def _task_failed(self, entry: RepoEntry, error: BaseException) -> None:
        """
        Says that an action ended in an exception instead of a result.

        Args:
            entry: The project.
            error: What was raised.

        Returns:
            None
        """

        self._say(entry, "tasks.crashed", "", "danger", error=str(error) or type(error).__name__)
        if self._is_current(entry):
            self._reload_current()

    def _busy_guard(self) -> bool:
        """
        Tells whether the selected project has an action under way, and says so.

        Two git commands writing to one repository at once end in lock errors or a
        half-made result, so a change to a project waits until the slow action it
        is already in has ended. The window itself is not blocked: the person is
        told, and can go on with another project meanwhile.

        Returns:
            bool: True when the project is busy and the caller should stop.
        """

        entry = self._entry
        if entry is None:
            return False
        pulling = entry.key in self._auto_pull_keys
        if not pulling and not self._tasks.is_busy(entry.key):
            return False
        label = "tasks.pulling" if pulling else self._tasks.label_for(entry.key)
        self.statusBar().showMessage(i18n.t("tasks.busy", name=entry.name, action=i18n.t(label)), 5000)
        return True

    def _is_current(self, entry: RepoEntry) -> bool:
        """
        Reports whether a project is the one on screen.

        An action ends some seconds after it started, and in between the user may
        have gone to another project. What it has to say is then not for the panels
        in front of them.

        Args:
            entry: The project.

        Returns:
            bool: True when it is the selected one.
        """

        return self._entry is not None and self._entry.key == entry.key

    def _say(
        self, entry: RepoEntry, title_key: str, detail_key: str = "", token: str = "warning", **params: object
    ) -> None:
        """
        Says something about a project, where it will be seen.

        On the strip above the tabs when the project is the one on screen, in the
        status bar with its name when it is not.

        Args:
            entry: The project.
            title_key: Translation key for the headline.
            detail_key: Translation key for the explanation.
            token: Theme token naming the accent colour.
            **params: Placeholder values.

        Returns:
            None
        """

        if self._is_current(entry):
            self._show_notice(title_key, detail_key, token, **params)
            return
        self.statusBar().showMessage(f"{entry.name}: {i18n.t(title_key, **params)}", 10000)

    def _report_for(self, entry: RepoEntry, result: GitResult, fallback_title: str = "error.title") -> None:
        """
        Reports a git failure for a project, where it will be seen.

        Args:
            entry: The project.
            result: The failed result.
            fallback_title: Translation key for the title when nothing better fits.

        Returns:
            None
        """

        if self._is_current(entry):
            self._report(result, fallback_title)
            return
        key = result.error_key()
        self.statusBar().showMessage(
            f"{entry.name}: {i18n.t(key) if key else i18n.t(fallback_title)}", 10000
        )

    def _report_sync_for(self, entry: RepoEntry, result: GitResult) -> None:
        """
        Reports a failed server action for a project, where it will be seen.

        Args:
            entry: The project.
            result: The failed result.

        Returns:
            None
        """

        if self._is_current(entry):
            self._report_sync(result, entry)
            return
        self._report_for(entry, result)

    def _after_task(self, entry: RepoEntry, scan: bool = True) -> None:
        """
        Brings the screen up to date after an action, and asks for a fresh check.

        Args:
            entry: The project.
            scan: Whether to check the project again as well.

        Returns:
            None
        """

        if self._is_current(entry):
            self._reload_current()
        if scan:
            self._start_scan(entry.key)

    def _update_busy_ui(self) -> None:
        """
        Shows or hides the hourglass according to what is under way.

        Returns:
            None
        """

        if self._tasks.is_busy():
            if not self._hourglass_timer.isActive():
                self._hourglass_timer.start()
        else:
            self._hourglass_timer.stop()
            self._hourglass_frame = 0
        self._paint_busy()

    def _turn_hourglass(self) -> None:
        """
        Turns the hourglass over, so that it is seen to be doing something.

        Returns:
            None
        """

        self._hourglass_frame = (self._hourglass_frame + 1) % len(HOURGLASS_FRAMES)
        self._paint_busy()

    def _paint_busy(self) -> None:
        """
        Puts the hourglass in the status bar, on the buttons and in the list.

        The status bar names what the project in front of the user is doing, and
        counts the others, so that an upload left running in another project is
        not forgotten. Nothing here blocks anything.

        Returns:
            None
        """

        glyph = HOURGLASS_FRAMES[self._hourglass_frame]
        running = self._tasks.running
        current_key = self._entry.key if self._entry is not None else ""
        own = self._tasks.label_for(current_key) if current_key else ""

        self._changes.set_busy(own, glyph if own else "")
        busy_keys = self._tasks.busy_keys()
        self._sidebar.set_busy(busy_keys, glyph if busy_keys else "")

        if not running:
            self._busy_label.setVisible(False)
            self._busy_label.setText("")
            return
        others = len({task.key for task in running if task.key and task.key != current_key})
        if own:
            text = f"{glyph}  {i18n.t(own)}"
            if others:
                text += "  " + i18n.plural(others, "tasks.others_one", "tasks.others_many")
        else:
            first = running[0]
            entry = self._find(first.key)
            name = entry.name if entry is not None else ""
            text = f"{glyph}  {name}: {i18n.t(first.label_key)}" if name else f"{glyph}  {i18n.t(first.label_key)}"
            if others > 1:
                text += "  " + i18n.plural(others - 1, "tasks.more_one", "tasks.more_many")
        self._busy_label.setText(text)
        self._busy_label.setToolTip(i18n.t("tasks.indicator_tip"))
        self._busy_label.setVisible(True)

    def _do_commit(self, draft: CommitDraft, selected: list[str], upload: bool = False) -> bool:
        """
        Saves the ticked files, and uploads them when asked, without freezing.

        Args:
            draft: Message the user typed.
            selected: Paths to include.
            upload: Whether to send the new version to the server in the same run.

        Returns:
            bool: True when the action started.
        """

        entry = self._entry
        if entry is None or not selected:
            return False
        state = self._state
        # Everything the thread needs is taken here, on the window's thread: it
        # may not look at the interface, and the interface may change while it runs.
        files = list(selected)
        hunks = {path: set(keys) for path, keys in self._hunk_selection.items()}
        detached = bool(state is not None and state.detached)
        send = upload and not detached

        if send:
            # An upstream is recorded on the first upload of a branch, and git then
            # needs the branch by name. With one in place git follows the tracking
            # configuration, which may point at a branch of another name.
            set_upstream = bool(state and not state.upstream)
            branch = state.branch if set_upstream and state is not None else ""
            credentials = self._credentials(entry)
            label = "tasks.saving_uploading"

            def work() -> committer_mod.SaveOutcome:
                return committer_mod.save_and_upload(
                    entry.path, draft, files, hunks, branch, set_upstream, credentials
                )

        else:
            label = "tasks.saving"

            def work() -> committer_mod.SaveOutcome:
                return committer_mod.save(entry.path, draft, files, hunks)

        return self._start_task(
            entry,
            label,
            work,
            lambda outcome: self._commit_done(entry, draft, files, outcome, upload and detached),
        )

    def _commit_done(
        self,
        entry: RepoEntry,
        draft: CommitDraft,
        files: list[str],
        outcome: committer_mod.SaveOutcome,
        upload_skipped: bool,
    ) -> None:
        """
        Takes the end of saving, on the window's thread.

        Args:
            entry: The project.
            draft: The message that was saved.
            files: The files that went in.
            outcome: How it ended.
            upload_skipped: Whether an upload was asked for and not made because
                the project is on no branch.

        Returns:
            None
        """

        if not outcome.saved:
            if outcome.failure is not None:
                self._report_for(entry, outcome.failure)
            return

        # A suggestion that has been used is done with; a newer one stays.
        suggestion = ai_drafts.load(entry.path)
        applied = self._ai_applied.pop(entry.key, None)
        if suggestion is not None and (
            applied == (suggestion.summary, suggestion.description)
            or suggestion.summary == draft.summary.strip()
        ):
            ai_drafts.discard(entry.path)
        if self._is_current(entry):
            self._changes.hide_ai_hint()
            # Only what was saved is cleared: somebody who started the next message
            # while this one was being saved keeps it.
            if self._changes.commit_draft() == draft:
                self._changes.clear_draft()
            self._changes.forget_selection(files)
            # The block keys are counted against the version that just became the
            # last saved one, so none of them means anything any more.
            self._forget_hunk_selection(files)
        elif self._drafts.get(entry.key) == draft:
            self._drafts.pop(entry.key, None)
        # Whatever went in is settled. Keeping it in the deselection would untick
        # a future, unrelated change to the same file.
        entry.forget_selection(files)
        self._save_registry()
        self.statusBar().showMessage(f"{entry.name}: {draft.summary.strip()}", 4000)

        if outcome.push is not None:
            self._push_done(entry, outcome)
            return
        self._after_task(entry)
        if upload_skipped:
            self._say(entry, "sync.detached", "sync.detached_hint", "warning")



    def _do_commit_and_push(self, draft: CommitDraft, selected: list[str]) -> None:
        """
        Saves the ticked files and sends them to the server in one go.

        The upload only starts once the version is made. If it then fails, for
        instance because somebody else sent something first, the version stays:
        the explanation is the same one the upload button gives on its own.

        Args:
            draft: Message the user typed.
            selected: Paths to include.

        Returns:
            None
        """

        self._do_commit(draft, selected, upload=True)

    def _remember_selection(self) -> None:
        """
        Stores which files the user unticked, so a restart brings them back.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        chosen = self._changes.deselected_paths()
        if chosen == entry.deselected_paths:
            return
        entry.deselected_paths = chosen
        self._save_registry()

    def _on_project_action(self, action: str) -> None:
        """
        Carries out a command from the menu on empty space in the changes list.

        Args:
            action: One of the ``ACTION_*`` constants of the changes panel.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        if action == changes_panel_mod.ACTION_EDIT_GITIGNORE:
            self._edit_gitignore()
        elif action == changes_panel_mod.ACTION_OPEN_FOLDER:
            self._open_current_folder()
        elif action == changes_panel_mod.ACTION_REFRESH:
            self._reload_current()
            self._start_scan(entry.key)
        elif action == changes_panel_mod.ACTION_REVERT_ALL:
            self._revert_all(entry.key)

    def _edit_gitignore(self) -> None:
        """
        Opens the current project's .gitignore for editing.

        Returns:
            None
        """

        if self._entry is not None:
            self._edit_gitignore_of(self._entry.key)

    def _edit_gitignore_of(self, key: str) -> None:
        """
        Opens one project's .gitignore for editing, selected or not.

        Args:
            key: Registry key of the project.

        Returns:
            None
        """

        entry = self._find(key)
        if entry is None or not entry.exists:
            return
        dialog = GitignoreDialog(Path(entry.path), self)
        dialog.exec()
        if not dialog.saved:
            return
        self.statusBar().showMessage(i18n.t("gitignore.saved"), 4000)
        # What is ignored changes what the list shows, so it is read again.
        if self._entry is entry:
            self._reload_current()
        self._start_scan(entry.key)

    def _add_to_gitignore(self, pattern: str) -> None:
        """
        Writes one pattern into the repository's ``.gitignore``.

        Args:
            pattern: The line to add, as the context menu built it.

        Returns:
            None
        """

        entry = self._entry
        if entry is None or not pattern:
            return

        outcome = ignore_mod.add_pattern(entry.path, pattern)
        if not outcome.ok:
            box = QMessageBox(self)
            box.setWindowTitle(i18n.t("error.title"))
            box.setText(i18n.t(outcome.error_key or "error.title"))
            box.setIcon(QMessageBox.Icon.Warning)
            box.exec()
            return

        if outcome.already_present:
            self.statusBar().showMessage(
                i18n.t("ignore.already_there", pattern=outcome.pattern), 5000
            )
            return

        key = "ignore.added_new_file" if outcome.created else "ignore.added"
        self.statusBar().showMessage(i18n.t(key, pattern=outcome.pattern), 5000)
        self._reload_current()
        self._start_scan(entry.key)

    def _confirm_discard(self, paths_to_discard: list[str]) -> None:
        """
        Shows what reverting these files would do, then does it.

        Args:
            paths_to_discard: Repository-relative paths.

        Returns:
            None
        """

        entry = self._entry
        if entry is None or not paths_to_discard:
            return
        self._run_revert(entry, paths_to_discard)

    def _revert_all(self, key: str) -> None:
        """
        Throws away every uncommitted change in one project.

        Args:
            key: Registry key of the project.

        Returns:
            None
        """

        entry = self._find(key)
        if entry is None or not entry.exists:
            return
        self._run_revert(entry, None, project=entry.name)

    def _run_revert(
        self, entry: RepoEntry, paths: list[str] | None, project: str = ""
    ) -> None:
        """
        Puts a revert in front of the user and carries it out if they agree.

        The state is read again here rather than taken from what is on screen.
        This is the one operation nothing can undo, so the list the user agrees
        to has to be what git says now, not what it said when the panel was last
        drawn.

        Args:
            entry: The project.
            paths: Files to revert, or None for everything in the project.
            project: Project name, set when the whole project is meant.

        Returns:
            None
        """

        if self._busy_guard():
            return

        state = read_state(entry.path)
        plan = revert_mod.plan(state.files, paths)
        if plan.is_empty:
            self._show_notice("revert.nothing_title", "revert.nothing_hint", "info")
            return

        dialog = RevertDialog(plan, project, self)
        if dialog.exec() != RevertDialog.DialogCode.Accepted:
            return

        outcome = revert_mod.apply(entry.path, plan)
        if not outcome.ok:
            self._show_notice(
                "revert.partial",
                "revert.partial_hint",
                "danger",
                count=len(outcome.failed),
                detail=outcome.error or ", ".join(outcome.failed[:5]),
            )
        else:
            self.statusBar().showMessage(
                i18n.plural(len(plan.items), "revert.done_one", "revert.done_many"), 6000
            )

        # What was reverted is gone, so a deselection about it means nothing any
        # more, and neither does a block selection.
        reverted = [item.path for item in plan.items]
        self._changes.forget_selection(reverted)
        entry.forget_selection(reverted)
        self._forget_hunk_selection(reverted)
        self._save_registry()
        self._reload_current()
        self._start_scan(entry.key)

    # -------------------------------------------------------------------- branch

    def _prompt_new_branch(self) -> None:
        """
        Asks for a name and creates a branch from the current commit.

        Returns:
            None
        """

        self._prompt_branch_from("")

    def _prompt_branch_from(self, start_point: str) -> None:
        """
        Asks for a name and creates a branch.

        Args:
            start_point: Revision to branch from, empty for the current commit.

        Returns:
            None
        """

        if self._busy_guard():
            return

        entry = self._entry
        if entry is None:
            return
        typed, accepted = QInputDialog.getText(
            self, i18n.t("branch.new_title"), i18n.t("branch.new_prompt")
        )
        if not accepted or not typed.strip():
            return
        name = suggest_branch_name(typed) or typed.strip()
        if branch_mod.branch_exists(entry.path, name):
            QMessageBox.information(
                self, i18n.t("branch.new_title"), i18n.t("branch.exists", name=name)
            )
            return
        result = branch_mod.create_branch(entry.path, name, start_point)
        if result.failed:
            self._report(result, fallback_title="branch.invalid_name")
            return
        self._reload_current()

    def _prompt_switch_branch(self) -> None:
        """
        Asks which branch to switch to.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        if self._state is not None and not self._state.is_clean:
            QMessageBox.information(
                self, i18n.t("branch.uncommitted_title"), i18n.t("branch.uncommitted_hint")
            )
            return
        branches = branch_mod.list_branches(entry.path)
        names = [item.name for item in branches]
        if not names:
            return
        current = next((item.name for item in branches if item.is_current), names[0])
        chosen, accepted = QInputDialog.getItem(
            self, i18n.t("branch.switch"), i18n.t("branch.current"), names, names.index(current), False
        )
        if not accepted or not chosen:
            return
        self._checkout_branch(chosen)

    def _refresh_project_menu(self) -> None:
        """
        Matches the project menu to whether a project is selected.

        Asked each time the menu opens, so it cannot fall out of step with the
        selection, whichever way that changed.

        Returns:
            None
        """

        entry = self._entry
        self._gitignore_action.setEnabled(entry is not None and entry.exists)

    def _refresh_branch_menu(self) -> None:
        """
        Matches the branch menu to what the repository currently allows.

        Returns:
            None
        """

        entry = self._entry
        state = self._state
        has_entry = entry is not None and entry.exists
        # Deleting the branch you are standing on is the one branch operation git
        # refuses outright, so the entry is off rather than failing on click.
        self._delete_branch_action.setEnabled(
            has_entry and len(branch_mod.list_branches(entry.path, include_remote=False)) > 1
        )
        # The count used to be on the button. It belongs wherever the action is.
        behind = state.behind if state else 0
        self._pull_action.setText(
            i18n.t("sync.pull", count=behind) if behind else i18n.t("sync.pull_generic")
        )
        has_remote = bool(entry and entry.exists and remote_mod.has_remote(entry.path))
        self._fetch_action.setEnabled(has_remote)
        self._pull_action.setEnabled(has_remote)
        # Only where it applies, so the entry is not an invitation to something
        # that has nothing to do with the project in front of the user.
        self._unrelated_action.setEnabled(
            has_entry and unrelated_mod.detect(entry.path, state) is not None
        )
        self._adopt_action.setEnabled(
            has_entry and adopt_mod.detect(entry.path, state) is not None
        )

        dirty = bool(state and not state.is_clean)
        self._stash_action.setEnabled(has_entry and dirty)
        self._stash_pop_action.setEnabled(
            has_entry and bool(branch_mod.stash_list(entry.path))
        )
        self._abort_action.setEnabled(has_entry and bool(self._unfinished_operation()))

    def _unfinished_operation(self) -> str:
        """
        Names the operation the repository is stuck in the middle of.

        Git leaves a marker file in the git directory while a merge, a cherry-pick
        or a revert is unfinished, and each one needs its own abort command.

        Returns:
            str: ``merge``, ``cherry-pick``, ``revert``, or an empty string.
        """

        entry = self._entry
        if entry is None:
            return ""
        marker_dir = git_dir(entry.path)
        if marker_dir is None:
            return ""
        for marker, name in (
            ("MERGE_HEAD", "merge"),
            ("CHERRY_PICK_HEAD", "cherry-pick"),
            ("REVERT_HEAD", "revert"),
        ):
            if (marker_dir / marker).exists():
                return name
        return ""

    def _prompt_rename_branch(self) -> None:
        """
        Asks for a new name for the current branch.

        Returns:
            None
        """

        if self._busy_guard():
            return

        entry = self._entry
        state = self._state
        if entry is None or state is None or state.detached or not state.branch:
            self._show_notice("sync.detached", "sync.detached_hint", "warning")
            return

        typed, accepted = QInputDialog.getText(
            self,
            i18n.t("branch.rename_title"),
            i18n.t("branch.rename_prompt", name=state.branch),
            text=state.branch,
        )
        if not accepted:
            return
        name = suggest_branch_name(typed) or typed.strip()
        if not name or name == state.branch:
            return
        if branch_mod.branch_exists(entry.path, name):
            self._show_notice("branch.exists", "branch.exists_hint", "warning", name=name)
            return

        result = branch_mod.rename_branch(entry.path, state.branch, name)
        if result.failed:
            self._report(result)
            return
        branch_mod.invalidate_branch_cache(entry.path)
        self.statusBar().showMessage(i18n.t("branch.renamed", name=name), 4000)
        self._reload_current()
        self._start_scan(entry.key)

    def _prompt_delete_branch(self) -> None:
        """
        Asks which branch to delete and deletes it.

        Returns:
            None
        """

        if self._busy_guard():
            return

        entry = self._entry
        if entry is None:
            return
        branches = branch_mod.list_branches(entry.path, include_remote=False)
        names = [item.name for item in branches if not item.is_current]
        if not names:
            self._show_notice("branch.delete_none", "branch.delete_none_hint", "info")
            return

        chosen, accepted = QInputDialog.getItem(
            self, i18n.t("branch.delete_title"), i18n.t("branch.delete_pick"), names, 0, False
        )
        if not accepted or not chosen:
            return
        if self._settings.confirm_destructive:
            answer = QMessageBox.question(
                self,
                i18n.t("branch.delete_title"),
                i18n.t("branch.delete_prompt", name=chosen),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        result = branch_mod.delete_branch(entry.path, chosen)
        if result.failed:
            # Git refuses a branch whose commits are nowhere else. That is the one
            # case worth a second question rather than an error, because the user
            # may well mean it.
            if "not fully merged" not in result.message.lower():
                self._report(result)
                return
            forced = QMessageBox.question(
                self,
                i18n.t("branch.delete_title"),
                i18n.t("branch.delete_unmerged", name=chosen),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if forced != QMessageBox.StandardButton.Yes:
                return
            result = branch_mod.delete_branch(entry.path, chosen, force=True)
            if result.failed:
                self._report(result)
                return

        branch_mod.invalidate_branch_cache(entry.path)
        self.statusBar().showMessage(i18n.t("branch.deleted", name=chosen), 4000)
        self._reload_current()
        self._start_scan(entry.key)

    def _stash_changes(self) -> None:
        """
        Puts the working tree aside so it can be picked up again later.

        Returns:
            None
        """

        if self._busy_guard():
            return

        entry = self._entry
        if entry is None:
            return
        label, accepted = QInputDialog.getText(
            self, i18n.t("stash.push_title"), i18n.t("stash.push_prompt")
        )
        if not accepted:
            return
        result = branch_mod.stash_push(entry.path, label.strip())
        if result.failed:
            self._report(result)
            return
        self.statusBar().showMessage(i18n.t("stash.pushed"), 4000)
        self._reload_current()
        self._start_scan(entry.key)

    def _stash_restore(self) -> None:
        """
        Brings the most recently stashed changes back.

        Returns:
            None
        """

        if self._busy_guard():
            return

        entry = self._entry
        if entry is None:
            return
        entries = branch_mod.stash_list(entry.path)
        if not entries:
            return
        answer = QMessageBox.question(
            self,
            i18n.t("stash.pop_title"),
            i18n.t("stash.pop_prompt", label=entries[0]),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        result = branch_mod.stash_pop(entry.path)
        self._reload_current()
        if result.failed:
            if read_state(entry.path).has_conflicts:
                self._open_conflict_assistant()
                return
            self._report(result)
            return
        self.statusBar().showMessage(i18n.t("stash.popped"), 4000)
        self._start_scan(entry.key)

    def _open_tags(self) -> None:
        """
        Opens the tag list.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        dialog = TagDialog(entry.path, self._state.display_branch if self._state else "", self)
        dialog.exec()
        self._reload_current()

    def _link_remote(self, key: str) -> None:
        """
        Gives a project a server, after saying what that would mean.

        Args:
            key: Registry key of the project.

        Returns:
            None
        """

        entry = self._find(key)
        if entry is None or not entry.exists:
            return

        suggestion = remote_link.suggest_url(
            entry.path.name,
            [other.remote_url for other in self._registry.entries if other.remote_url],
            fallback_owner=self._viewer_login,
        )
        dialog = LinkRemoteDialog(
            Path(entry.path),
            entry.name,
            suggestion=suggestion,
            current_url=entry.remote_url,
            credentials=lambda: git_credentials.for_url(dialog.url),
            parent=self,
        )
        if dialog.exec() != LinkRemoteDialog.DialogCode.Accepted:
            return

        url = dialog.url
        if not url:
            return
        if not self._set_server(entry, url, dialog.follow_up == AFTER_FETCH):
            return
        self._save_registry()
        self._sidebar.refresh()

        if entry.key == (self._entry.key if self._entry else ""):
            self._reload_current()
        self._start_scan(entry.key)

    def _edit_current_connection(self) -> None:
        """
        Opens the folder and server window for the selected project.

        Returns:
            None
        """

        if self._entry is not None:
            self._edit_connection(self._entry.key)

    def _do_force_push(self) -> None:
        """
        Overwrites the server's branch with the local one.

        Returns:
            None
        """

        entry = self._entry
        state = self._state
        if entry is None:
            return
        if state is not None and state.detached:
            self._show_notice("sync.detached", "sync.detached_hint", "warning")
            return

        answer = QMessageBox.question(
            self,
            i18n.t("confirm.force_push_title"),
            f"{i18n.t('confirm.force_push_hint')}\n\n{i18n.t('confirm.force_push_lease')}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        branch = state.branch if state else ""
        set_upstream = bool(state and not state.upstream)
        credentials = self._credentials(entry)

        def done(outcome: committer_mod.SaveOutcome) -> None:
            result = outcome.push
            if result is None or not result.failed:
                self._after_task(entry)
                return
            # Reloaded before the explanation, which a reload afterwards would hide.
            self._after_task(entry, scan=False)
            # A lease that no longer holds is the whole point of the flag: somebody
            # pushed in the meantime and their work would have been deleted.
            if "stale info" in result.message.lower():
                self._say(entry, "sync.lease_stale", "sync.lease_stale_hint", "warning")
            else:
                self._report_sync_for(entry, result)

        self._start_task(
            entry,
            "tasks.overwriting",
            lambda: committer_mod.upload(
                entry.path, branch, set_upstream, credentials, force_with_lease=True
            ),
            done,
        )

    def _abort_operation(self) -> None:
        """
        Stops an unfinished merge, cherry-pick or revert.

        Returns:
            None
        """

        if self._busy_guard():
            return

        entry = self._entry
        operation = self._unfinished_operation()
        if entry is None or not operation:
            return
        answer = QMessageBox.question(
            self,
            i18n.t("merge.abort_title"),
            i18n.t("merge.abort_prompt"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        runner = {
            "merge": branch_mod.merge_abort,
            "cherry-pick": branch_mod.cherry_pick_abort,
            "revert": branch_mod.revert_abort,
        }[operation]
        result = runner(entry.path)
        if result.failed:
            self._report(result)
            return
        self.statusBar().showMessage(i18n.t("merge.aborted"), 4000)
        self._reload_current()
        self._start_scan(entry.key)

    def _open_manual(self) -> None:
        """
        Opens the manual in whatever reads Markdown here.

        Returns:
            None
        """

        # In the language the window is running in, with English as the fallback:
        # a manual nobody can read is no more use than a missing one.
        docs = paths.project_root() / "docs"
        candidates = [
            docs / f"MANUAL.{i18n.current_language()}.md",
            docs / "MANUAL.en.md",
        ]
        manual = next((item for item in candidates if item.is_file()), None)
        if manual is None:
            self._show_notice("manual.missing", "manual.missing_hint", "warning")
            return
        if paths.IS_FROZEN:
            manual = self._lasting_manual(manual)
        open_with.open_path(manual)

    @staticmethod
    def _lasting_manual(manual: Path) -> Path:
        """
        Copies the manual and its pictures out of the executable's unpacked files.

        Those are deleted when Branchly ends, which would pull the file away from
        under the program showing it. The copy lives in the cache directory.

        Args:
            manual: The manual inside the unpacked files.

        Returns:
            Path: The copy, or the original when it could not be made.
        """

        target = paths.user_cache_dir() / "docs"
        try:
            target.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(manual, target / manual.name)
            pictures = manual.parent / "screenshots"
            if pictures.is_dir():
                shutil.copytree(pictures, target / "screenshots", dirs_exist_ok=True)
        except OSError:
            return manual
        return target / manual.name

    def _checkout_branch(self, name: str) -> None:
        """
        Switches to a branch.

        Args:
            name: Branch name, local or remote-tracking.

        Returns:
            None
        """

        if self._busy_guard():
            return

        entry = self._entry
        if entry is None:
            return
        result = branch_mod.checkout_branch(entry.path, name)
        if result.failed:
            self._report(result)
            return
        self._tabs.setCurrentIndex(TAB_CHANGES)
        self._reload_current()

    def _confirm_checkout_commit(self, oid: str) -> None:
        """
        Explains the detached state, offering a branch instead.

        Args:
            oid: Object id to check out.

        Returns:
            None
        """

        if self._busy_guard():
            return

        entry = self._entry
        if entry is None:
            return
        box = QMessageBox(self)
        box.setWindowTitle(i18n.t("confirm.checkout_detached_title"))
        box.setText(i18n.t("confirm.checkout_detached_title"))
        box.setInformativeText(i18n.t("confirm.checkout_detached_hint"))
        branch_button = box.addButton(
            i18n.t("confirm.checkout_detached_branch"), QMessageBox.ButtonRole.AcceptRole
        )
        look_button = box.addButton(
            i18n.t("confirm.checkout_detached_anyway"), QMessageBox.ButtonRole.DestructiveRole
        )
        box.addButton(i18n.t("action.cancel"), QMessageBox.ButtonRole.RejectRole)
        box.exec()

        clicked = box.clickedButton()
        if clicked is branch_button:
            self._prompt_branch_from(oid)
            return
        if clicked is look_button:
            result = branch_mod.checkout_revision(entry.path, oid)
            if result.failed:
                self._report(result)
                return
            self._reload_current()

    def _do_merge(self, oid: str) -> None:
        """
        Merges a commit into the current branch.

        Args:
            oid: Object id to merge.

        Returns:
            None
        """

        if self._busy_guard():
            return

        entry = self._entry
        if entry is None:
            return
        result = branch_mod.merge(entry.path, oid)
        self._reload_current()
        if result.failed:
            state = read_state(entry.path)
            if state.has_conflicts:
                self._open_conflict_assistant()
                return
            self._report(result)

    def _do_cherry_pick(self, oid: str) -> None:
        """
        Copies one commit onto the current branch.

        Args:
            oid: Object id to copy.

        Returns:
            None
        """

        if self._busy_guard():
            return

        entry = self._entry
        if entry is None:
            return
        result = branch_mod.cherry_pick(entry.path, oid)
        self._reload_current()
        if result.failed:
            state = read_state(entry.path)
            if state.has_conflicts:
                self._open_conflict_assistant()
                return
            self._report(result)

    def _confirm_revert(self, oid: str) -> None:
        """
        Confirms and then adds a commit undoing an earlier one.

        Args:
            oid: Object id to undo.

        Returns:
            None
        """

        if self._busy_guard():
            return

        entry = self._entry
        if entry is None:
            return
        if not self._confirm(
            i18n.t("confirm.revert_title"),
            i18n.t("confirm.revert_hint", version=oid[:7]),
            i18n.t("action.continue"),
        ):
            return
        result = branch_mod.revert(entry.path, oid)
        self._reload_current()
        if result.failed:
            state = read_state(entry.path)
            if state.has_conflicts:
                self._open_conflict_assistant()
                return
            self._report(result)

    def _confirm_reset(self, oid: str, mode: str) -> None:
        """
        Confirms and then moves the current branch to another commit.

        The hard variant is the only action in Branchly that can destroy work
        with no way back, so its confirmation spells that out.

        Args:
            oid: Object id to move to.
            mode: One of the reset modes.

        Returns:
            None
        """

        if self._busy_guard():
            return

        entry = self._entry
        if entry is None:
            return
        if mode == branch_mod.RESET_HARD and not self._confirm(
            i18n.t("confirm.reset_hard_title"),
            i18n.t("confirm.reset_hard_hint", version=oid[:7]),
            i18n.t("confirm.reset_hard_action"),
            destructive=True,
        ):
            return
        result = branch_mod.reset(entry.path, oid, mode)
        if result.failed:
            self._report(result)
            return
        self._reload_current()

    def _prompt_tag(self, oid: str) -> None:
        """
        Asks for a name and tags a commit.

        Args:
            oid: Object id to tag.

        Returns:
            None
        """

        if self._busy_guard():
            return

        entry = self._entry
        if entry is None:
            return
        name, accepted = QInputDialog.getText(self, i18n.t("graph.tag"), i18n.t("branch.new_prompt"))
        if not accepted or not name.strip():
            return
        result = branch_mod.create_tag(entry.path, name.strip(), oid)
        if result.failed:
            self._report(result, fallback_title="branch.invalid_name")
            return
        self._reload_graph()

    # ---------------------------------------------------------------------- sync

    def _do_fetch(self) -> None:
        """
        Downloads new commits without changing the working tree.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        credentials = self._credentials(entry)

        def done(result: GitResult) -> None:
            if result.failed:
                self._report_sync_for(entry, result)
                return
            self._after_task(entry)

        self._start_task(
            entry,
            "tasks.fetching",
            lambda: remote_mod.fetch(entry.path, credentials=credentials),
            done,
        )

    def _do_pull(self) -> None:
        """
        Fetches and integrates the server's commits.

        Returns:
            None
        """

        self._pull(None)

    def _pull(self, after) -> None:  # noqa: ANN001
        """
        Fetches and integrates the server's commits, then goes on.

        Kept apart from ``_do_pull``, which a menu entry connects to: Qt hands a
        slot with an optional argument the entry's "checked" flag in its place.

        Args:
            after: Called when it worked, for what has to follow, or None.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        credentials = self._credentials(entry)

        def done(result: GitResult) -> None:
            self._after_task(entry, scan=False)
            if result.failed:
                state = self._state if self._is_current(entry) else None
                if state is not None and state.has_conflicts:
                    self._open_conflict_assistant()
                    return
                self._report_sync_for(entry, result)
                return
            self._start_scan(entry.key)
            if after is not None:
                after()

        self._start_task(
            entry,
            "tasks.pulling",
            lambda: remote_mod.pull(entry.path, credentials=credentials),
            done,
        )

    def _pull_all(self) -> None:
        """
        Brings every project up to the server's version in one run.

        Deliberately fast-forward only, and deliberately modal: this is the one
        bulk action that writes to working trees, so nothing else may touch a
        project while a worker is inside it. Whatever cannot be fast-forwarded is
        reported by name rather than merged behind the user's back.

        Returns:
            None
        """

        self._run_bulk(MODE_PULL)

    def _update_one(self, key: str) -> None:
        """
        Brings one project up to the server's version.

        The same careful run as for every project, over just this one: fast-forward
        only, and a project that cannot be forwarded is named with the reason
        instead of being merged.

        Args:
            key: Registry key of the project.

        Returns:
            None
        """

        entry = self._find(key)
        if entry is not None:
            self._run_bulk(MODE_PULL, [entry])

    def _push_all(self) -> None:
        """
        Sends every project's unsent commits to the server in one run.

        Never forced and never publishing a branch the server has not seen:
        whatever cannot simply be sent is reported by name.

        Returns:
            None
        """

        self._run_bulk(MODE_PUSH)

    def _run_bulk(self, mode: BulkMode, entries: list[RepoEntry] | None = None) -> None:
        """
        Runs a pull or a push over every project and reloads what changed.

        Args:
            mode: Which of the two.
            entries: The projects to cover, every project when omitted.

        Returns:
            None
        """

        if self._scans.is_running or self._auto_pulls.is_running:
            self.statusBar().showMessage(i18n.t("pull_all.busy"), 4000)
            return
        scan_key = entries[0].key if entries is not None and len(entries) == 1 else ""
        if entries is None:
            entries = self._registry.entries
        if not entries:
            self._show_notice(mode.heading, mode.nothing, "info")
            return

        dialog = PullAllDialog(
            puller.build_jobs(entries),
            self,
            mode,
            close_when_done=self._settings.bulk_close_when_done,
        )
        dialog.exec()
        if not dialog.results:
            return
        if any(result.changed for result in dialog.results):
            self._reload_current()
        if dialog.summary is not None:
            # The window may have closed by itself, so the totals stay on screen
            # here: a skipped or failed project is not something to miss. Shown
            # after the reload, which would otherwise hide them again.
            title, detail, token = dialog.summary
            self._notice.clear_actions()
            self._notice.set_message(title, detail, token)
            self._notice.setVisible(True)
        # Every badge is stale now, whether the project moved or was only fetched.
        self._start_scan(scan_key)

    def _do_push(self) -> bool:
        """
        Sends local commits to the server, without freezing the window.

        Returns:
            bool: True when the upload started.
        """

        entry = self._entry
        if entry is None:
            return False
        state = self._state
        if state is not None and state.detached:
            # Nothing to send anywhere: a detached HEAD is not on a branch, so
            # there is no branch to push and none to record an upstream for.
            self._show_notice("sync.detached", "sync.detached_hint", "warning")
            return False

        # An upstream is recorded on the first push of a branch, and git then
        # needs the branch by name: without it, it refuses with a fatal. The name
        # is passed only in that case. With an upstream already in place, git
        # follows the tracking configuration, which may well point at a remote
        # branch that is not called the same thing.
        set_upstream = bool(state and not state.upstream)
        branch = state.branch if set_upstream and state is not None else ""
        credentials = self._credentials(entry)
        return self._start_task(
            entry,
            "tasks.uploading",
            lambda: committer_mod.upload(entry.path, branch, set_upstream, credentials),
            lambda outcome: self._push_done(entry, outcome),
        )

    def _push_done(self, entry: RepoEntry, outcome: committer_mod.SaveOutcome) -> None:
        """
        Takes the end of an upload, on the window's thread.

        Args:
            entry: The project.
            outcome: How it ended, with the server's branch already fetched when
                the upload was refused.

        Returns:
            None
        """

        result = outcome.push
        if result is None or not result.failed:
            self._after_task(entry)
            return
        # Read the project again first: a reload settles the notice strip on what
        # the project's state says, and done afterwards it took the explanation of
        # the refusal straight off the screen again.
        self._after_task(entry, scan=False)
        hints = {
            "sync.push_rejected": "sync.push_rejected_hint",
            "sync.no_upstream": "sync.no_upstream_hint",
            "sync.detached": "sync.detached_hint",
        }
        key = result.error_key()
        if key not in hints:
            self._report_sync_for(entry, result)
            return
        if key in ("sync.push_rejected", "sync.no_upstream") and self._is_current(entry):
            # A refused upload can have one more reason than the server being
            # ahead: the two may share no history at all. The server's branch was
            # fetched for exactly this, which writes no file here.
            if self._offer_unrelated_fix():
                return
        if key == "sync.push_rejected" and self._is_current(entry):
            self._show_push_rejected_notice()
        else:
            self._say(entry, key, hints[key], "warning")

    # ------------------------------------------------------------------ unrelated

    def _offer_unrelated_fix(self, force: bool = False) -> bool:
        """
        Opens the fix window when the project and its server share no history.

        Called after activating a project and after a refused upload. Cancel
        remembers what was asked about so a plain reload does not ask again;
        selecting the project anew clears that, and so does asking by hand.

        Args:
            force: Whether to ask even though it was cancelled before.

        Returns:
            bool: True when the question is the one that applies to this
                project, answered or not, so that no other fix is offered over
                it. False when it does not apply.
        """

        entry = self._entry
        state = self._state
        if entry is None or state is None:
            return False
        found = unrelated_mod.detect(entry.path, state)
        if found is None:
            if force:
                self._show_notice("unrelated.none", "", "info")
            return False
        signature = (entry.key, found.local_oid, found.server_oid)
        if not force and self._unrelated_dismissed == signature:
            return True

        dialog = UnrelatedDialog(entry.name, found, dirty=not state.is_clean, parent=self)
        outcome = dialog.exec()
        if outcome == ADOPT_RESULT:
            # The server is the one that is right: a different window explains that.
            self._unrelated_dismissed = None
            self._offer_adopt_fix(force=True)
            return True
        if outcome != QDialog.DialogCode.Accepted or not dialog.summary:
            self._unrelated_dismissed = signature
            return True
        self._unrelated_dismissed = None
        self._apply_unrelated_fix(dialog.summary)
        return True

    def _apply_unrelated_fix(self, summary: str) -> None:
        """
        Puts the project's files on top of the server's history and uploads them.

        Args:
            summary: What the new version is called.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        credentials = self._credentials(entry)

        def done(outcome: unrelated_mod.ResolveResult) -> None:
            self._after_task(entry, scan=False)
            if outcome.blocked_key:
                detail = (
                    "divergence.dirty_hint"
                    if outcome.blocked_key == unrelated_mod.BLOCKED_DIRTY
                    else ""
                )
                self._say(entry, outcome.blocked_key, detail, "warning")
                return
            if not outcome.ok:
                if outcome.step is not None:
                    self._report_sync_for(entry, outcome.step)
                return
            self._start_scan(entry.key)
            self.statusBar().showMessage(f"{entry.name}: {i18n.t('unrelated.done')}", 6000)

        self._start_task(
            entry,
            "tasks.joining",
            lambda: unrelated_mod.resolve(entry.path, summary, credentials=credentials),
            done,
        )

    # ------------------------------------------------------------------ adopt

    def _offer_adopt_fix(self, force: bool = False) -> bool:
        """
        Opens the window that offers to take over the server's version.

        Asked for by hand from the Branch menu, and from the windows for histories
        that share nothing and for diverged branches.

        Args:
            force: Whether to say so when it does not apply.

        Returns:
            bool: True when the window was shown, answered or not.
        """

        entry = self._entry
        state = self._state
        if entry is None or state is None:
            return False
        found = adopt_mod.detect(entry.path, state)
        if found is None:
            if force:
                self._show_notice("adopt.none", "", "info")
            return False
        dialog = AdoptDialog(entry.name, found, dirty=not state.is_clean, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return True
        self._apply_adopt()
        return True

    def _apply_adopt(self) -> None:
        """
        Moves the project onto the server's newest version and keeps the old one.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        credentials = self._credentials(entry)

        def done(outcome: adopt_mod.AdoptResult) -> None:
            self._after_task(entry, scan=False)
            if outcome.blocked_key:
                detail = (
                    "divergence.dirty_hint"
                    if outcome.blocked_key == adopt_mod.BLOCKED_DIRTY
                    else ""
                )
                self._say(entry, outcome.blocked_key, detail, "warning")
                return
            if not outcome.ok:
                if outcome.step is not None:
                    self._report_sync_for(entry, outcome.step)
                return
            self._start_scan(entry.key)
            self.statusBar().showMessage(
                f"{entry.name}: {i18n.t('adopt.done', backup=outcome.backup)}", 12000
            )

        self._start_task(
            entry,
            "tasks.adopting",
            lambda: adopt_mod.adopt(entry.path, credentials=credentials),
            done,
        )

    # ------------------------------------------------------------------ divergence

    def _offer_divergence_fix(self, force: bool = False) -> None:
        """
        Opens the fix dialog when this project and the server each moved.

        Called after activating a project, and from the refused-upload strip.
        Cancel remembers the counts so a plain reload does not ask again;
        selecting the project anew clears that, and so does asking by hand.

        Args:
            force: Whether to ask even though it was cancelled before.

        Returns:
            None
        """

        entry = self._entry
        state = self._state
        if entry is None or state is None or not divergence_mod.should_offer(state):
            return
        signature = (entry.key, state.ahead, state.behind)
        if not force and self._divergence_dismissed == signature:
            return

        dialog = DivergenceDialog(
            entry.name,
            state.ahead,
            state.behind,
            dirty=not state.is_clean,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._divergence_dismissed = signature
            return
        mode = dialog.chosen_mode
        if not mode:
            self._divergence_dismissed = signature
            return
        self._divergence_dismissed = None
        if mode == MODE_ADOPT:
            self._offer_adopt_fix(force=True)
            return
        self._apply_divergence_fix(mode)

    def _apply_divergence_fix(self, mode: str) -> None:
        """
        Runs the chosen divergence fix and refreshes the panels.

        Args:
            mode: ``MODE_REBASE_PUSH`` or ``MODE_MERGE_PUSH``.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        credentials = self._credentials(entry)

        def done(outcome: divergence_mod.ResolveResult) -> None:
            self._after_task(entry, scan=False)
            if outcome.blocked_key:
                detail = (
                    "divergence.dirty_hint"
                    if outcome.blocked_key == divergence_mod.BLOCKED_DIRTY
                    else ""
                )
                self._say(entry, outcome.blocked_key, detail, "warning")
                return
            if outcome.needs_conflict_assistant:
                if self._is_current(entry):
                    self._open_conflict_assistant()
                else:
                    self._say(entry, "conflict.intro_start", "", "warning")
                return
            if not outcome.ok:
                failed = outcome.failed_step
                if failed is None:
                    return
                hints = {
                    "sync.push_rejected": "sync.push_rejected_hint",
                    "sync.no_upstream": "sync.no_upstream_hint",
                    "sync.detached": "sync.detached_hint",
                }
                key = failed.error_key()
                if key == "sync.push_rejected" and self._is_current(entry):
                    self._show_push_rejected_notice()
                elif key in hints:
                    self._say(entry, key, hints[key], "warning")
                else:
                    self._report_sync_for(entry, failed)
                return
            self._start_scan(entry.key)
            self.statusBar().showMessage(f"{entry.name}: {i18n.t('divergence.done')}", 4000)

        self._start_task(
            entry,
            "tasks.fixing",
            lambda: divergence_mod.resolve(entry.path, mode, credentials=credentials),
            done,
        )

    # ------------------------------------------------------------------ conflicts

    def _open_conflict_assistant(self) -> None:
        """
        Loads the conflicts and walks the user through them.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        files = conflict_mod.load_all(entry.path)
        if not files:
            self._reload_current()
            return
        dialog = ConflictDialog(Path(entry.path), files, self)
        dialog.finished_merge.connect(lambda: self.statusBar().showMessage(i18n.t("action.finish"), 4000))
        dialog.exec()
        self._reload_current()
        self._start_scan(entry.key)

    # --------------------------------------------------------------- repositories

    def _prompt_add_repo(self) -> None:
        """
        Asks for a folder and adds the repository it belongs to.

        Returns:
            None
        """

        chosen = QFileDialog.getExistingDirectory(
            self, i18n.t("repo.add_title"), str(paths.default_clone_parent())
        )
        if not chosen:
            return
        outcome, entry = self._registry.add(chosen)
        if outcome == ADD_NOT_A_REPOSITORY:
            # A folder that is not a project yet is not a mistake, it is the
            # normal state of work that has not been put under version control.
            # Refusing it and stopping there left the user with nothing to do.
            entry = self._offer_setup(Path(chosen))
            if entry is None:
                return
        elif entry is None:
            QMessageBox.information(
                self, i18n.t("error.title"), i18n.t("repo.add_not_git_hint", path=chosen)
            )
            return
        elif outcome == ADD_DUPLICATE:
            self.statusBar().showMessage(i18n.t("repo.add_duplicate"), 4000)

        self._save_registry()
        self._sidebar.refresh()
        self._sidebar.select_key(entry.key)
        self._activate(entry)
        self._start_scan(entry.key)

    def _offer_setup(self, folder: Path) -> RepoEntry | None:
        """
        Offers to make a plain folder into a project, then to give it a server.

        The two steps are separate questions because they are separate
        decisions. A project that stays on this computer is a perfectly good
        project, so the address is offered and not demanded.

        Args:
            folder: The folder the user picked.

        Returns:
            RepoEntry | None: The new entry, or None when the user said no or it
                could not be created.
        """

        answer = QMessageBox.question(
            self,
            i18n.t("repo.setup_title"),
            i18n.t("repo.setup_prompt", path=str(folder)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return None

        created = branch_mod.init_repository(folder)
        if created.failed:
            self._report(created)
            return None

        outcome, entry = self._registry.add(folder)
        if entry is None:
            self._show_notice("repo.setup_failed", "repo.add_not_git_hint", "danger", path=str(folder))
            return None
        if outcome == ADD_DUPLICATE:
            self.statusBar().showMessage(i18n.t("repo.add_duplicate"), 4000)

        self._save_registry()
        self._sidebar.refresh()
        # Straight on to the address, because "where does this live on a server"
        # is the next thing anybody wants to answer, and cancelling out of it
        # leaves a working local project behind.
        self._link_remote(entry.key)
        return entry

    def _discover_repositories(self, roots: list[Path] | None = None) -> None:
        """
        Searches the disk for repositories and registers the ones picked.

        Args:
            roots: Folders to search, defaulting to the home directory.

        Returns:
            None
        """

        known = {entry.key for entry in self._registry.entries}
        dialog = DiscoverDialog(known, self._registry.categories, roots, self)
        if dialog.exec() != DiscoverDialog.DialogCode.Accepted:
            return

        added: list[RepoEntry] = []
        skipped = 0
        for path in dialog.chosen:
            outcome, entry = self._registry.add(path, dialog.category)
            if entry is None or outcome != ADD_OK:
                # A path that stopped being a repository between the scan and the
                # click, or one that was already there. Neither is worth a dialog.
                skipped += 1
                continue
            added.append(entry)

        if not added:
            self.statusBar().showMessage(i18n.t("discover.nothing_added"), 5000)
            return

        self._save_registry()
        self._sidebar.refresh()
        self.statusBar().showMessage(
            i18n.t("discover.added", count=len(added)), 6000
        )
        del skipped

        first = added[0]
        self._sidebar.select_key(first.key)
        self._activate(first)
        # One scan for all of them rather than one per project, so the sidebar
        # fills in as the results come back.
        for entry in added:
            self._start_scan(entry.key)

    def _discover_github(self) -> None:
        """
        Lists the account's repositories on GitHub that Branchly does not have,
        clones the ticked ones and registers them.

        Returns:
            None
        """

        if not self._settings.github_enabled or not self._github.has_token:
            if not self.ask_signin("github.signin_for_discover_hint") or not self._open_signin():
                return
            if not self._github.has_token:
                return

        # Only projects whose folder is still there count as known. A leftover
        # entry for a deleted nested clone must not block setting the repository
        # up in the real project folder.
        known: dict[str, str] = {}
        known_paths: dict[str, Path] = {}
        for entry in self._registry.entries:
            key = github_discovery.slug_key(entry.remote_url)
            if not key:
                continue
            path = Path(entry.path)
            if not path.exists():
                continue
            known[key] = entry.name
            known_paths[key] = path
        folder = (
            Path(self._settings.github_clone_folder)
            if self._settings.github_clone_folder
            else github_discovery.default_folder(entry.path for entry in self._registry.entries)
        )
        dialog = GitHubDiscoverDialog(
            self._github, known, self._registry.categories, folder, self, known_paths=known_paths
        )
        dialog.exec()

        if str(dialog.folder) != self._settings.github_clone_folder:
            self._settings.github_clone_folder = str(dialog.folder)
            save_settings(self._settings)

        added: list[RepoEntry] = []
        for path in dialog.added:
            outcome, entry = self._registry.add(path, dialog.category)
            if entry is not None and outcome == ADD_OK:
                added.append(entry)
        if not added:
            return

        self._save_registry()
        self._sidebar.refresh()
        self.statusBar().showMessage(i18n.t("discover.added", count=len(added)), 6000)
        self._sidebar.select_key(added[0].key)
        self._activate(added[0])
        for entry in added:
            self._start_scan(entry.key)

    def _maybe_offer_discovery(self) -> None:
        """
        Offers the search once, on the first start with an empty project list.

        Returns:
            None
        """

        if self._settings.discovery_offered or self._registry.entries:
            return
        self._settings.discovery_offered = True
        save_settings(self._settings)
        self._discover_repositories()

    def _open_clone_dialog(self, initial_url: str = "") -> None:
        """
        Opens the clone dialog and registers whatever it produced.

        Args:
            initial_url: Address to start from, used right after a repository was
                created on GitHub.

        Returns:
            None
        """

        dialog = CloneDialog(self._registry.categories, initial_url, self._github, self)
        if dialog.exec() != CloneDialog.DialogCode.Accepted:
            return
        target = dialog.cloned_path
        if target is None:
            return
        _outcome, entry = self._registry.add(target, dialog.chosen_category)
        if entry is None:
            return
        self._save_registry()
        self._sidebar.refresh()
        self._sidebar.select_key(entry.key)
        self._activate(entry)
        self.statusBar().showMessage(i18n.t("clone.done", name=entry.name), 5000)
        self._start_scan(entry.key)

    def _prompt_rename_repo(self, key: str) -> None:
        """
        Asks for a new display name.

        Args:
            key: Registry key.

        Returns:
            None
        """

        entry = self._find(key)
        if entry is None:
            return
        name, accepted = QInputDialog.getText(
            self, i18n.t("repo.rename_title"), i18n.t("repo.rename_prompt"), text=entry.name
        )
        if not accepted:
            return
        if self._registry.rename(entry, name):
            self._save_registry()
            self._sidebar.refresh()
            if self._entry is entry:
                self._repo_label.setText(entry.name)

    def _edit_connection(self, key: str) -> None:
        """
        Changes where a project lives on this computer and on the server.

        One window for both, because they are the same question asked twice:
        where is this project? A project whose folder was moved shows as missing
        and is pointed at its new folder here; one whose server changed gets the
        new address here, and the server's answer is about the folder chosen.

        Args:
            key: Registry key of the project.

        Returns:
            None
        """

        entry = self._find(key)
        if entry is None:
            return

        suggestion = ""
        if not entry.remote_url and entry.exists:
            suggestion = remote_link.suggest_url(
                entry.path.name,
                [other.remote_url for other in self._registry.entries if other.remote_url],
                fallback_owner=self._viewer_login,
            )
        dialog = LinkRemoteDialog(
            Path(entry.path),
            entry.name,
            suggestion=suggestion,
            current_url=entry.remote_url,
            credentials=lambda: git_credentials.for_url(dialog.url),
            parent=self,
            folder=Path(entry.path),
        )
        if dialog.exec() != LinkRemoteDialog.DialogCode.Accepted:
            return

        if dialog.folder_changed and dialog.folder is not None:
            if not self._relocate_entry(entry, dialog.folder):
                return

        url = dialog.url
        if url and url != remote_mod.remote_fetch_url(entry.path):
            if not self._set_server(entry, url, dialog.follow_up == AFTER_FETCH):
                return

        self._save_registry()
        self._sidebar.refresh()
        if self._entry is not None and self._entry.key == entry.key:
            self._reload_current()
        self._start_scan(entry.key)

    def _relocate_entry(self, entry: RepoEntry, root: Path) -> bool:
        """
        Points a project at the folder it moved to.

        Args:
            entry: The project.
            root: The project's top folder, already known to be a Git project.

        Returns:
            bool: True when the project now lives there. False after saying why
                not, with nothing changed.
        """

        old_key = entry.key
        outcome, found = self._registry.relocate(entry, root)
        if outcome == ADD_DUPLICATE and found is not None:
            self._show_notice(
                "repo.relocate_duplicate",
                "repo.relocate_duplicate_hint",
                "warning",
                name=found.name,
            )
            return False
        if outcome != ADD_OK:
            self._show_notice(
                "repo.relocate_not_repo", "repo.relocate_not_repo_hint", "warning", path=str(root)
            )
            return False

        if old_key in self._drafts:
            self._drafts[entry.key] = self._drafts.pop(old_key)
        self._save_registry()
        self._sidebar.refresh()
        self._sidebar.select_key(entry.key)
        self._activate(entry)
        self._hide_notice()
        self.statusBar().showMessage(
            i18n.t("repo.relocated", name=entry.name, path=str(entry.path)), 6000
        )
        return True

    def _set_server(self, entry: RepoEntry, url: str, fetch_afterwards: bool) -> bool:
        """
        Writes a project's server address and, when asked, fetches from it.

        Args:
            entry: The project.
            url: The address.
            fetch_afterwards: Whether to fetch once the address is set. Only
                tracking refs are written: no file in the working tree moves,
                which is what makes this safe to offer next to the connection.

        Returns:
            bool: True when the address was written.
        """

        had_remote = bool(remote_mod.remote_fetch_url(entry.path))
        result = (
            remote_mod.set_remote_url(entry.path, url)
            if had_remote
            else remote_mod.add_remote(entry.path, url)
        )
        if result.failed:
            self._report(result)
            return False
        entry.remote_url = url
        self.statusBar().showMessage(i18n.t("link.done", url=url), 6000)
        if fetch_afterwards:
            fetched = remote_mod.fetch(entry.path, credentials=self._credentials(entry))
            if fetched.failed:
                self._report_sync(fetched, entry)
        return True

    def _prompt_remove_repo(self, key: str) -> None:
        """
        Confirms and then forgets a repository.

        Args:
            key: Registry key.

        Returns:
            None
        """

        entry = self._find(key)
        if entry is None:
            return
        if not self._confirm(
            i18n.t("repo.remove_title"),
            i18n.t("repo.remove_prompt", name=entry.name),
            i18n.t("action.remove"),
        ):
            return
        self._registry.remove(entry)
        self._drafts.pop(entry.key, None)
        self._save_registry()
        self._sidebar.refresh()
        if self._entry is entry:
            self._entry = None
            entries = self._registry.entries
            if entries:
                self._sidebar.select_key(entries[0].key)
                self._activate(entries[0])
            else:
                self._show_empty_state()

    def _find(self, key: str) -> RepoEntry | None:
        """
        Looks up a registry entry by key.

        Args:
            key: Registry key.

        Returns:
            RepoEntry | None: The entry, or None.
        """

        for entry in self._registry.entries:
            if entry.key == key:
                return entry
        return None

    # -------------------------------------------------------------------- scans

    def _start_scan(self, key: str, online: bool = True) -> bool:
        """
        Scans one repository, or all of them.

        Args:
            key: Registry key, or an empty string for every repository.
            online: Whether the servers may be asked as well, which also needs the
                setting that allows it.

        Returns:
            bool: True when the batch started. A batch is refused while another
                one runs, and a caller that cares can try again later.
        """

        entries = self._registry.entries
        if key:
            entries = [item for item in entries if item.key == key]
        if not entries:
            return False
        started = self._scans.start(
            scanner.build_requests(
                entries, online and self._settings.check_online_automatically
            )
        )
        if not started and self._scans.is_running:
            # A request made while another batch runs is kept, not dropped: the
            # batch running may have read the project before what the caller just
            # did to it. After "Save and upload" the scan begun by the save was
            # still running when the upload ended, so the refresh the upload asked
            # for was refused and the project kept showing the commit as waiting.
            # An empty key means every project, and covers any single one.
            if self._pending_scan_key != "":
                self._pending_scan_key = key
                self._pending_scan_online = online
            elif not key:
                self._pending_scan_online = self._pending_scan_online or online
        return started

    def _configure_checks(self) -> None:
        """
        Applies the two background intervals.

        Returns:
            None
        """

        self._scheduler.configure(self._settings.auto_check_minutes)
        self._server_scheduler.configure(
            self._settings.server_check_minutes
            if self._settings.check_online_automatically
            else 0
        )

    def _start_server_scan(self) -> None:
        """
        Asks the servers about every project, beside whatever else is checked.

        Returns:
            None
        """

        if self._closing or not self._settings.check_online_automatically:
            return
        self._server_scans.start(scanner.build_requests(self._registry.entries, True))

    def _on_server_batch_finished(self) -> None:
        """
        Applies what the servers said, and updates projects when that is wanted.

        Returns:
            None
        """

        if self._closing:
            return
        self._save_registry()
        self._sidebar.resort()
        self._sidebar.refresh_summary()
        self._start_auto_pull()

    def _start_auto_pull(self) -> None:
        """
        Fast-forwards the projects with news on the server and no work of their own.

        ``puller.pull_one`` checks each project again and leaves anything unclear
        alone, so this only picks who is worth asking.

        Returns:
            None
        """

        # A dialog may be working on a project right now, so wait for the next round.
        if not self._settings.auto_pull or QApplication.activeModalWidget() is not None:
            return
        busy = self._tasks.busy_keys()
        waiting = [
            entry
            for entry in self._registry.entries
            if (entry.status.incoming or entry.status.behind)
            and not entry.status.is_dirty
            and not entry.status.ahead
            and entry.key not in busy
        ]
        if waiting and not self._auto_pulls.is_running:
            self._auto_pulled = 0
            self._auto_pull_keys = {entry.key for entry in waiting}
            self._auto_pulls.start(puller.build_jobs(waiting))

    def _on_auto_pull_result(self, result: puller.PullResult) -> None:
        """
        Counts a project the background pull moved.

        Args:
            result: Outcome for one project.

        Returns:
            None
        """

        self._auto_pull_keys.discard(result.key)
        if result.changed:
            self._auto_pulled += 1

    def _on_auto_pulls_finished(self) -> None:
        """
        Shows what the background pull brought.

        Returns:
            None
        """

        # Also the projects whose worker raised, which report no result.
        self._auto_pull_keys.clear()
        if self._closing:
            return
        self._start_scan("", online=False)
        if not self._auto_pulled:
            return
        self._reload_current()
        self.statusBar().showMessage(
            i18n.plural(self._auto_pulled, "auto_pull.done_one", "auto_pull.done_many"), 10000
        )

    # ------------------------------------------------------------- ai drafts

    def _watch_ai_drafts(self) -> None:
        """
        Notices messages and commits that ``branchly-cli`` leaves behind.

        Returns:
            None
        """

        folder = ai_drafts.drafts_dir()
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError:
            # Drafts are still read whenever a project is opened or focused.
            return
        self._draft_watcher = QFileSystemWatcher([str(folder)], self)
        self._draft_watcher.directoryChanged.connect(self._on_ai_change)

    def _on_ai_change(self, _path: str = "") -> None:
        """
        Takes in something ``branchly-cli`` just did.

        Args:
            _path: The watched folder.

        Returns:
            None
        """

        if self._closing:
            return
        self._start_scan("", online=False)
        self._reload_current()

    def _offer_ai_draft(self) -> None:
        """
        Puts a suggested message into the empty commit box of the current project.

        Text the user typed is never replaced.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        draft = ai_drafts.load(entry.path) if self._settings.ai_suggest else None
        if draft is not None and self._state is not None and self._state.ok and self._state.is_clean:
            # Whatever it described has been committed some other way.
            ai_drafts.discard(entry.path)
            draft = None
        box = self._changes.commit_draft()
        ours = self._ai_applied.get(entry.key) == (box.summary, box.description)
        if draft is None:
            if ours:
                self._ai_applied.pop(entry.key, None)
                self._changes.clear_draft()
            self._changes.hide_ai_hint()
            return
        suggested = (draft.summary, draft.description)
        untouched = not (box.summary.strip() or box.description.strip() or box.amend)
        if not (untouched or ours or (box.summary, box.description) == suggested):
            self._changes.hide_ai_hint()
            return
        if (box.summary, box.description) != suggested:
            self._changes.set_draft(CommitDraft(summary=draft.summary, description=draft.description))
        self._ai_applied[entry.key] = suggested
        self._changes.show_ai_hint(draft.author, draft.created)

    def _discard_ai_draft(self) -> None:
        """
        Throws the suggested message of the current project away.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        ai_drafts.discard(entry.path)
        self._ai_applied.pop(entry.key, None)
        self._changes.clear_draft()
        self._changes.hide_ai_hint()

    def _schedule_current_scan(self) -> None:
        """
        Asks for the current repository to be scanned shortly.

        Debounced rather than immediate: moving through the project list with
        the arrow keys would otherwise start a scan for every repository passed
        on the way to the one actually wanted.

        Returns:
            None
        """

        if self._closing or self._entry is None:
            return
        self._switch_scan_timer.start()

    def _scan_current(self) -> None:
        """
        Scans the repository that is selected right now.

        Returns:
            None
        """

        entry = self._entry
        if self._closing or entry is None:
            return
        if not self._start_scan(entry.key):
            # Another batch is running and a second one is refused. Remember the
            # request so it is made good when that batch finishes.
            self._pending_scan_key = entry.key

    def _refresh_on_focus(self) -> None:
        """
        Brings the window up to date after it was given focus.

        This is the case the whole feature exists for: the user edits files in
        another program and comes back, and what Branchly shows has to be what is
        on disk rather than what was there when they left.

        GitHub is deliberately left out of it. Those are network requests against
        a rate limit, the data behind them changes in minutes rather than
        seconds, and the panel has its own refresh button.

        Returns:
            None
        """

        if self._closing or not self._focus_throttle.allow():
            return
        # Every project, not only the open one: coming back from another program
        # is when work done elsewhere has to show up at once.
        self._start_scan("", online=False)
        if self._entry is None:
            return
        self._reload_current()
        self._reload_diff()
        self._schedule_current_scan()

    def _on_scan_result(self, result: scanner.ScanResult) -> None:
        """
        Applies one scan result to its entry and row.

        Args:
            result: Fresh scan outcome.

        Returns:
            None
        """

        entry = self._find(result.key)
        if entry is None:
            return
        scanner.apply_result(entry, result)
        self._sidebar.update_entry(entry)
        self._update_push_all_button()

    def _run_pending_scan(self) -> None:
        """
        Starts a scan that was refused while another batch was running.

        Returns:
            None
        """

        key = self._pending_scan_key
        # A single project is always checked in full, which costs one question.
        online = self._pending_scan_online or bool(key)
        self._pending_scan_key = None
        self._pending_scan_online = False
        if self._closing or key is None:
            return
        if not key or self._find(key) is not None:
            self._start_scan(key, online=online)

    def _on_scan_batch_finished(self) -> None:
        """
        Saves the registry and refreshes the summary after a batch.

        Returns:
            None
        """

        self._save_registry()
        # What the check found may change the order, so it is applied once the
        # check is over rather than row by row while it runs.
        self._sidebar.resort()
        self._sidebar.refresh_summary()
        self._run_pending_scan()

    # ------------------------------------------------------------------- github

    def _reload_github(self) -> None:
        """
        Points the GitHub panel at the current repository.

        What the panel needs before it can show anything is not in the registry:
        which account the token belongs to, what the default branch is called on
        the server, and whether this account may write here. Those are fetched
        first, and the panel is switched over in one step once they are known,
        rather than being set up twice and reloading itself in between.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        if not self._settings.github_enabled or not self._github.has_token:
            self._pull_requests.show_message("github.no_token", "github.no_token_hint", "info")
            return

        remote = entry.remote_url or remote_mod.remote_fetch_url(entry.path)
        slug = github_slug(remote)
        if slug is None:
            self._pull_requests.show_message("github.not_github", "github.not_github_hint", "info")
            return

        owner, repo = slug
        branch = self._state.display_branch if self._state else ""
        key = entry.key
        self._pending_github_key = key
        self._pull_requests.show_message("github.loading", "", "info")
        self._github_runner.submit(
            lambda: self._fetch_github_context(owner, repo, branch),
            lambda outcome: self._on_github_context(key, owner, repo, branch, outcome),
        )

    def _fetch_github_context(self, owner: str, repo: str, branch: str) -> tuple:
        """
        Collects what the panel and the sidebar badge need, on a worker thread.

        Args:
            owner: Repository owner.
            repo: Repository name.
            branch: Branch checked out locally.

        Returns:
            tuple: ``(viewer login, repository result, open pull requests, check
                state)``.
        """

        login = self._viewer_login
        if not login:
            viewer, _error = self._github.viewer()
            login = viewer.login if viewer is not None else ""
        repository = self._github.repository(owner, repo)
        count, check, _error = self._github.repository_badge(owner, repo, branch)
        return login, repository, count, check

    def _on_github_context(
        self, key: str, owner: str, repo: str, branch: str, outcome: object
    ) -> None:
        """
        Switches the panel over once the repository is known.

        Args:
            key: Registry key the fetch was started for.
            owner: Repository owner.
            repo: Repository name.
            branch: Branch checked out locally.
            outcome: What the fetch returned or raised.

        Returns:
            None
        """

        # The user may have selected a different project while this was running.
        if key != self._pending_github_key:
            return
        if isinstance(outcome, Exception):
            self._pull_requests.show_message("error.title", "error.git_failed", "danger")
            return

        login, repository, count, check = outcome
        self._viewer_login = login
        self._refresh_account_menu()
        if not repository.ok:
            self._pull_requests.show_message("error.title", repository.error_key, "danger")
            return

        details = repository.payload
        owner, repo = self._follow_github_rename(key, owner, repo, details.full_name)
        self._pull_requests.set_context(
            GitHubContext(
                owner=owner,
                repo=repo,
                viewer_login=login,
                local_branch=branch,
                default_branch=details.default_branch,
                can_push=details.can_push,
                can_administer=details.can_administer,
                merge_methods=tuple(
                    name for name, allowed in details.merge_methods.items() if allowed
                ),
                delete_branch_on_merge=details.delete_branch_on_merge,
            )
        )

        entry = self._find(key)
        if entry is not None:
            entry.status.open_pull_requests = count
            entry.status.check_state = check
            self._sidebar.update_entry(entry)

    def _follow_github_rename(
        self, key: str, owner: str, repo: str, full_name: str
    ) -> tuple[str, str]:
        """
        Moves the project's remote when GitHub reports the repository elsewhere.

        GitHub answers a request for an old name with the repository under its
        new one, so comparing the two is all it takes to notice a rename or a
        transfer. Nothing is asked: the remote only follows where GitHub already
        sends every request, and the strip above the tabs says what happened.

        Args:
            key: Registry key of the project.
            owner: Owner from the remote URL.
            repo: Repository name from the remote URL.
            full_name: ``owner/name`` GitHub reported.

        Returns:
            tuple[str, str]: The owner and name to use from now on.
        """

        entry = self._find(key)
        if entry is None:
            return owner, repo
        remote = remote_mod.remote_fetch_url(entry.path) or entry.remote_url
        rename = github_rename.detect(remote, full_name)
        if rename is None:
            return owner, repo
        new_owner, new_repo = rename.new_slug.split("/", 1)

        outcome = github_rename.apply(entry.path, rename)
        if not outcome.ok:
            self._show_notice(
                "github.renamed_failed",
                "github.renamed_failed_hint",
                "warning",
                old=rename.old_slug,
                new=rename.new_slug,
                url=rename.new_url,
            )
            return new_owner, new_repo

        entry.remote_url = rename.new_url
        # A display name that was simply the old repository name follows it. One
        # the user chose stays.
        if entry.name == rename.old_name:
            self._registry.rename(entry, rename.new_name)
        self._save_registry()
        self._sidebar.update_entry(entry)
        if entry is self._entry:
            self._repo_label.setText(entry.name)
        self._show_notice(
            "github.renamed",
            "github.renamed_hint",
            "info",
            old=rename.old_slug,
            new=rename.new_slug,
            url=rename.new_url,
            folder=entry.path.name,
        )
        return new_owner, new_repo

    def _create_github_repository(self) -> None:
        """
        Creates a repository on GitHub and offers to clone it.

        Returns:
            None
        """

        if not self._settings.github_enabled or not self._github.has_token:
            # Creating a repository needs a GitHub login. Rather than only saying
            # so, the question offers to sign in, and the creation goes on from
            # there once that worked.
            if not self.ask_signin_for_repository() or not self._open_signin():
                return
            if not self._github.has_token:
                return
        self._github_runner.submit(self._github.organizations, self._prompt_new_repository)

    def ask_signin_for_repository(self) -> bool:
        """
        Asks whether to sign in to GitHub so a repository can be created there.

        Returns:
            bool: True when the user chose to sign in.
        """

        return self.ask_signin("github.signin_for_repo_hint")

    def ask_signin(self, hint_key: str) -> bool:
        """
        Asks whether to sign in to GitHub for something that needs it.

        Args:
            hint_key: Translation key saying what the sign-in is needed for.

        Returns:
            bool: True when the user chose to sign in.
        """

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(i18n.t("github.no_token"))
        box.setText(i18n.t("github.no_token"))
        box.setInformativeText(i18n.t(hint_key))
        sign_in = box.addButton(i18n.t("signin.menu"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(i18n.t("action.cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(sign_in)
        box.exec()
        return box.clickedButton() is sign_in

    def _prompt_new_repository(self, outcome: object) -> None:
        """
        Shows the creation dialog once the organisation list is known.

        Args:
            outcome: The organisations result.

        Returns:
            None
        """

        organizations: list[str] = []
        if not isinstance(outcome, Exception) and getattr(outcome, "ok", False):
            organizations = list(outcome.payload or [])

        dialog = CreateRepositoryDialog(organizations, self)
        if dialog.exec() != CreateRepositoryDialog.DialogCode.Accepted:
            return
        draft = dialog.draft()
        self._github_runner.submit(
            lambda: self._github.create_repository(
                draft.name,
                description=draft.description,
                private=draft.private,
                organization=draft.organization,
                auto_init=draft.auto_init,
                gitignore_template=draft.gitignore_template,
                license_template=draft.license_template,
            ),
            lambda result: self._on_repository_created(draft.clone_after, result),
        )

    def _on_repository_created(self, clone_after: bool, outcome: object) -> None:
        """
        Reports the new repository and opens the clone dialog for it.

        Args:
            clone_after: Whether the user asked to clone it straight away.
            outcome: What the creation returned.

        Returns:
            None
        """

        if isinstance(outcome, Exception) or not getattr(outcome, "ok", False):
            detail = getattr(outcome, "detail", "") or str(outcome)
            box = QMessageBox(self)
            box.setWindowTitle(i18n.t("error.title"))
            box.setText(i18n.t("github.repo_create_failed"))
            if detail:
                box.setInformativeText(detail)
            box.setIcon(QMessageBox.Icon.Warning)
            box.exec()
            return

        repository = outcome.payload
        self.statusBar().showMessage(
            i18n.t("github.repo_created", repo=repository.full_name), 6000
        )
        if not clone_after:
            return
        # The clone dialog owns destination validation and the clone itself, so
        # the address is handed to it rather than the clone being repeated here.
        self._open_clone_dialog(repository.clone_url)

    def _on_remote_repo_deleted(self, full_name: str) -> None:
        """
        Offers to forget the local copy after the server copy was deleted.

        Args:
            full_name: ``owner/name`` of the deleted repository.

        Returns:
            None
        """

        entry = self._entry
        if entry is None:
            return
        if not self._confirm(
            i18n.t("github.repo_deleted", repo=full_name),
            i18n.t("github.repo_forget_question", name=entry.name),
            i18n.t("action.remove"),
            destructive=False,
        ):
            return
        self._prompt_remove_repo(entry.key)

    # ------------------------------------------------------------------- desktop

    def _open_repo_file(self, path: str) -> None:
        """
        Opens a file with the system's default program.

        Args:
            path: Repository-relative path.

        Returns:
            None
        """

        entry = self._entry
        if entry is None or not path:
            return
        outcome = open_with.open_repo_file(entry.path, path)
        self._report_open(outcome)

    def _reveal_repo_file(self, path: str) -> None:
        """
        Opens the file manager with a file selected.

        Args:
            path: Repository-relative path.

        Returns:
            None
        """

        entry = self._entry
        if entry is None or not path:
            return
        self._report_open(open_with.reveal_repo_file(entry.path, path))

    def _open_current_folder(self) -> None:
        """
        Opens the current repository's folder.

        Returns:
            None
        """

        if self._entry is not None:
            self._report_open(open_with.open_path(self._entry.path))

    def _open_folder_of(self, key: str) -> None:
        """
        Opens a repository's folder.

        Args:
            key: Registry key.

        Returns:
            None
        """

        entry = self._find(key)
        if entry is not None:
            self._report_open(open_with.open_path(entry.path))

    def _open_current_remote(self) -> None:
        """
        Opens the current repository's web page.

        Returns:
            None
        """

        if self._entry is not None:
            self._open_remote_of(self._entry.key)

    def _open_remote_of(self, key: str) -> None:
        """
        Opens a repository's web page.

        Args:
            key: Registry key.

        Returns:
            None
        """

        entry = self._find(key)
        if entry is None:
            return
        remote = entry.remote_url or remote_mod.remote_fetch_url(entry.path)
        url = open_with.web_url_for_remote(remote)
        if not url:
            self._show_notice("sync.no_remote", "sync.no_remote_hint", "info")
            return
        self._open_url(url)

    def _open_url(self, url: str) -> None:
        """
        Opens a web address in the browser.

        Args:
            url: Address to open.

        Returns:
            None
        """

        self._report_open(open_with.open_url(url))

    def _report_open(self, outcome: str) -> None:
        """
        Puts a message in the status bar when opening something failed.

        Args:
            outcome: One of the ``open_with.OPEN_*`` constants.

        Returns:
            None
        """

        if outcome == open_with.OPEN_OK:
            return
        self.statusBar().showMessage(i18n.t("error.title"), 4000)

    # ------------------------------------------------------------------ settings

    def _refresh_account_menu(self) -> None:
        """
        Matches the account menu to who is signed in.

        Returns:
            None
        """

        signed_in = bool(token_store.load())
        self._signin_action.setText(
            i18n.t("signin.menu_change" if signed_in else "signin.menu")
        )
        self._signout_action.setEnabled(signed_in)
        if not signed_in:
            self._account_label.setText(i18n.t("signin.state_out"))
            return
        name = self._viewer_login
        self._account_label.setText(
            i18n.t("signin.state_in", login=name) if name else i18n.t("signin.state_in_unknown")
        )

    def _open_signin(self) -> bool:
        """
        Opens the sign-in dialog and adopts the result.

        Returns:
            bool: True when the user is signed in afterwards.
        """

        dialog = SignInDialog(self)
        if dialog.exec() != SignInDialog.DialogCode.Accepted:
            self._refresh_account_menu()
            return False

        self._viewer_login = dialog.login
        # Signing in is only useful if the panel comes on with it. Somebody who
        # just proved who they are did not mean to leave GitHub switched off.
        self._settings.github_enabled = True
        save_settings(self._settings)
        self._github.set_token(token_store.load())
        self._refresh_account_menu()
        self._reload_github()
        self.statusBar().showMessage(i18n.t("signin.done", login=dialog.login), 6000)
        return True

    def _sign_out(self) -> None:
        """
        Forgets the stored token.

        Returns:
            None
        """

        if self._settings.confirm_destructive:
            answer = QMessageBox.question(
                self,
                i18n.t("signin.out_title"),
                i18n.t("signin.out_prompt"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        token_store.delete()
        self._viewer_login = ""
        self._github.set_token("")
        self._refresh_account_menu()
        self._reload_github()
        self.statusBar().showMessage(i18n.t("signin.out_done"), 6000)

    def _choose_theme(self, name: str) -> None:
        """
        Switches the appearance from the menu.

        Args:
            name: Theme to switch to.

        Returns:
            None
        """

        if name == self._settings.theme:
            return
        self._settings.theme = name
        save_settings(self._settings)
        self._apply_theme(name)

    def _apply_theme(self, name: str) -> None:
        """
        Repaints the whole window in a theme.

        Args:
            name: Theme to paint in.

        Returns:
            None
        """

        set_current_theme(name)
        instance = QApplication.instance()
        if instance is not None:
            instance.setStyleSheet(build_application_stylesheet(name))
        refresh_theme_aware(self)
        self._sidebar.refresh()
        self._reload_graph()
        self._reload_diff()
        action = self._theme_actions.get(name)
        if action is not None and not action.isChecked():
            action.setChecked(True)

    def _open_settings(self) -> None:
        """
        Opens the settings dialog and applies the result.

        Returns:
            None
        """

        dialog = SettingsDialog(self._settings, self)
        if dialog.exec() != SettingsDialog.DialogCode.Accepted:
            return
        previous_language = self._settings.language
        updated = dialog.result_settings()
        updated.last_repo = self._settings.last_repo
        self._settings = updated
        save_settings(self._settings)

        self._sidebar.set_sort_mode(self._settings.sort_mode)
        self._sidebar.set_sort_changes_first(self._settings.sort_changes_first)
        self._sidebar.set_attention_only_once(self._settings.attention_only_once)
        self._pull_requests.set_show_avatars(self._settings.show_avatars)
        self._github.set_token(token_store.load() if self._settings.github_enabled else "")
        self._viewer_login = ""
        self._configure_checks()
        self._offer_ai_draft()
        self._reload_github()

        if self._settings.language != previous_language:
            QMessageBox.information(
                self,
                i18n.t("settings.language_restart_title"),
                i18n.t("settings.language_restart_hint"),
            )

    def _show_about(self) -> None:
        """
        Shows the about box.

        Returns:
            None
        """

        colors = get_theme_colors()

        def link(url: str) -> str:
            # Shown without the scheme, because nobody reads "https://" aloud.
            # Coloured by hand: rich text takes its link colour from the palette,
            # which is Qt's default dark blue and all but invisible on a dark
            # theme.
            label = url.removeprefix("https://").removeprefix("http://")
            return (
                f'<a href="{html.escape(url)}" style="color:{colors.link};">'
                f"{html.escape(label)}</a>"
            )

        box = QMessageBox(self)
        # Wide enough that the author line stays one line. Narrower, and the
        # address breaks in the middle and runs into the line below it.
        # Only the text label, by the name Qt gives it; the icon is a label too.
        box.setStyleSheet("QLabel#qt_msgbox_label { min-width: 360px; }")
        box.setWindowTitle(i18n.t("menu.about"))
        box.setIcon(QMessageBox.Icon.Information)
        box.setTextFormat(Qt.TextFormat.RichText)
        # Rich text, so the two addresses are links a click opens in the browser
        # rather than text somebody has to copy out by hand.
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        box.setText(
            f"<b>{html.escape(APP_NAME)}</b><br>"
            f"{html.escape(i18n.t('about.version', version=APP_VERSION_LABEL))}"
            f"<br><br>{html.escape(APP_AUTHOR)}, {html.escape(APP_COMPANY)}, "
            f"{link(APP_COMPANY_URL)}<br>{link(APP_AUTHOR_GITHUB)}"
            f"<br><br>{html.escape(i18n.t('about.credits'))}"
        )
        box.exec()

    # ------------------------------------------------------------------- updates

    def _maybe_check_updates(self) -> None:
        """
        Shows an update that is still waiting, then checks again if that is due.

        Returns:
            None
        """

        if not self._settings.check_updates:
            return
        self._show_pending_update()
        if not updater.due(self._settings.update_check_hours, self._settings.update_checked_at):
            return
        self._start_update_check()

    def _show_pending_update(self) -> None:
        """
        Restores the notice for an update the last check already found.

        Without this, "not now" would silence Branchly until the next check is
        due — a restart would not bring the notice back, because the throttle says
        there is nothing to ask about.

        Returns:
            None
        """

        pending = self._settings.update_remote_commit
        if not pending:
            return
        local = updater.installed_revision()
        if not local or local.startswith(pending):
            # Already installed, or no longer comparable: nothing to announce.
            self._forget_pending_update()
            return
        # Deliberately not stored as the live result: clicking Install re-checks,
        # which both fetches the list of changes and confirms it is still pending.
        self._show_update_banner(
            updater.UpdateInfo(
                available=True,
                local=local,
                remote=pending,
                summary=self._settings.update_remote_summary,
            )
        )

    def _start_update_check(self) -> None:
        """
        Asks GitHub for the newest commit on a worker thread.

        Returns:
            None
        """

        if self._update_thread is not None:
            return
        thread, worker = build_update_thread(False, self)
        worker.checked.connect(self._on_update_checked)
        self._update_thread = thread
        self._update_worker = worker
        thread.start()

    def _stop_update_thread(self, wait_ms: int) -> None:
        """
        Stops the update check thread, or lets it finish on its own.

        A check that is still waiting for GitHub cannot be cancelled. Dropping
        its thread then would make Qt abort the process, so a thread that does
        not end in time is handed over to ``retire_thread``.

        Args:
            wait_ms: How long to wait for the thread to end.

        Returns:
            None
        """

        thread = self._update_thread
        worker = self._update_worker
        self._update_thread = None
        self._update_worker = None
        if thread is None:
            return
        thread.quit()
        if not thread.wait(wait_ms):
            retire_thread(thread, worker)

    def _on_update_checked(self, info: updater.UpdateInfo) -> None:
        """
        Announces a new version, and says nothing at all otherwise.

        A failed check stays silent on purpose: the startup check runs whether or
        not there is a network, and a dialog about that would be noise.

        Args:
            info: What the check found.

        Returns:
            None
        """

        self._stop_update_thread(5000)

        if not info.known:
            return
        self._update_info = info
        self._remember_update_check(info)
        if info.available:
            self._show_update_banner(info)

    def _remember_update_check(self, info: updater.UpdateInfo) -> None:
        """
        Stores when the last successful check happened and what it found.

        Args:
            info: The result of a check that produced a usable answer.

        Returns:
            None
        """

        self._settings.update_checked_at = time.time()
        self._settings.update_remote_commit = info.remote if info.available else ""
        self._settings.update_remote_summary = info.summary if info.available else ""
        save_settings(self._settings)

    def _forget_pending_update(self) -> None:
        """
        Drops a remembered update, without touching the check throttle.

        Returns:
            None
        """

        if not self._settings.update_remote_commit and not self._settings.update_remote_summary:
            return
        self._settings.update_remote_commit = ""
        self._settings.update_remote_summary = ""
        save_settings(self._settings)

    def _show_update_banner(self, info: updater.UpdateInfo) -> None:
        """
        Puts the "there is a new version" strip above the panels.

        Args:
            info: The check result to announce.

        Returns:
            None
        """

        self._update_banner.set_message(
            i18n.t("update.available"), describe_update(info), "success"
        )
        self._update_banner.clear_actions()
        self._update_banner.add_action(
            i18n.t("update.install"),
            ACTION_UPDATE_INSTALL,
            primary=True,
            tip=i18n.t("tip.update_install"),
        )
        self._update_banner.add_action(
            i18n.t("update.later"), ACTION_UPDATE_LATER, tip=i18n.t("tip.update_later")
        )
        self._update_banner.setVisible(True)

    def _on_update_banner_action(self, action_id: str) -> None:
        """
        Handles a click on the update strip.

        Args:
            action_id: Identifier of the button.

        Returns:
            None
        """

        if action_id == ACTION_UPDATE_LATER:
            self._update_banner.setVisible(False)
            return
        if action_id == ACTION_UPDATE_INSTALL:
            self._show_update_dialog(self._update_info)

    def _open_update_dialog(self) -> None:
        """
        Opens the update dialog from the menu, always with a fresh check.

        Returns:
            None
        """

        self._show_update_dialog(None)

    def _show_update_dialog(self, info: updater.UpdateInfo | None) -> None:
        """
        Runs the update dialog and acts on what the user decided there.

        Args:
            info: A check result to show straight away, or None to check now.

        Returns:
            None
        """

        dialog = UpdateDialog(info, self)
        dialog.exec()

        result = dialog.info
        if result is not None:
            self._update_info = result
            if result.known:
                self._remember_update_check(result)
            if result.known and result.available and not dialog.restart_wanted:
                self._show_update_banner(result)
            else:
                self._update_banner.setVisible(False)

        if dialog.restart_wanted:
            # The new version is on disk, so nothing is pending any more; leaving
            # the note behind would announce the update the user just installed.
            self._forget_pending_update()
            self._restart_after_update = True
            self.close()

    def wants_restart(self) -> bool:
        """
        Reports whether the entry point should start Branchly again after closing.

        Returns:
            bool: True when an update was installed and asked for a restart.
        """

        return self._restart_after_update

    # -------------------------------------------------------------------- shared

    def _confirm(self, title: str, message: str, accept_label: str, destructive: bool = False) -> bool:
        """
        Asks a yes/no question, or skips it when the user turned that off.

        Args:
            title: Dialog title.
            message: The question, saying what would happen.
            accept_label: Label for the confirming button.
            destructive: Whether the action loses work irrecoverably.

        Returns:
            bool: True when the user agreed.
        """

        if not self._settings.confirm_destructive and not destructive:
            return True
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setText(title)
        box.setInformativeText(message)
        box.setIcon(QMessageBox.Icon.Warning if destructive else QMessageBox.Icon.Question)
        accept = box.addButton(accept_label, QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(i18n.t("action.cancel"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is accept

    def _credentials(self, entry: RepoEntry) -> dict[str, str]:
        """
        Builds the login git should use for one project.

        Not gated on the GitHub panel being switched on. That switch is about
        issues, pull requests and avatars, and somebody who turned it off but
        left a token in the keychain still expects Send to work. The token is
        only ever offered for a GitHub address the user asked Branchly to talk
        to.

        Args:
            entry: Project the operation is for.

        Returns:
            dict[str, str]: Environment for the git call, empty when Branchly has
                nothing that applies and git's own helper should be left to it.
        """

        return git_credentials.for_repository(entry.path)

    def _report_sync(self, result: GitResult, entry: RepoEntry) -> None:
        """
        Reports a failed server operation, with advice that fits the project.

        "Check your saved credentials" is the wrong thing to tell someone whose
        project is on GitHub and who has no token stored: there is nothing to
        check, there is something to add. So that case gets its own wording and
        a pointer to where the token goes.

        Args:
            result: The failed result.
            entry: Project the operation was for.

        Returns:
            None
        """

        if result.error_key() == "sync.auth_failed":
            # Two different pieces of advice. Somebody with a GitHub project and
            # no token has nothing to check, they have something to add.
            detail = (
                "sync.auth_needs_token"
                if git_credentials.wants_token(entry.path)
                else "sync.auth_failed_hint"
            )
            self._show_notice("sync.auth_failed", detail, "danger")
            return
        self._report(result)

    def _report(self, result: GitResult, fallback_title: str = "error.title") -> None:
        """
        Shows a git failure in words the user can act on.

        Args:
            result: The failed result.
            fallback_title: Translation key for the title when nothing better fits.

        Returns:
            None
        """

        key = result.error_key()
        title = i18n.t(key) if key else i18n.t(fallback_title)
        detail = result.message.strip()
        box = QMessageBox(self)
        box.setWindowTitle(i18n.t("error.title"))
        box.setText(title)
        # A refused argument is the one failure the user cannot act on without
        # being told what Branchly objected to.
        if key == "error.unsafe_argument":
            box.setInformativeText(i18n.t("error.unsafe_argument_hint", value=detail or "?"))
        if detail:
            box.setDetailedText(detail)
        box.setIcon(QMessageBox.Icon.Warning)
        box.exec()

    def _save_registry(self) -> None:
        """
        Writes the registry to disk.

        Returns:
            None
        """

        self._registry.save()

    # ----------------------------------------------------------------- lifecycle

    def _restore_geometry(self) -> None:
        """
        Puts the window back where it was.

        Returns:
            None
        """

        if self._settings.window_geometry:
            try:
                self.restoreGeometry(QByteArray.fromHex(self._settings.window_geometry.encode("ascii")))
            except (ValueError, UnicodeEncodeError):
                pass
        if self._settings.window_state:
            try:
                self.restoreState(QByteArray.fromHex(self._settings.window_state.encode("ascii")))
            except (ValueError, UnicodeEncodeError):
                pass

    def collect_settings(self) -> AppSettings:
        """
        Returns the settings as they should be saved.

        Args:
            None

        Returns:
            AppSettings: Current settings including window geometry.
        """

        self._persist_diff_options()
        self._settings.sort_mode = self._sidebar.sort_mode
        self._settings.sort_changes_first = self._sidebar.sort_changes_first
        self._settings.window_geometry = bytes(self.saveGeometry().toHex()).decode("ascii")
        self._settings.window_state = bytes(self.saveState().toHex()).decode("ascii")
        return self._settings

    def changeEvent(self, event) -> None:  # noqa: ANN001, N802 - Qt override
        """
        Refreshes when the window is given focus.

        Args:
            event: Change event.

        Returns:
            None
        """

        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self._refresh_on_focus()

    def showEvent(self, event) -> None:  # noqa: ANN001, N802 - Qt override
        """
        Offers the repository search the first time the window appears.

        The constructor is the wrong place for it: a window that was built but
        never shown has nobody in front of it to answer, which is exactly the
        situation in the tests and in the screenshot script.

        Args:
            event: Show event.

        Returns:
            None
        """

        super().showEvent(event)
        if self._discovery_offered_this_run:
            return
        self._discovery_offered_this_run = True
        # A moment later, so the window is painted before the dialog covers it.
        QTimer.singleShot(DISCOVERY_OFFER_DELAY_MS, self._maybe_offer_discovery)

    def closeEvent(self, event) -> None:  # noqa: ANN001, N802 - Qt override
        """
        Saves state and stops background work before closing.

        Args:
            event: Close event.

        Returns:
            None
        """

        self._closing = True
        self._switch_scan_timer.stop()
        self._pending_scan_key = None
        self._scheduler.stop()
        self._server_scheduler.stop()
        self._server_scans.cancel()
        self._auto_pulls.cancel()
        self._pull_requests.stop()
        self._github_runner.stop()
        self._stop_update_thread(2000)
        self._github.close()
        self._scans.wait(5000)
        self._server_scans.wait(15000)
        self._auto_pulls.wait(30000)
        self._tasks.shutdown(5000)
        self._save_registry()
        save_settings(self.collect_settings())
        super().closeEvent(event)
