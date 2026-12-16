"""
The changes panel: which files changed, and the box that commits them.

Files carry a tick box rather than a separate "stage" step, because "pick the
files that belong together, then save them" is the mental model this program is
built around. Staging still happens underneath — the tick boxes are turned into
``git add`` calls right before the commit.
"""

from __future__ import annotations

import html
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

import i18n
from config.theme import get_theme_colors
from gitops import ignore as ignore_mod
from gitops.commit import CommitDraft
from gitops.status import CHANGE_UNTRACKED, RepositoryState
from ui.widgets import EmptyState, InlineMessage, SectionHeader, token_color

# Which wording the ignore submenu uses for each kind of offer.
# How much room the marker gets at the right edge, and how far it sits from
# the edge itself.
GLYPH_WIDTH = 22
GLYPH_MARGIN = 8

_IGNORE_LABEL_KEYS = {
    ignore_mod.KIND_FILE: "ignore.this_file",
    ignore_mod.KIND_EXTENSION: "ignore.this_extension",
    ignore_mod.KIND_FOLDER: "ignore.this_folder",
}

_ROLE_PATH = int(Qt.ItemDataRole.UserRole)
_ROLE_UNTRACKED = int(Qt.ItemDataRole.UserRole) + 1
_ROLE_CONFLICTED = int(Qt.ItemDataRole.UserRole) + 2
_ROLE_GLYPH = int(Qt.ItemDataRole.UserRole) + 3
_ROLE_GLYPH_TOKEN = int(Qt.ItemDataRole.UserRole) + 4
_ROLE_PARTIAL = int(Qt.ItemDataRole.UserRole) + 5


class StatusGlyphDelegate(QStyledItemDelegate):
    """
    Draws the change marker at the right edge of a row.

    A delegate rather than a widget per row, because the rows carry a tick box
    and the view draws that itself: replacing the row with a widget would mean
    rebuilding the tick box by hand. The delegate keeps everything the view does
    and only adds the marker.

    The text is given a narrower rectangle first, so a long path is elided before
    it reaches the marker instead of running underneath it.
    """

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        """
        Draws one row.

        Args:
            painter: Painter to draw with.
            option: Style options, including the row rectangle.
            index: Model index of the row.

        Returns:
            None
        """

        glyph = index.data(_ROLE_GLYPH)
        if not isinstance(glyph, str) or not glyph:
            super().paint(painter, option, index)
            return

        narrowed = QStyleOptionViewItem(option)
        narrowed.rect = option.rect.adjusted(0, 0, -GLYPH_WIDTH, 0)
        super().paint(painter, narrowed, index)

        token = index.data(_ROLE_GLYPH_TOKEN)
        painter.save()
        painter.setPen(QColor(token_color(token if isinstance(token, str) else "info")))
        font = QFont(option.font)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(
            option.rect.adjusted(0, 0, -GLYPH_MARGIN, 0),
            int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
            glyph,
        )
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:  # noqa: N802
        """
        Reserves room for the marker.

        Args:
            option: Style options.
            index: Model index of the row.

        Returns:
            QSize: The size the row wants.
        """

        size = super().sizeHint(option, index)
        return QSize(size.width() + GLYPH_WIDTH, size.height())


# What the menu on empty space can ask the window to do. The project as a whole,
# because a click that lands on no file is about none of them.
ACTION_EDIT_GITIGNORE = "edit_gitignore"
ACTION_OPEN_FOLDER = "open_folder"
ACTION_REFRESH = "refresh"
ACTION_REVERT_ALL = "revert_all"


class SelectAllBox(QCheckBox):
    """
    The one tick that stands for all of them.

    Three states rather than two, because a list where some files are ticked and
    some are not is a third thing and has to look like one. Qt draws all three
    and the theme colours them, which is also what makes this match the ticks on
    the files below it: the same control means the same thing.

    Qt's own tristate box cycles unchecked, partly, checked as you click, which
    is wrong here. Partly checked is something the file list produces, never
    something anybody asks for. So a click means "all of it" unless everything
    is already in, and then it means "none of it".
    """

    def nextCheckState(self) -> None:  # noqa: N802 - Qt override
        """
        Decides what a click does.

        Returns:
            None
        """

        everything = self.checkState() == Qt.CheckState.Checked
        self.setCheckState(Qt.CheckState.Unchecked if everything else Qt.CheckState.Checked)


def _changed_at(root: Path | None, relative: str) -> str:
    """
    Says when a file in the project was last written.

    For a new file that is when it was made, for a changed one when it was last
    edited, which is the time somebody looking at the list wants. A file that is
    gone, as a deletion is, has none.

    Args:
        root: The project's folder, None when it is not known.
        relative: The file's path inside it.

    Returns:
        str: Date and time, empty when they cannot be established.
    """

    if root is None:
        return ""
    try:
        stamp = (Path(root) / relative).lstat().st_mtime
        return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return ""


class ChangesPanel(QWidget):
    """
    Lists changed files and collects a commit.

    Attributes:
        file_selected: Emitted with ``(path, untracked)`` when a row is picked.
        commit_requested: Emitted with ``(draft, paths)``.
        discard_requested: Emitted with the paths to throw away.
        open_file_requested: Emitted with a path.
        reveal_file_requested: Emitted with a path.
        resolve_requested: Emitted when the user wants the conflict assistant.
        selection_changed: Emitted when the ticked set changed.
        partial_cleared: Emitted with a path whose per-block selection was
            dropped because its tick box was clicked.
    """

    file_selected = Signal(str, bool)
    commit_requested = Signal(object, list)
    commit_and_push_requested = Signal(object, list)
    push_requested = Signal()
    discard_requested = Signal(list)
    open_file_requested = Signal(str)
    reveal_file_requested = Signal(str)
    resolve_requested = Signal()
    ai_discard_requested = Signal()
    selection_changed = Signal()
    partial_cleared = Signal(str)
    ignore_requested = Signal(str)
    project_action_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        """
        Args:
            parent: Parent widget.
        """

        super().__init__(parent)
        self._state: RepositoryState | None = None
        self._branch = ""
        self._has_remote = False
        # What is going on in this project, as a translation key, and the hourglass
        # to show with it. Empty when nothing is.
        self._busy_label = ""
        self._busy_glyph = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._header = SectionHeader(i18n.t("changes.title"), self)
        # One tick instead of the two buttons there used to be. It carries the
        # count as its own label, which makes the whole line a click target and
        # saves the reader looking in two places for one fact.
        self._select_all = SelectAllBox("", self._header)
        self._select_all.setTristate(True)
        self._select_all.setToolTip(i18n.t("tip.select_all"))
        self._select_all.clicked.connect(self._on_select_all_clicked)
        self._header.add_widget(self._select_all)
        layout.addWidget(self._header)

        self._conflict_notice = InlineMessage(
            i18n.t("conflict.intro_title"), i18n.t("conflict.intro_hint"), "warning", self
        )
        self._conflict_notice.add_action(
            i18n.t("conflict.intro_start"), "resolve", primary=True, tip=i18n.t("tip.resolve")
        )
        self._conflict_notice.action_clicked.connect(lambda _id: self.resolve_requested.emit())
        self._conflict_notice.setVisible(False)
        notice_holder = QWidget(self)
        notice_layout = QVBoxLayout(notice_holder)
        notice_layout.setContentsMargins(10, 10, 10, 0)
        notice_layout.addWidget(self._conflict_notice)
        layout.addWidget(notice_holder)
        self._notice_holder = notice_holder
        self._notice_holder.setVisible(False)

        self._stack = QStackedWidget(self)
        self._empty = EmptyState(i18n.t("changes.none_title"), i18n.t("changes.none_hint"), self)
        # A clean project is exactly when the list is not there to right-click,
        # and editing .gitignore is a thing one does in a clean project.
        self._empty.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._empty.customContextMenuRequested.connect(self._show_empty_menu)
        self._stack.addWidget(self._empty)

        self._list = QListWidget(self)
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.customContextMenuRequested.connect(self._show_context_menu)
        # Several rows at once, because throwing away one change at a time is
        # exactly the job nobody wants to do twenty times. The tick boxes stay
        # what they are: selection is "which rows am I acting on now", ticking is
        # "what goes into the commit".
        self._list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self._list.setItemDelegate(StatusGlyphDelegate(self._list))
        # A long path loses its middle rather than its file name.
        self._list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        # Paths the user unticked. Kept here rather than read back off the list,
        # so a file that vanishes from the working tree and comes back later is
        # still unticked.
        self._deselected: set[str] = set()
        # Files the user took single blocks out of, mapped to whether anything of
        # them is still going in. A file with nothing left reads as unticked, one
        # with some blocks left as half ticked.
        self._partial: dict[str, bool] = {}
        self._list.currentItemChanged.connect(self._on_current_changed)
        self._list.itemChanged.connect(self._on_item_changed)
        self._stack.addWidget(self._list)

        layout.addWidget(self._stack, 1)
        layout.addWidget(self._build_commit_box())
        self._stack.setCurrentWidget(self._empty)

    def _build_commit_box(self) -> QWidget:
        """
        Builds the summary, description and commit button.

        Returns:
            QWidget: The commit box.
        """

        holder = QWidget(self)
        holder.setObjectName("PanelHeader")
        column = QVBoxLayout(holder)
        column.setContentsMargins(10, 10, 10, 10)
        column.setSpacing(6)

        self._hint = QLabel(i18n.t("changes.stage_hint"), holder)
        self._hint.setObjectName("Muted")
        self._hint.setWordWrap(True)
        column.addWidget(self._hint)

        # Says where a message that appeared by itself came from.
        self._ai_hint = InlineMessage("", "", "info", holder, inline=True)
        self._ai_hint.add_action(
            i18n.t("ai.discard"), "discard", tip=i18n.t("ai.discard_tip")
        )
        self._ai_hint.action_clicked.connect(lambda _id: self.ai_discard_requested.emit())
        self._ai_hint.setVisible(False)
        column.addWidget(self._ai_hint)

        self._summary = QLineEdit(holder)
        self._summary.setToolTip(i18n.t("tip.commit_summary"))
        self._summary.setPlaceholderText(i18n.t("changes.summary_placeholder"))
        self._summary.textChanged.connect(lambda _text: self._update_commit_button())
        self._summary.returnPressed.connect(self._emit_commit)
        column.addWidget(self._summary)

        self._description = QPlainTextEdit(holder)
        self._description.setToolTip(i18n.t("tip.commit_description"))
        self._description.setPlaceholderText(i18n.t("changes.description_placeholder"))
        self._description.setFixedHeight(64)
        column.addWidget(self._description)

        self._amend = QCheckBox(i18n.t("changes.amend"), holder)
        self._amend.setToolTip(i18n.t("tip.amend"))
        column.addWidget(self._amend)

        column.addWidget(self._build_commit_chain(holder))

        self._commit_box = holder
        return holder

    def _build_commit_chain(self, parent: QWidget) -> QWidget:
        """
        Builds the two steps of handing work over, and the shortcut for both.

        Saving and uploading are two steps, and most of the time both are wanted.
        So the steps stand side by side with an arrow between them, numbered and
        labelled with where the work ends up, and the button that does both spans
        them underneath, as the main action. Somebody who has never seen the
        panel reads the order off it without an explanation.

        Args:
            parent: Widget the chain lives in.

        Returns:
            QWidget: The chain.
        """

        holder = QWidget(parent)
        holder.setObjectName("CommitChain")
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 2, 0, 0)
        column.setSpacing(4)

        steps = QHBoxLayout()
        steps.setSpacing(6)
        self._commit_button = QPushButton("", holder)
        self._commit_button.clicked.connect(self._emit_commit)
        self._push_button = QPushButton("", holder)
        self._push_button.clicked.connect(self._emit_push)
        steps.addLayout(self._chain_step(holder, i18n.t("changes.step_local"), self._commit_button), 1)
        arrow = QLabel("- - \u203a", holder)
        arrow.setObjectName("ChainArrow")
        arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
        steps.addWidget(arrow, 0, Qt.AlignmentFlag.AlignBottom)
        steps.addLayout(self._chain_step(holder, i18n.t("changes.step_server"), self._push_button), 1)
        column.addLayout(steps)

        brace = QLabel(i18n.t("changes.step_both"), holder)
        brace.setObjectName("ChainCaption")
        brace.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(brace)

        self._both_button = QPushButton("", holder)
        self._both_button.setObjectName("Primary")
        self._both_button.clicked.connect(self._emit_commit_and_push)
        column.addWidget(self._both_button)
        return holder

    @staticmethod
    def _chain_step(parent: QWidget, caption: str, button: QPushButton) -> QVBoxLayout:
        """
        Puts a step's caption above its button.

        Args:
            parent: Widget the step lives in.
            caption: The step's number and where its work ends up.
            button: The step's button.

        Returns:
            QVBoxLayout: The step.
        """

        step = QVBoxLayout()
        step.setSpacing(3)
        label = QLabel(caption, parent)
        label.setObjectName("ChainCaption")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        step.addWidget(label)
        step.addWidget(button)
        return step

    def set_remote(self, has_remote: bool) -> None:
        """
        Says whether the project has a server to upload to.

        Args:
            has_remote: True when a remote is configured.

        Returns:
            None
        """

        self._has_remote = has_remote
        self._update_commit_button()

    # ------------------------------------------------------------------ filling

    def set_state(
        self,
        state: RepositoryState | None,
        branch: str = "",
        deselected: set[str] | None = None,
        root: Path | None = None,
    ) -> None:
        """
        Rebuilds the list from a repository state.

        Args:
            state: Freshly read state, or None to clear the panel.
            branch: Branch name for the commit button label.
            deselected: Paths the user unticked earlier, remembered across
                restarts. Passing None keeps whatever is ticked right now, which
                is what a plain refresh wants; passing a set is what switching to
                a repository does.
            root: The project's folder, so a file's tooltip can say when it was
                last changed. Without it the tooltip has only its first line.

        Returns:
            None
        """

        self._state = state
        self._branch = branch or (state.display_branch if state else "")

        if deselected is not None:
            self._deselected = set(deselected)
        previously_current = self.current_path()

        self._list.blockSignals(True)
        self._list.clear()

        if state is None or state.is_clean:
            self._list.blockSignals(False)
            self._stack.setCurrentWidget(self._empty)
            self._notice_holder.setVisible(False)
            self._conflict_notice.setVisible(False)
            self._commit_box.setVisible(state is not None)
            self._update_commit_button()
            self._update_selected_label()
            return

        colors = get_theme_colors()
        for change in state.files:
            item = QListWidgetItem(self._list)
            item.setData(_ROLE_PATH, change.path)
            item.setData(_ROLE_UNTRACKED, change.kind == CHANGE_UNTRACKED)
            item.setData(_ROLE_CONFLICTED, change.conflicted)
            item.setText(f"{change.display_path}")
            item.setData(_ROLE_GLYPH, change.glyph)
            item.setData(_ROLE_GLYPH_TOKEN, change.color_token)
            tooltip = f"{i18n.t(change.label_key)} · {change.path}"
            changed_at = _changed_at(root, change.path)
            if changed_at:
                tooltip += "\n" + i18n.t("changes.file_changed_at", time=changed_at)
            item.setToolTip(tooltip)
            item.setForeground(QBrush(QColor(getattr(colors, change.color_token, colors.text))))
            if change.conflicted:
                # A conflicted file cannot be committed until it is resolved, so
                # it must not be tickable.
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                font = QFont(self._list.font())
                font.setBold(True)
                item.setFont(font)
            else:
                item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsUserCheckable
                )
                # Everything is ticked unless the user said otherwise, and what
                # they said survives a refresh and a restart alike.
                keep = change.path not in self._deselected
                item.setCheckState(self._state_for(change.path, keep))
                item.setData(_ROLE_PARTIAL, change.path in self._partial)
        self._list.blockSignals(False)

        self._stack.setCurrentWidget(self._list)
        self._commit_box.setVisible(True)

        has_conflicts = state.has_conflicts
        self._notice_holder.setVisible(has_conflicts)
        self._conflict_notice.setVisible(has_conflicts)

        self._restore_current(previously_current)
        self._update_selected_label()
        self._update_commit_button()

    def _restore_current(self, path: str) -> None:
        """
        Re-selects a row after a rebuild.

        Args:
            path: Path that was selected before.

        Returns:
            None
        """

        target = path
        for index in range(self._list.count()):
            item = self._list.item(index)
            if item is not None and item.data(_ROLE_PATH) == target:
                self._list.setCurrentItem(item)
                return
        if self._list.count():
            self._list.setCurrentRow(0)

    # ------------------------------------------------------------------ queries

    def current_path(self) -> str:
        """
        Returns the selected file path.

        Returns:
            str: Path, empty when nothing is selected.
        """

        item = self._list.currentItem()
        if item is None:
            return ""
        value = item.data(_ROLE_PATH)
        return value if isinstance(value, str) else ""

    def _state_for(self, path: str, keep: bool) -> Qt.CheckState:
        """
        Works out how a file's tick should look.

        Args:
            path: The file.
            keep: Whether the file itself is ticked.

        Returns:
            Qt.CheckState: Checked, unchecked, or half ticked when only part of
                the file is going into the commit.
        """

        if not keep:
            return Qt.CheckState.Unchecked
        if path not in self._partial:
            return Qt.CheckState.Checked
        return (
            Qt.CheckState.PartiallyChecked
            if self._partial[path]
            else Qt.CheckState.Unchecked
        )

    def set_partial(self, partial: dict[str, bool]) -> None:
        """
        Marks files that only go into the commit in part.

        Args:
            partial: Path mapped to whether anything of it is still going in.

        Returns:
            None
        """

        self._partial = dict(partial)
        self._list.blockSignals(True)
        for index in range(self._list.count()):
            item = self._list.item(index)
            path = item.data(_ROLE_PATH)
            if not item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                continue
            keep = path not in self._deselected
            item.setCheckState(self._state_for(path, keep))
            item.setData(_ROLE_PARTIAL, path in self._partial)
        self._list.blockSignals(False)
        self._update_selected_label()

    def selected_paths(self) -> list[str]:
        """
        Returns the rows that are highlighted right now.

        Different from ``checked_paths``: a tick says what goes into the next
        commit, a selection says which rows the next command acts on. Mixing the
        two would mean right-clicking a file could throw away twenty others.

        Returns:
            list[str]: Paths of the selected rows, in list order.
        """

        found: list[str] = []
        for item in self._list.selectedItems():
            value = item.data(_ROLE_PATH)
            if isinstance(value, str) and value:
                found.append(value)
        return found

    def checked_paths(self) -> list[str]:
        """
        Returns the ticked file paths.

        Returns:
            list[str]: Paths the user wants to commit.
        """

        found: list[str] = []
        for index in range(self._list.count()):
            item = self._list.item(index)
            if item is None:
                continue
            if not (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                continue
            # Half ticked counts as in: the file is part of the commit, just not
            # all of it. Leaving it out here would silently drop the blocks the
            # user did pick.
            if item.checkState() != Qt.CheckState.Unchecked:
                value = item.data(_ROLE_PATH)
                if isinstance(value, str):
                    found.append(value)
        return found

    def commit_draft(self) -> CommitDraft:
        """
        Builds a draft from the commit box.

        Returns:
            CommitDraft: What the user typed.
        """

        return CommitDraft(
            summary=self._summary.text(),
            description=self._description.toPlainText(),
            amend=self._amend.isChecked(),
        )

    def set_draft(self, draft: CommitDraft) -> None:
        """
        Fills the commit box, for pre-loading a message to amend.

        Args:
            draft: Draft to show.

        Returns:
            None
        """

        self._summary.setText(draft.summary)
        self._description.setPlainText(draft.description)
        self._amend.setChecked(draft.amend)
        self._update_commit_button()

    def show_ai_hint(self, author: str, created: float) -> None:
        """
        Says that the message in the box was suggested by a tool.

        Args:
            author: Name of the tool, empty when it gave none.
            created: When it was suggested.

        Returns:
            None
        """

        name = author or i18n.t("ai.unnamed")
        when = time.strftime("%H:%M", time.localtime(created)) if created else ""
        # The name comes from outside, so it must not be read as markup.
        self._ai_hint.set_message(i18n.t("ai.suggested", name=html.escape(name), time=when))
        # A title longer than the field is read from its start.
        self._summary.setCursorPosition(0)
        self._ai_hint.setVisible(True)

    def hide_ai_hint(self) -> None:
        """
        Removes the line about a suggested message.

        Returns:
            None
        """

        self._ai_hint.setVisible(False)

    def clear_draft(self) -> None:
        """
        Empties the commit box after a successful commit.

        Returns:
            None
        """

        self._summary.clear()
        self._description.clear()
        self._amend.setChecked(False)
        self._update_commit_button()

    # ------------------------------------------------------------------- events

    def _on_select_all_clicked(self) -> None:
        """
        Applies what the header tick was just set to.

        Returns:
            None
        """

        wanted = self._select_all.checkState() == Qt.CheckState.Checked
        if wanted:
            # "All of it" means all of it: a file that was only partly in goes in
            # whole, or the tick would claim something the commit does not do.
            for path in list(self._partial):
                self.partial_cleared.emit(path)
            self._partial.clear()
        self._set_all_checked(wanted)

    def _set_all_checked(self, checked: bool) -> None:
        """
        Ticks or unticks every tickable row.

        Args:
            checked: Target state.

        Returns:
            None
        """

        self._list.blockSignals(True)
        for index in range(self._list.count()):
            item = self._list.item(index)
            if item is None or not (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                continue
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self._list.blockSignals(False)
        self._remember_ticks()
        self._update_selected_label()
        self._update_commit_button()
        self.selection_changed.emit()

    def deselected_paths(self) -> set[str]:
        """
        Returns the paths the user unticked.

        Returns:
            set[str]: Repository-relative paths, including ones not currently in
                the working tree, so a deselection outlives a temporary absence.
        """

        return set(self._deselected)

    def forget_selection(self, paths: list[str]) -> None:
        """
        Drops paths from the remembered deselection.

        Args:
            paths: Repository-relative paths to forget.

        Returns:
            None
        """

        self._deselected.difference_update(paths)

    def _remember_ticks(self) -> None:
        """
        Copies the current tick marks into the remembered set.

        Only the rows on screen are touched: a path that is not listed right now
        keeps whatever was remembered about it.

        Returns:
            None
        """

        for index in range(self._list.count()):
            item = self._list.item(index)
            path = item.data(_ROLE_PATH)
            if not isinstance(path, str) or not path:
                continue
            if not (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                continue
            if item.checkState() != Qt.CheckState.Unchecked:
                self._deselected.discard(path)
            else:
                self._deselected.add(path)

    def _on_item_changed(self, item: QListWidgetItem) -> None:
        """
        Reacts to a tick box being toggled.

        Clicking a half ticked box means "all of it" or "none of it", so the
        block selection behind it is dropped. Leaving it in place would produce a
        box that says one thing and a commit that does another.

        Args:
            item: The changed item.

        Returns:
            None
        """

        path = item.data(_ROLE_PATH) if item is not None else None
        if isinstance(path, str) and item.data(_ROLE_PARTIAL):
            item.setData(_ROLE_PARTIAL, False)
            self._partial.pop(path, None)
            self.partial_cleared.emit(path)

        self._remember_ticks()
        self._update_selected_label()
        self._update_commit_button()
        self.selection_changed.emit()

    def _on_current_changed(
        self, current: QListWidgetItem | None, _previous: QListWidgetItem | None
    ) -> None:
        """
        Announces the newly selected file.

        Args:
            current: Newly current item.
            _previous: Previously current item.

        Returns:
            None
        """

        if current is None:
            return
        path = current.data(_ROLE_PATH)
        untracked = bool(current.data(_ROLE_UNTRACKED))
        if isinstance(path, str) and path:
            self.file_selected.emit(path, untracked)

    def _update_selected_label(self) -> None:
        """
        Updates the "n of m selected" text in the header.

        Returns:
            None
        """

        total = sum(
            1
            for index in range(self._list.count())
            if (item := self._list.item(index)) is not None
            and bool(item.flags() & Qt.ItemFlag.ItemIsUserCheckable)
        )
        chosen = len(self.checked_paths())
        self._select_all.setVisible(bool(total))
        if not total:
            self._select_all.setText("")
            return

        self._select_all.setText(
            i18n.t("changes.selected_count", selected=chosen, total=total)
        )
        if chosen == 0:
            state = Qt.CheckState.Unchecked
        elif chosen == total and not self._partial:
            state = Qt.CheckState.Checked
        else:
            # Either some files are out, or one is only partly in. Both are the
            # same answer to "is all of this going into the commit": no, some.
            state = Qt.CheckState.PartiallyChecked

        # Set, not clicked: this follows the list rather than driving it, and
        # without the guard it would drive it straight back.
        self._select_all.blockSignals(True)
        self._select_all.setCheckState(state)
        self._select_all.blockSignals(False)

    def set_busy(self, label_key: str, glyph: str = "") -> None:
        """
        Shows that an action of this project is under way.

        The three buttons are off meanwhile, so that a click made twice is not two
        actions, and the one that was pressed says what it is doing, with the
        hourglass. Nothing is blocked: the rest of the window goes on working.

        Args:
            label_key: Translation key for what is going on, empty when idle.
            glyph: The hourglass to show.

        Returns:
            None
        """

        self._busy_label = label_key
        self._busy_glyph = glyph
        self._update_commit_button()

    def _apply_busy(self) -> None:
        """
        Puts the busy state onto the three buttons.

        Returns:
            None
        """

        if not self._busy_label:
            return
        buttons = {
            "tasks.saving": self._commit_button,
            "tasks.uploading": self._push_button,
            "tasks.saving_uploading": self._both_button,
        }
        for button in (self._commit_button, self._push_button, self._both_button):
            button.setEnabled(False)
        pressed = buttons.get(self._busy_label)
        if pressed is not None:
            pressed.setText(f"{self._busy_glyph}  {i18n.t(self._busy_label)}")
            pressed.setToolTip(i18n.t("tasks.button_busy"))

    def _update_commit_button(self) -> None:
        """
        Relabels and enables or disables the three buttons of the chain.

        While an action is under way the buttons stay off, whatever the state of
        the files says.

        Returns:
            None
        """

        self._refresh_chain_buttons()
        self._apply_busy()

    def _refresh_chain_buttons(self) -> None:
        """
        Works out the labels and states of the three buttons from the files.

        Returns:
            None
        """

        paths = self.checked_paths()
        draft = self.commit_draft()
        state = self._state
        blocked_by_conflicts = bool(state and state.has_conflicts)
        branch = self._branch or "?"

        # Step 2 on its own: anything waiting to go up, or a branch the server
        # has not seen yet, whose first upload publishes it.
        waiting = state.ahead if state else 0
        unpublished = bool(state and not state.upstream and not state.initial)
        can_reach_server = bool(self._has_remote and state and not state.detached)
        self._push_button.setText(
            i18n.t("changes.push_step_count", count=waiting) if waiting else i18n.t("changes.push_step")
        )
        self._push_button.setEnabled(can_reach_server and (waiting > 0 or unpublished))
        if not self._has_remote:
            self._push_button.setToolTip(i18n.t("changes.push_no_remote"))
        elif not (waiting or unpublished):
            self._push_button.setToolTip(i18n.t("changes.push_nothing"))
        else:
            self._push_button.setToolTip(i18n.t("tip.push_step"))

        self._both_button.setText(i18n.t("changes.both_button"))
        if blocked_by_conflicts:
            self._commit_button.setText(i18n.t("conflict.intro_start"))
            self._commit_button.setEnabled(False)
            self._commit_button.setToolTip(i18n.t("conflict.intro_hint"))
            self._both_button.setEnabled(False)
            self._both_button.setToolTip(i18n.t("conflict.intro_hint"))
            return

        self._commit_button.setText(i18n.t("changes.commit_step", count=len(paths)))
        if not paths:
            reason = i18n.t("changes.commit_empty")
        elif not draft.is_valid:
            reason = i18n.t("changes.commit_needs_summary")
        else:
            reason = ""
        self._commit_button.setEnabled(not reason)
        self._commit_button.setToolTip(reason or i18n.t("tip.commit", branch=branch))

        if reason:
            self._both_button.setEnabled(False)
            self._both_button.setToolTip(reason)
        elif not can_reach_server:
            self._both_button.setEnabled(False)
            self._both_button.setToolTip(i18n.t("changes.push_no_remote"))
        else:
            self._both_button.setEnabled(True)
            self._both_button.setToolTip(i18n.t("tip.both_button"))

    def _emit_commit(self) -> None:
        """
        Asks the main window to commit the ticked files.

        Returns:
            None
        """

        if not self._commit_button.isEnabled():
            return
        self.commit_requested.emit(self.commit_draft(), self.checked_paths())

    def _emit_push(self) -> None:
        """
        Asks the main window to upload what is waiting.

        Returns:
            None
        """

        if self._push_button.isEnabled():
            self.push_requested.emit()

    def _emit_commit_and_push(self) -> None:
        """
        Asks the main window to commit the ticked files and upload them.

        Returns:
            None
        """

        if self._both_button.isEnabled():
            self.commit_and_push_requested.emit(self.commit_draft(), self.checked_paths())

    def _show_project_menu(self, at) -> None:  # noqa: ANN001 - Qt passes a QPoint
        """
        Opens the menu for a click that landed on no file.

        Args:
            at: Where to open it, in screen coordinates.

        Returns:
            None
        """

        self.project_menu().exec(at)

    def project_menu(self) -> QMenu:
        """
        Builds the menu for the project as a whole, without showing it.

        Separate from showing it so the entries can be checked without a popup
        waiting for a click nobody is going to make.

        Returns:
            QMenu: The menu, ready to be shown.
        """

        has_changes = bool(self._state is not None and self._state.files)
        menu = QMenu(self)
        menu.setToolTipsVisible(True)

        edit = menu.addAction(
            i18n.t("gitignore.menu"),
            lambda: self.project_action_requested.emit(ACTION_EDIT_GITIGNORE),
        )
        edit.setToolTip(i18n.t("tip.gitignore_menu"))
        menu.addSeparator()
        menu.addAction(
            i18n.t("repo.open_folder"),
            lambda: self.project_action_requested.emit(ACTION_OPEN_FOLDER),
        )
        menu.addAction(
            i18n.t("action.refresh"),
            lambda: self.project_action_requested.emit(ACTION_REFRESH),
        )
        menu.addSeparator()
        revert = menu.addAction(
            i18n.t("revert.menu_all"),
            lambda: self.project_action_requested.emit(ACTION_REVERT_ALL),
        )
        revert.setToolTip(i18n.t("tip.revert_all"))
        # Greyed out rather than missing, so the menu looks the same whether
        # there is anything to throw away or not.
        revert.setEnabled(has_changes)
        return menu

    def _show_empty_menu(self, position) -> None:  # noqa: ANN001 - Qt passes a QPoint
        """
        Opens the same menu over the "no changes" note.

        Args:
            position: Click position inside the note.

        Returns:
            None
        """

        self._show_project_menu(self._empty.mapToGlobal(position))

    def _show_context_menu(self, position) -> None:  # noqa: ANN001 - Qt passes a QPoint
        """
        Opens the right-click menu for a file row.

        Args:
            position: Click position in viewport coordinates.

        Returns:
            None
        """

        item = self._list.itemAt(position)
        if item is None:
            self._show_project_menu(self._list.viewport().mapToGlobal(position))
            return
        path = item.data(_ROLE_PATH)
        if not isinstance(path, str) or not path:
            return
        # Right-clicking a row that is not part of the selection means that row,
        # not the selection somewhere else in the list.
        if not item.isSelected():
            self._list.clearSelection()
            item.setSelected(True)
            self._list.setCurrentItem(item)
        untracked = bool(item.data(_ROLE_UNTRACKED))
        conflicted = bool(item.data(_ROLE_CONFLICTED))

        menu = QMenu(self)
        menu.addAction(i18n.t("diff.open_file"), lambda: self.open_file_requested.emit(path))
        menu.addAction(i18n.t("diff.open_folder"), lambda: self.reveal_file_requested.emit(path))
        menu.addAction(i18n.t("diff.copy_path"), lambda: self._copy_path(path))

        offers = ignore_mod.suggestions(path)
        if offers:
            ignore_menu = menu.addMenu(i18n.t("ignore.menu"))
            for offer in offers:
                ignore_menu.addAction(
                    i18n.t(_IGNORE_LABEL_KEYS[offer.kind], name=offer.subject),
                    lambda _checked=False, pattern=offer.pattern: self.ignore_requested.emit(pattern),
                )
            if not untracked:
                # A tracked file keeps being tracked whatever .gitignore says, so
                # the entry is offered but the reason it may do nothing is said
                # here rather than discovered later.
                ignore_menu.setToolTip(i18n.t("ignore.tracked_hint"))
                ignore_menu.setToolTipsVisible(True)

        if conflicted:
            menu.addSeparator()
            menu.addAction(i18n.t("conflict.intro_start"), self.resolve_requested.emit)

        chosen = self.selected_paths() or [path]
        menu.addSeparator()
        revert = menu.addAction(
            i18n.plural(len(chosen), "revert.menu_one", "revert.menu_many"),
            lambda: self.discard_requested.emit(list(chosen)),
        )
        revert.setToolTip(i18n.t("tip.revert_selected"))
        menu.setToolTipsVisible(True)
        menu.exec(self._list.viewport().mapToGlobal(position))

    def _copy_path(self, path: str) -> None:
        """
        Puts a path on the clipboard.

        Args:
            path: Repository-relative path.

        Returns:
            None
        """

        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(path)
