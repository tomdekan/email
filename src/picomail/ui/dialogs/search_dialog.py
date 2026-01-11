"""Command+K search dialog."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QKeyEvent, QMouseEvent, QShowEvent
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from picomail.core.models import Message
    from picomail.core.storage import Database


class SearchResultItem(QWidget):
    """Custom widget for search result display."""

    def __init__(self, message: Message, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.message = message
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(3)

        # Top row: From, indicators, and Date
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        # Unread indicator (bold dot)
        if not self.message.is_read:
            unread_dot = QLabel("●")
            unread_dot.setStyleSheet("color: #3b82f6; font-size: 8px;")
            unread_dot.setFixedWidth(12)
            top_row.addWidget(unread_dot)

        # From name
        from_text = self.message.get_display_from()
        from_label = QLabel(from_text)
        font_weight = "700" if not self.message.is_read else "500"
        from_label.setStyleSheet(
            f"color: #f5f5f5; font-size: 14px; font-weight: {font_weight};"
        )
        top_row.addWidget(from_label)

        # Flagged star
        if self.message.is_flagged:
            star = QLabel("★")
            star.setStyleSheet("color: #fbbf24; font-size: 12px;")
            top_row.addWidget(star)

        # Attachment indicator
        if self.message.has_attachments:
            attachment = QLabel("📎")
            attachment.setStyleSheet("font-size: 11px;")
            top_row.addWidget(attachment)

        top_row.addStretch()

        # Date (right-aligned)
        date_label = QLabel(self.message.get_display_date())
        date_label.setStyleSheet("color: #71717a; font-size: 12px;")
        top_row.addWidget(date_label)

        layout.addLayout(top_row)

        # Subject line
        subject = self.message.subject or "(no subject)"
        subject_label = QLabel(subject)
        subject_color = "#e4e4e7" if not self.message.is_read else "#a1a1aa"
        subject_label.setStyleSheet(f"color: {subject_color}; font-size: 13px;")
        subject_label.setWordWrap(False)
        layout.addWidget(subject_label)

        # Snippet preview (dimmer)
        if self.message.snippet:
            snippet = self.message.snippet.replace("\n", " ").strip()[:100]
            if len(self.message.snippet) > 100:
                snippet += "…"
            snippet_label = QLabel(snippet)
            snippet_label.setStyleSheet("color: #52525b; font-size: 12px;")
            snippet_label.setWordWrap(False)
            layout.addWidget(snippet_label)


class SearchDialog(QDialog):
    """Command+K search overlay with live results.

    Features:
    - Debounced live search as you type
    - Keyboard navigation (up/down arrows)
    - Enter to select, Escape to close
    """

    message_selected = Signal(object)  # Message

    DEBOUNCE_MS = 120
    MAX_RESULTS = 25

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._messages: list[Message] = []

        self.setWindowTitle("Search")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)

        self._debounce_timer = QTimer()
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.timeout.connect(self._execute_search)

        self._setup_ui()
        self._resize_to_parent()

    def _resize_to_parent(self) -> None:
        """Resize dialog relative to parent window."""
        parent_widget = self.parentWidget()
        if parent_widget:
            # 55% width, 65% height
            width = int(parent_widget.width() * 0.55)
            height = int(parent_widget.height() * 0.65)
            self.resize(max(520, min(700, width)), max(400, min(600, height)))

            # Center horizontally, position in upper third
            x = (parent_widget.width() - self.width()) // 2
            y = int(parent_widget.height() * 0.15)
            self.move(x, max(40, y))
        else:
            self.resize(600, 480)

    def _setup_ui(self) -> None:
        """Build the dialog UI."""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        # Main container with shadow effect
        self._bg_frame = QFrame()
        self._bg_frame.setStyleSheet("""
            QFrame {
                background-color: #18181b;
                border: 1px solid #27272a;
                border-radius: 12px;
            }
        """)
        outer.addWidget(self._bg_frame)

        main_layout = QVBoxLayout(self._bg_frame)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Search header section
        header = QWidget()
        header.setStyleSheet("background: transparent;")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(16, 16, 16, 12)
        header_layout.setSpacing(8)

        # Search input with icon
        input_container = QHBoxLayout()
        input_container.setSpacing(0)

        # Search icon
        search_icon = QLabel("⌘K")
        search_icon.setStyleSheet("""
            color: #52525b;
            font-size: 11px;
            font-weight: 600;
            padding: 0 12px;
        """)
        search_icon.setFixedWidth(44)

        self._search_input = QLineEdit()
        self._search_input.setPlaceholderText("Search emails…")
        self._search_input.setStyleSheet("""
            QLineEdit {
                background: transparent;
                border: none;
                padding: 12px 0;
                color: #fafafa;
                font-size: 16px;
                selection-background-color: #3b82f6;
            }
        """)
        self._search_input.setFont(QFont("SF Pro Display", 16))
        self._search_input.textChanged.connect(self._on_text_changed)
        self._search_input.installEventFilter(self)

        # Wrap input in styled container
        input_frame = QFrame()
        input_frame.setStyleSheet("""
            QFrame {
                background: #27272a;
                border: 1px solid #3f3f46;
                border-radius: 8px;
            }
            QFrame:focus-within {
                border-color: #3b82f6;
            }
        """)
        input_frame_layout = QHBoxLayout(input_frame)
        input_frame_layout.setContentsMargins(0, 0, 8, 0)
        input_frame_layout.setSpacing(0)
        input_frame_layout.addWidget(search_icon)
        input_frame_layout.addWidget(self._search_input)

        header_layout.addWidget(input_frame)

        main_layout.addWidget(header)

        # Divider
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet("background: #27272a;")
        main_layout.addWidget(divider)

        # Results section
        results_container = QWidget()
        results_container.setStyleSheet("background: transparent;")
        results_layout = QVBoxLayout(results_container)
        results_layout.setContentsMargins(8, 8, 8, 8)
        results_layout.setSpacing(0)

        # Results list
        self._results_list = QListWidget()
        self._results_list.setStyleSheet("""
            QListWidget {
                background: transparent;
                border: none;
                outline: none;
            }
            QListWidget::item {
                background: transparent;
                border-radius: 8px;
                padding: 0;
                margin: 1px 0;
            }
            QListWidget::item:selected {
                background: #27272a;
            }
            QListWidget::item:hover:!selected {
                background: #1f1f23;
            }
        """)
        self._results_list.setSpacing(0)
        self._results_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._results_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._results_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        self._results_list.itemClicked.connect(self._on_item_clicked)
        results_layout.addWidget(self._results_list, 1)

        # Empty state (centered)
        self._empty_label = QLabel("Type to search your emails")
        self._empty_label.setStyleSheet("color: #52525b; font-size: 14px; padding: 40px;")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        results_layout.addWidget(self._empty_label)

        main_layout.addWidget(results_container, 1)

        # Footer with hints
        footer = QWidget()
        footer.setStyleSheet("background: #0f0f10; border-radius: 0 0 12px 12px;")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(16, 10, 16, 10)

        # Results count (left)
        self._count_label = QLabel("")
        self._count_label.setStyleSheet("color: #52525b; font-size: 11px;")
        footer_layout.addWidget(self._count_label)

        footer_layout.addStretch()

        # Keyboard hints (right)
        hints = QLabel("↑↓ navigate  ↵ open  esc close")
        hints.setStyleSheet("color: #3f3f46; font-size: 11px;")
        footer_layout.addWidget(hints)

        main_layout.addWidget(footer)

        self._results_list.hide()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        """Intercept arrow keys from search input."""
        if obj == self._search_input and event.type() == QEvent.Type.KeyPress:
            key_event = event
            if isinstance(key_event, QKeyEvent):
                key = key_event.key()
                if key == Qt.Key.Key_Down:
                    self._move_selection(1)
                    return True
                elif key == Qt.Key.Key_Up:
                    self._move_selection(-1)
                    return True
                elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self._select_current()
                    return True
        return super().eventFilter(obj, event)

    def showEvent(self, event: QShowEvent) -> None:
        """Focus search input when shown."""
        super().showEvent(event)
        self._search_input.setFocus()
        self._search_input.selectAll()

    def _on_text_changed(self, text: str) -> None:
        """Start debounce timer on text change."""
        self._debounce_timer.start(self.DEBOUNCE_MS)

    def _execute_search(self) -> None:
        """Run the FTS5 search and update results."""
        query = self._search_input.text().strip()

        if not query:
            self._messages = []
            self._results_list.clear()
            self._results_list.hide()
            self._empty_label.setText("Type to search your emails")
            self._empty_label.show()
            self._count_label.setText("")
            return

        try:
            self._messages = self.db.search_messages(query, limit=self.MAX_RESULTS)
            self._populate_results()
        except Exception:
            self._messages = []
            self._results_list.clear()
            self._results_list.hide()
            self._empty_label.setText("Invalid search syntax")
            self._empty_label.show()
            self._count_label.setText("")

    def _populate_results(self) -> None:
        """Populate the results list with messages."""
        self._results_list.clear()

        if not self._messages:
            self._results_list.hide()
            self._empty_label.setText("No messages found")
            self._empty_label.show()
            self._count_label.setText("0 results")
            return

        self._empty_label.hide()
        self._results_list.show()

        for message in self._messages:
            item = QListWidgetItem()
            widget = SearchResultItem(message)
            item.setSizeHint(widget.sizeHint())
            self._results_list.addItem(item)
            self._results_list.setItemWidget(item, widget)

        # Select first result
        if self._results_list.count() > 0:
            self._results_list.setCurrentRow(0)

        # Update count
        count = len(self._messages)
        suffix = "+" if count >= self.MAX_RESULTS else ""
        self._count_label.setText(f"{count}{suffix} result{'s' if count != 1 else ''}")

    def _move_selection(self, delta: int) -> None:
        """Move selection up or down."""
        if self._results_list.count() == 0:
            return

        current = self._results_list.currentRow()
        new_row = max(0, min(self._results_list.count() - 1, current + delta))
        self._results_list.setCurrentRow(new_row)
        self._results_list.scrollToItem(self._results_list.item(new_row))

    def _select_current(self) -> None:
        """Select the current item and close dialog."""
        current_row = self._results_list.currentRow()
        if 0 <= current_row < len(self._messages):
            message = self._messages[current_row]
            self.message_selected.emit(message)
            self.accept()

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        """Handle single click - just select."""
        pass  # Selection handled automatically

    def _on_item_double_clicked(self, item: QListWidgetItem) -> None:
        """Handle double click on result item."""
        self._select_current()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Handle keyboard navigation."""
        key = event.key()

        if key == Qt.Key.Key_Escape:
            self.reject()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._select_current()
        elif key == Qt.Key.Key_Down:
            self._move_selection(1)
        elif key == Qt.Key.Key_Up:
            self._move_selection(-1)
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Close on click outside the dialog frame."""
        frame_rect = self._bg_frame.geometry()
        if not frame_rect.contains(event.pos()):
            self.reject()
        else:
            super().mousePressEvent(event)
