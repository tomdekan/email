"""Keyboard shortcuts help dialog."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


class ShortcutsHelpDialog(QDialog):
    """Modal overlay showing all keyboard shortcuts.

    Press ? or Escape to dismiss.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.setWindowTitle("Keyboard Shortcuts")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)

        self._setup_ui()

        # Size to 70% of parent or fixed size
        if parent:
            self.resize(int(parent.width() * 0.7), int(parent.height() * 0.8))
        else:
            self.resize(800, 600)

    def _setup_ui(self) -> None:
        """Set up the dialog UI."""
        # Outer layout for dark overlay effect
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        # Semi-transparent background frame
        self._bg_frame = QFrame()
        self._bg_frame.setStyleSheet("""
            QFrame {
                background-color: rgba(0, 0, 0, 0.85);
                border-radius: 12px;
            }
        """)
        outer.addWidget(self._bg_frame)

        # Main layout inside frame
        main_layout = QVBoxLayout(self._bg_frame)
        main_layout.setContentsMargins(32, 24, 32, 24)
        main_layout.setSpacing(20)

        # Header
        header_layout = QHBoxLayout()
        title = QLabel("Keyboard Shortcuts")
        title.setStyleSheet("color: white; font-size: 24px; font-weight: bold;")
        header_layout.addWidget(title)
        header_layout.addStretch()

        close_hint = QLabel("Press ? or Esc to close")
        close_hint.setStyleSheet("color: #888; font-size: 13px;")
        header_layout.addWidget(close_hint)
        main_layout.addLayout(header_layout)

        # Scrollable content area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("""
            QScrollArea {
                background: transparent;
                border: none;
            }
            QScrollBar:vertical {
                background: #333;
                width: 8px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical {
                background: #666;
                border-radius: 4px;
                min-height: 20px;
            }
        """)

        content = QWidget()
        content.setStyleSheet("background: transparent;")
        content_layout = QHBoxLayout(content)
        content_layout.setSpacing(48)

        # Create columns of shortcut sections
        left_column = QVBoxLayout()
        right_column = QVBoxLayout()

        # Left column: Navigation & Message Actions
        left_column.addWidget(
            self._create_section(
                "Navigation",
                [
                    ("j / \u2193", "Move down"),
                    ("k / \u2191", "Move up"),
                    ("J", "Move down and mark read"),
                    ("K", "Move up and mark read"),
                    ("g g", "Go to top"),
                    ("G", "Go to bottom"),
                    ("g i", "Go to inbox"),
                    ("g s", "Go to sent"),
                    ("g d", "Go to drafts"),
                    ("g a", "Go to archive"),
                    ("o / Enter", "Open message"),
                    ("/", "Focus search"),
                    ("Esc", "Clear search / Close dialog"),
                ],
            )
        )

        left_column.addWidget(
            self._create_section(
                "Message Actions",
                [
                    ("a / e", "Archive message"),
                    ("d / Backspace", "Delete message"),
                    ("s", "Star / Flag message"),
                    ("h", "Snooze message"),
                    ("!", "Mark as spam"),
                    ("u", "Mark as unread"),
                ],
            )
        )

        left_column.addStretch()

        # Right column: Compose & Global
        right_column.addWidget(
            self._create_section(
                "Compose",
                [
                    ("c / Ctrl+N", "New message"),
                    ("r / Ctrl+R", "Reply"),
                    ("Shift+R", "Reply all"),
                    ("f / Ctrl+F", "Forward"),
                ],
            )
        )

        right_column.addWidget(
            self._create_section(
                "Editor (Compose)",
                [
                    ("Ctrl+B", "Bold"),
                    ("Ctrl+I", "Italic"),
                    ("Ctrl+K", "Insert link"),
                    ("Ctrl+Return", "Send message"),
                    ("Esc", "Switch to vim normal mode"),
                ],
            )
        )

        right_column.addWidget(
            self._create_section(
                "Vim Mode (Editor)",
                [
                    ("i", "Insert mode"),
                    ("v", "Visual mode"),
                    ("h j k l", "Move cursor"),
                    ("w / b / e", "Word navigation"),
                    ("d d", "Delete line"),
                    ("y y", "Yank (copy) line"),
                    ("p / P", "Paste"),
                ],
            )
        )

        right_column.addWidget(
            self._create_section(
                "Global",
                [
                    ("Ctrl+K", "Search messages"),
                    ("Ctrl+Shift+N", "Sync / Refresh"),
                    ("?", "Show this help"),
                ],
            )
        )

        right_column.addStretch()

        content_layout.addLayout(left_column)
        content_layout.addLayout(right_column)

        scroll.setWidget(content)
        main_layout.addWidget(scroll, 1)

    def _create_section(self, title: str, shortcuts: list[tuple[str, str]]) -> QWidget:
        """Create a section with title and shortcut grid."""
        section = QWidget()
        section.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 16)
        layout.setSpacing(8)

        # Section title
        title_label = QLabel(title)
        title_label.setStyleSheet("""
            color: #3b82f6;
            font-size: 14px;
            font-weight: bold;
            padding-bottom: 4px;
            border-bottom: 1px solid #333;
        """)
        layout.addWidget(title_label)

        # Shortcuts grid
        grid = QGridLayout()
        grid.setSpacing(8)
        grid.setColumnMinimumWidth(0, 100)

        for row, (key, description) in enumerate(shortcuts):
            key_label = QLabel(key)
            key_label.setStyleSheet("""
                color: #fbbf24;
                font-family: 'Menlo', 'Monaco', monospace;
                font-size: 13px;
                background: #333;
                padding: 2px 8px;
                border-radius: 4px;
            """)
            key_label.setFixedHeight(24)

            desc_label = QLabel(description)
            desc_label.setStyleSheet("color: #ccc; font-size: 13px;")

            grid.addWidget(key_label, row, 0, Qt.AlignmentFlag.AlignLeft)
            grid.addWidget(desc_label, row, 1, Qt.AlignmentFlag.AlignLeft)

        layout.addLayout(grid)
        return section

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Handle key press to close dialog."""
        if event.key() == Qt.Key.Key_Escape or event.text() == "?":
            self.close()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        """Close on click outside content."""
        # Close if clicking on the dark overlay (not inside content)
        self.close()
