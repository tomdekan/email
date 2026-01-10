"""Message list widget for PicoMail."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from picomail.core.models import Message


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
    - d: Delete
    - e: Archive
    - s: Star/flag
    - r: Reply
    - a: Reply all
    - f: Forward
    - c: Compose
    - /: Focus search
    """

    # Signals
    message_selected = Signal(object)  # Message
    message_double_clicked = Signal(object)  # Message

    # Actions triggered by keybindings
    reply_requested = Signal(object)  # Message
    reply_all_requested = Signal(object)  # Message
    forward_requested = Signal(object)  # Message
    archive_requested = Signal(object)  # Message
    delete_requested = Signal(object)  # Message
    compose_requested = Signal()
    search_requested = Signal()

    # Column indices
    COL_FLAG = 0
    COL_FROM = 1
    COL_SUBJECT = 2
    COL_DATE = 3

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self._messages: list[Message] = []
        self._setup_ui()
        self._connect_signals()

    def _setup_ui(self) -> None:
        """Set up the UI layout."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Create table
        self.table = QTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(["", "From", "Subject", "Date"])

        # Configure table appearance
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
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

        # Set column widths
        self.table.setColumnWidth(self.COL_FLAG, 30)
        self.table.setColumnWidth(self.COL_FROM, 180)
        self.table.setColumnWidth(self.COL_DATE, 80)

        # Set row height
        self.table.verticalHeader().setDefaultSectionSize(28)

        layout.addWidget(self.table)

    def _connect_signals(self) -> None:
        """Connect widget signals."""
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.itemDoubleClicked.connect(self._on_double_clicked)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Handle vim-style keybindings."""
        key = event.key()
        modifiers = event.modifiers()

        # j/k - Move selection
        if key == Qt.Key.Key_J:
            if modifiers & Qt.KeyboardModifier.ShiftModifier:
                self._move_selection(1, mark_read=True)
            else:
                self._move_selection(1)
            return
        elif key == Qt.Key.Key_K:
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

        # d - Delete
        elif key == Qt.Key.Key_D and not modifiers:
            message = self.get_selected_message()
            if message:
                self.delete_requested.emit(message)
            return

        # e - Archive
        elif key == Qt.Key.Key_E and not modifiers:
            message = self.get_selected_message()
            if message:
                self.archive_requested.emit(message)
            return

        # s - Star/flag
        elif key == Qt.Key.Key_S and not modifiers:
            self._toggle_flag()
            return

        # r - Reply
        elif key == Qt.Key.Key_R and not modifiers:
            message = self.get_selected_message()
            if message:
                self.reply_requested.emit(message)
            return

        # a - Reply all
        elif key == Qt.Key.Key_A and not modifiers:
            message = self.get_selected_message()
            if message:
                self.reply_all_requested.emit(message)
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
            # Wait for next key
            # TODO: Implement g-prefix commands (gi, gs, gd)
            pass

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
            # TODO: Emit signal to update database

    def set_messages(self, messages: list[Message], preserve_selection: bool = False) -> None:
        """Set the list of messages to display.

        Args:
            messages: List of messages to display
            preserve_selection: If True, try to keep the same message selected
        """
        # Remember current selection
        selected_id = None
        if preserve_selection:
            current = self.get_selected_message()
            if current:
                selected_id = current.id

        self._messages = messages
        self._refresh_table(selected_id)

    def _refresh_table(self, preserve_message_id: str | None = None) -> None:
        """Refresh the table with current messages."""
        # Disable updates during bulk population for performance
        self.table.setUpdatesEnabled(False)
        try:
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
