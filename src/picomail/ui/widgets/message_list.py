"""Message list widget for PicoMail."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum, auto
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, QPoint, QTimer, Qt, Signal
from PySide6.QtGui import QFont, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from picomail.core.models import Message


def _normalize_datetime(dt: datetime | None) -> float:
    """Convert datetime to timestamp for safe comparison.

    Handles both timezone-aware and timezone-naive datetimes.
    Returns 0.0 for None values (sorts to end when reversed).
    """
    if dt is None:
        return 0.0
    # If naive, assume UTC
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


class EmptyStateType(Enum):
    """Types of empty states for the message list."""

    NONE = auto()  # Not empty, showing messages
    LOADING = auto()  # Loading messages
    NO_MESSAGES = auto()  # Folder is empty
    NO_SEARCH_RESULTS = auto()  # Search returned nothing
    ALL_CAUGHT_UP = auto()  # Inbox is empty (celebratory)


class MessageList(QWidget):
    """Message list widget showing messages in a table view.

    Displays messages with columns for:
    - Flag indicator (star)
    - From
    - Subject
    - Date

    Supports vim-style keybindings:
    - j/k: Move selection down/up
    - J/K: Move and mark read
    - o/Enter: Open message
    - a/e: Archive
    - d/Backspace: Delete
    - s: Star/flag
    - r: Reply
    - R (Shift+r): Reply all
    - f: Forward
    - c: Compose
    - /: Focus search
    """

    # Signals
    message_selected = Signal(object)  # Message
    message_double_clicked = Signal(object)  # Message
    compose_requested = Signal()  # Request to compose new message

    # Actions triggered by keybindings
    reply_requested = Signal(object)  # Message
    reply_all_requested = Signal(object)  # Message
    forward_requested = Signal(object)  # Message
    archive_requested = Signal(object)  # Message
    delete_requested = Signal(object)  # Message
    junk_requested = Signal(object)  # Message
    compose_requested = Signal()
    search_requested = Signal()
    goto_folder_requested = Signal(str)  # folder_type: "inbox", "sent", "drafts", "archive"

    # Flag changes
    flag_toggled = Signal(object, bool)  # Message, new_is_flagged

    # Context menu actions
    show_in_finder_requested = Signal(object)  # Message
    export_as_eml_requested = Signal(object)  # Message
    copy_message_id_requested = Signal(object)  # Message

    # Column indices
    COL_FLAG = 0
    COL_FROM = 1
    COL_SUBJECT = 2
    COL_DATE = 3

    # Sort keys for columns (using normalized datetimes for safe comparison)
    SORT_KEYS = {
        COL_FLAG: lambda m: (
            not m.is_flagged,
            _normalize_datetime(m.date_received or m.date_sent or m.created_at),
        ),
        COL_FROM: lambda m: (
            m.get_display_from().lower(),
            _normalize_datetime(m.date_received or m.date_sent or m.created_at),
        ),
        COL_SUBJECT: lambda m: (
            (m.subject or "").lower(),
            _normalize_datetime(m.date_received or m.date_sent or m.created_at),
        ),
        COL_DATE: lambda m: _normalize_datetime(m.date_received or m.date_sent or m.created_at),
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self._messages: list[Message] = []
        self._sort_column: int = self.COL_DATE
        self._sort_ascending: bool = False  # Default: newest first
        self._empty_state: EmptyStateType = EmptyStateType.NONE
        self._g_prefix_active: bool = False  # For g-prefix commands (gi, gs, gd, ga)
        self._setup_ui()
        self._connect_signals()

    def _setup_ui(self) -> None:
        """Set up the UI layout."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Stacked widget to switch between table and empty/loading states
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)

        # Page 0: The message table
        self.table = QTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(["★", "From", "Subject", "Date"])

        # Configure table appearance
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)  # Disable editing
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)

        # Configure header
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(self.COL_FLAG, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(self.COL_FROM, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(self.COL_SUBJECT, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.COL_DATE, QHeaderView.ResizeMode.Fixed)

        # Enable sorting by clicking headers
        header.setSortIndicatorShown(True)
        header.setSectionsClickable(True)
        header.sectionClicked.connect(self._on_header_clicked)

        # Show initial sort indicator (Date, descending)
        header.setSortIndicator(self.COL_DATE, Qt.SortOrder.DescendingOrder)

        # Set column widths
        self.table.setColumnWidth(self.COL_FLAG, 30)
        self.table.setColumnWidth(self.COL_FROM, 180)
        self.table.setColumnWidth(self.COL_DATE, 80)

        # Set row height
        self.table.verticalHeader().setDefaultSectionSize(28)

        # Enable context menu
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)

        self.stack.addWidget(self.table)

        # Page 1: Empty/Loading state
        self.empty_widget = QWidget()
        empty_layout = QVBoxLayout(self.empty_widget)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Loading spinner (hidden by default)
        self.loading_spinner = QProgressBar()
        self.loading_spinner.setRange(0, 0)  # Indeterminate
        self.loading_spinner.setMaximumWidth(200)
        self.loading_spinner.setTextVisible(False)
        self.loading_spinner.hide()
        empty_layout.addWidget(self.loading_spinner, alignment=Qt.AlignmentFlag.AlignCenter)

        self.empty_icon = QLabel()
        self.empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_icon.setStyleSheet("font-size: 48px;")
        empty_layout.addWidget(self.empty_icon)

        self.empty_title = QLabel()
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_title.setStyleSheet(
            "font-size: 18px; font-weight: bold; color: #333; margin-top: 16px;"
        )
        empty_layout.addWidget(self.empty_title)

        self.empty_subtitle = QLabel()
        self.empty_subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_subtitle.setStyleSheet("font-size: 14px; color: #666; margin-top: 8px;")
        self.empty_subtitle.setWordWrap(True)
        empty_layout.addWidget(self.empty_subtitle)

        # Action button (hidden by default)
        self.empty_action_button = QPushButton()
        self.empty_action_button.setStyleSheet(
            """
            QPushButton {
                background-color: #3b82f6;
                color: white;
                border: none;
                border-radius: 6px;
                padding: 10px 24px;
                font-size: 14px;
                font-weight: bold;
                margin-top: 16px;
            }
            QPushButton:hover {
                background-color: #2563eb;
            }
            QPushButton:pressed {
                background-color: #1d4ed8;
            }
            """
        )
        self.empty_action_button.hide()
        self.empty_action_button.clicked.connect(self._on_empty_action_clicked)
        empty_layout.addWidget(self.empty_action_button, alignment=Qt.AlignmentFlag.AlignCenter)

        self.stack.addWidget(self.empty_widget)

    def _connect_signals(self) -> None:
        """Connect widget signals."""
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.itemDoubleClicked.connect(self._on_double_clicked)
        # Install event filter to capture key events from the table
        self.table.installEventFilter(self)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        """Filter events from the table widget to handle keyboard shortcuts."""
        if obj is self.table and event.type() == QEvent.Type.KeyPress:
            # Forward key events to our keyPressEvent handler
            self.keyPressEvent(event)  # type: ignore[arg-type]
            return True  # Event handled
        return super().eventFilter(obj, event)

    def _on_header_clicked(self, column: int) -> None:
        """Handle column header click for sorting."""
        if column == self._sort_column:
            # Toggle sort direction
            self._sort_ascending = not self._sort_ascending
        else:
            # New column, default to descending for date, ascending for others
            self._sort_column = column
            self._sort_ascending = column != self.COL_DATE

        # Update sort indicator
        order = (
            Qt.SortOrder.AscendingOrder if self._sort_ascending else Qt.SortOrder.DescendingOrder
        )
        self.table.horizontalHeader().setSortIndicator(column, order)

        # Re-sort and refresh
        self._sort_messages()
        self._refresh_table()

    def _sort_messages(self) -> None:
        """Sort messages by current sort column and direction."""
        if not self._messages:
            return

        sort_key = self.SORT_KEYS.get(self._sort_column, self.SORT_KEYS[self.COL_DATE])
        self._messages.sort(key=sort_key, reverse=not self._sort_ascending)

    def show_loading(self) -> None:
        """Show loading state."""
        self._set_empty_state(EmptyStateType.LOADING)

    def show_empty(self, state_type: EmptyStateType = EmptyStateType.NO_MESSAGES) -> None:
        """Show empty state with appropriate message.

        Args:
            state_type: Type of empty state to show
        """
        self._set_empty_state(state_type)

    def _set_empty_state(self, state_type: EmptyStateType) -> None:
        """Set the empty state display."""
        self._empty_state = state_type

        if state_type == EmptyStateType.NONE:
            self.stack.setCurrentIndex(0)
            self.loading_spinner.hide()
            self.empty_action_button.hide()
            return

        # Configure empty state content based on type
        if state_type == EmptyStateType.LOADING:
            self.empty_icon.hide()
            self.loading_spinner.show()
            self.empty_title.setText("Loading messages...")
            self.empty_subtitle.setText("")
            self.empty_action_button.hide()
        elif state_type == EmptyStateType.NO_MESSAGES:
            self.loading_spinner.hide()
            self.empty_icon.show()
            self.empty_icon.setText("📭")
            self.empty_title.setText("No messages")
            self.empty_subtitle.setText("This folder is empty")
            self.empty_action_button.setText("Compose Message")
            self.empty_action_button.show()
        elif state_type == EmptyStateType.NO_SEARCH_RESULTS:
            self.loading_spinner.hide()
            self.empty_icon.show()
            self.empty_icon.setText("🔍")
            self.empty_title.setText("No results found")
            self.empty_subtitle.setText("Try different search terms")
            self.empty_action_button.hide()
        elif state_type == EmptyStateType.ALL_CAUGHT_UP:
            self.loading_spinner.hide()
            self.empty_icon.show()
            self.empty_icon.setText("🎉")
            self.empty_title.setText("All caught up!")
            self.empty_subtitle.setText("No unread messages in your inbox")
            self.empty_action_button.setText("Compose Message")
            self.empty_action_button.show()

        self.stack.setCurrentIndex(1)

    def _on_empty_action_clicked(self) -> None:
        """Handle empty state action button click."""
        self.compose_requested.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Handle vim-style keybindings."""
        key = event.key()
        modifiers = event.modifiers()

        # j/k/arrows - Move selection
        if key in (Qt.Key.Key_J, Qt.Key.Key_Down):
            if modifiers & Qt.KeyboardModifier.ShiftModifier:
                self._move_selection(1, mark_read=True)
            else:
                self._move_selection(1)
            return
        elif key in (Qt.Key.Key_K, Qt.Key.Key_Up):
            if modifiers & Qt.KeyboardModifier.ShiftModifier:
                self._move_selection(-1, mark_read=True)
            else:
                self._move_selection(-1)
            return

        # o/Enter - Open message (emit signal)
        elif key in (Qt.Key.Key_O, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            message = self.get_selected_message()
            if message:
                self.message_double_clicked.emit(message)
            return

        # d/Backspace - Delete
        elif key in (Qt.Key.Key_D, Qt.Key.Key_Backspace) and not modifiers:
            message = self.get_selected_message()
            if message:
                self.delete_requested.emit(message)
            return

        # a/e - Archive
        elif key in (Qt.Key.Key_A, Qt.Key.Key_E) and not modifiers:
            message = self.get_selected_message()
            if message:
                self.archive_requested.emit(message)
            return

        # s - Star/flag
        elif key == Qt.Key.Key_S and not modifiers:
            self._toggle_flag()
            return

        # Shift+R - Reply all (check before plain r)
        elif key == Qt.Key.Key_R and modifiers & Qt.KeyboardModifier.ShiftModifier:
            message = self.get_selected_message()
            if message:
                self.reply_all_requested.emit(message)
            return

        # r - Reply
        elif key == Qt.Key.Key_R and not modifiers:
            message = self.get_selected_message()
            if message:
                self.reply_requested.emit(message)
            return

        # f - Forward
        elif key == Qt.Key.Key_F and not modifiers:
            message = self.get_selected_message()
            if message:
                self.forward_requested.emit(message)
            return

        # c - Compose
        elif key == Qt.Key.Key_C and not modifiers:
            self.compose_requested.emit()
            return

        # / - Search
        elif key == Qt.Key.Key_Slash:
            self.search_requested.emit()
            return

        # g prefix for go-to commands
        elif key == Qt.Key.Key_G and not modifiers:
            if self._g_prefix_active:
                # gg - go to top
                self.table.selectRow(0)
                self._g_prefix_active = False
            else:
                self._g_prefix_active = True
            return

        # Handle second key after g prefix
        elif self._g_prefix_active:
            self._g_prefix_active = False
            if key == Qt.Key.Key_I:
                # gi - go to inbox
                self.goto_folder_requested.emit("inbox")
            elif key == Qt.Key.Key_S:
                # gs - go to sent
                self.goto_folder_requested.emit("sent")
            elif key == Qt.Key.Key_D:
                # gd - go to drafts
                self.goto_folder_requested.emit("drafts")
            elif key == Qt.Key.Key_A:
                # ga - go to archive
                self.goto_folder_requested.emit("archive")
            elif key == Qt.Key.Key_T:
                # gt - go to trash
                self.goto_folder_requested.emit("trash")
            return

        # Reset g prefix on any other key
        self._g_prefix_active = False
        super().keyPressEvent(event)

    def _move_selection(self, delta: int, mark_read: bool = False) -> None:
        """Move selection by delta rows.

        Args:
            delta: Number of rows to move (positive = down, negative = up)
            mark_read: If True, mark message as read when moving
        """
        current_row = self.table.currentRow()
        if current_row < 0:
            new_row = 0
        else:
            new_row = max(0, min(self.table.rowCount() - 1, current_row + delta))

        if new_row != current_row:
            self.table.selectRow(new_row)

    def _toggle_flag(self) -> None:
        """Toggle flag on selected message."""
        message = self.get_selected_message()
        if message:
            message.is_flagged = not message.is_flagged
            self._update_row(self.table.currentRow(), message)
            self.flag_toggled.emit(message, message.is_flagged)

    def set_messages(
        self,
        messages: list[Message],
        preserve_selection: bool = False,
        empty_state: EmptyStateType | None = None,
    ) -> None:
        """Set the list of messages to display.

        Args:
            messages: List of messages to display
            preserve_selection: If True, try to keep the same message selected
            empty_state: Type of empty state to show if messages is empty
        """
        # Remember current selection
        selected_id = None
        if preserve_selection:
            current = self.get_selected_message()
            if current:
                selected_id = current.id

        self._messages = list(messages)  # Make a copy to avoid modifying original

        # Handle empty list
        if not self._messages:
            # Clear table to avoid stale data and accessibility errors
            self.table.clearSelection()
            self.table.setCurrentCell(-1, -1)
            self.table.setRowCount(0)
            if empty_state:
                self._set_empty_state(empty_state)
            else:
                self._set_empty_state(EmptyStateType.NO_MESSAGES)
            return

        # Sort messages
        self._sort_messages()

        # Show table and refresh
        self._set_empty_state(EmptyStateType.NONE)
        self._refresh_table(selected_id)

    def _refresh_table(self, preserve_message_id: str | None = None) -> None:
        """Refresh the table with current messages."""
        # Disable updates during bulk population for performance
        self.table.setUpdatesEnabled(False)
        try:
            # Clear selection before clearing rows to avoid accessibility errors
            self.table.clearSelection()
            self.table.setCurrentCell(-1, -1)
            self.table.setRowCount(0)
            self.table.setRowCount(len(self._messages))

            for row, message in enumerate(self._messages):
                self._populate_row(row, message)

            # Try to restore previous selection
            if preserve_message_id:
                for row, message in enumerate(self._messages):
                    if message.id == preserve_message_id:
                        self.table.selectRow(row)
                        return

            # Select first row if any (only if no preserved selection)
            if self._messages:
                self.table.selectRow(0)
        finally:
            self.table.setUpdatesEnabled(True)

    def _populate_row(self, row: int, message: Message) -> None:
        """Populate a table row with message data."""
        # Flag column
        flag_item = QTableWidgetItem("*" if message.is_flagged else "")
        flag_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        flag_item.setData(Qt.ItemDataRole.UserRole, message)
        self.table.setItem(row, self.COL_FLAG, flag_item)

        # From column
        from_item = QTableWidgetItem(message.get_display_from())
        from_item.setData(Qt.ItemDataRole.UserRole, message)
        self.table.setItem(row, self.COL_FROM, from_item)

        # Subject column
        subject_item = QTableWidgetItem(message.subject or "(no subject)")
        subject_item.setData(Qt.ItemDataRole.UserRole, message)
        self.table.setItem(row, self.COL_SUBJECT, subject_item)

        # Date column
        date_item = QTableWidgetItem(message.get_display_date())
        date_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        date_item.setData(Qt.ItemDataRole.UserRole, message)
        self.table.setItem(row, self.COL_DATE, date_item)

        # Style unread messages with bold text
        if not message.is_read:
            bold_font = QFont()
            bold_font.setBold(True)
            for col in range(4):
                item = self.table.item(row, col)
                if item:
                    item.setFont(bold_font)

    def _update_row(self, row: int, message: Message) -> None:
        """Update a single row."""
        if 0 <= row < len(self._messages):
            self._messages[row] = message
            self._populate_row(row, message)

    def get_selected_message(self) -> Message | None:
        """Get the currently selected message."""
        row = self.table.currentRow()
        if 0 <= row < len(self._messages):
            return self._messages[row]
        return None

    def _on_selection_changed(self) -> None:
        """Handle selection change."""
        message = self.get_selected_message()
        self.message_selected.emit(message)

    def _on_double_clicked(self, item: QTableWidgetItem) -> None:
        """Handle double-click on message."""
        message = item.data(Qt.ItemDataRole.UserRole)
        if message:
            self.message_double_clicked.emit(message)

    def mark_selected_read(self) -> None:
        """Mark the selected message as read."""
        message = self.get_selected_message()
        if message and not message.is_read:
            message.is_read = True
            self._update_row(self.table.currentRow(), message)

    def refresh_current(self) -> None:
        """Refresh display of current message (after flag changes)."""
        row = self.table.currentRow()
        if 0 <= row < len(self._messages):
            self._populate_row(row, self._messages[row])

    def _show_context_menu(self, position: QPoint) -> None:
        """Show context menu for the message at the given position."""
        # Get the item at the click position
        item = self.table.itemAt(position)
        if not item:
            return

        message = item.data(Qt.ItemDataRole.UserRole)
        if not message:
            return

        # Select the row under the cursor
        row = self.table.row(item)
        self.table.selectRow(row)

        # Create context menu
        menu = QMenu(self)

        # Note: triggered signal passes bool, so lambdas need to accept it
        # Using default arg m=message to capture message by value

        # Reply actions
        reply_action = menu.addAction("Reply")
        reply_action.triggered.connect(lambda _, m=message: self.reply_requested.emit(m))

        reply_all_action = menu.addAction("Reply All")
        reply_all_action.triggered.connect(lambda _, m=message: self.reply_all_requested.emit(m))

        forward_action = menu.addAction("Forward")
        forward_action.triggered.connect(lambda _, m=message: self.forward_requested.emit(m))

        menu.addSeparator()

        # Flag/star action
        flag_text = "Remove Star" if message.is_flagged else "Add Star"
        flag_action = menu.addAction(flag_text)
        flag_action.triggered.connect(self._toggle_flag)

        menu.addSeparator()

        # Archive, delete, junk
        archive_action = menu.addAction("Archive")
        archive_action.triggered.connect(lambda _, m=message: self.archive_requested.emit(m))

        delete_action = menu.addAction("Delete")
        delete_action.triggered.connect(lambda _, m=message: self.delete_requested.emit(m))

        junk_action = menu.addAction("Move to Junk")
        junk_action.triggered.connect(lambda _, m=message: self.junk_requested.emit(m))

        menu.addSeparator()

        # File options
        if message.maildir_path:
            export_eml_action = menu.addAction("Export as .eml…")
            export_eml_action.triggered.connect(
                lambda _, m=message: self.export_as_eml_requested.emit(m)
            )

            show_in_finder_action = menu.addAction("Show in Finder")
            show_in_finder_action.triggered.connect(
                lambda _, m=message: self.show_in_finder_requested.emit(m)
            )

        copy_id_action = menu.addAction("Copy Message ID")
        copy_id_action.triggered.connect(
            lambda _, m=message: self.copy_message_id_requested.emit(m)
        )

        # Show the menu at the cursor position
        menu.exec(self.table.viewport().mapToGlobal(position))
