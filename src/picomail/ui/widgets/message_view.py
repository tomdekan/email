"""Message view widget for PicoMail."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from picomail.core.models import Message


class MessageHeader(QWidget):
    """Message header display widget."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._setup_ui()

    def _setup_ui(self) -> None:
        """Set up the UI layout."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(4)

        # Subject
        self.subject_label = QLabel()
        self.subject_label.setWordWrap(True)
        font = self.subject_label.font()
        font.setPointSize(font.pointSize() + 4)
        font.setBold(True)
        self.subject_label.setFont(font)
        layout.addWidget(self.subject_label)

        # From
        from_layout = QHBoxLayout()
        from_layout.setContentsMargins(0, 8, 0, 0)
        from_label = QLabel("From:")
        from_label.setStyleSheet("color: gray;")
        from_layout.addWidget(from_label)
        self.from_value = QLabel()
        self.from_value.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        from_layout.addWidget(self.from_value)
        from_layout.addStretch()
        layout.addLayout(from_layout)

        # To
        to_layout = QHBoxLayout()
        to_layout.setContentsMargins(0, 0, 0, 0)
        to_label = QLabel("To:")
        to_label.setStyleSheet("color: gray;")
        to_layout.addWidget(to_label)
        self.to_value = QLabel()
        self.to_value.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.to_value.setWordWrap(True)
        to_layout.addWidget(self.to_value, 1)
        layout.addLayout(to_layout)

        # Date
        date_layout = QHBoxLayout()
        date_layout.setContentsMargins(0, 0, 0, 0)
        date_label = QLabel("Date:")
        date_label.setStyleSheet("color: gray;")
        date_layout.addWidget(date_label)
        self.date_value = QLabel()
        date_layout.addWidget(self.date_value)
        date_layout.addStretch()
        layout.addLayout(date_layout)

        # Separator
        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.HLine)
        separator.setFrameShadow(QFrame.Shadow.Sunken)
        layout.addWidget(separator)

    def set_message(self, message: Message | None) -> None:
        """Update display with message data."""
        if message is None:
            self.subject_label.setText("")
            self.from_value.setText("")
            self.to_value.setText("")
            self.date_value.setText("")
            return

        self.subject_label.setText(message.subject or "(no subject)")
        self.from_value.setText(str(message.from_address) if message.from_address else "")

        # Format To addresses
        to_str = ", ".join(str(a) for a in message.to_addresses)
        self.to_value.setText(to_str)

        # Format date
        if message.date_received:
            date_str = message.date_received.strftime("%B %d, %Y at %H:%M")
        elif message.date_sent:
            date_str = message.date_sent.strftime("%B %d, %Y at %H:%M")
        else:
            date_str = ""
        self.date_value.setText(date_str)


class MessageBody(QWidget):
    """Message body display widget using QWebEngineView for HTML."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._setup_ui()

    def _setup_ui(self) -> None:
        """Set up the UI layout."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Web view for HTML content
        self.web_view = QWebEngineView()
        self.web_view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        layout.addWidget(self.web_view)

    def set_content(self, html: str | None, text: str | None) -> None:
        """Set the message body content.

        Args:
            html: HTML content (preferred)
            text: Plain text content (fallback)
        """
        if html:
            # Wrap HTML with basic styling
            styled_html = self._wrap_html(html)
            self.web_view.setHtml(styled_html)
        elif text:
            # Convert plain text to HTML
            escaped = self._escape_html(text)
            html_content = f"<pre style='white-space: pre-wrap; font-family: system-ui;'>{escaped}</pre>"
            styled_html = self._wrap_html(html_content)
            self.web_view.setHtml(styled_html)
        else:
            self.web_view.setHtml("")

    def _wrap_html(self, content: str) -> str:
        """Wrap HTML content with base styling."""
        return f"""
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="utf-8">
            <style>
                body {{
                    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
                    font-size: 14px;
                    line-height: 1.5;
                    color: #333;
                    padding: 12px;
                    margin: 0;
                    background: white;
                }}
                img {{
                    max-width: 100%;
                    height: auto;
                }}
                a {{
                    color: #0066cc;
                }}
                blockquote {{
                    border-left: 3px solid #ccc;
                    margin-left: 0;
                    padding-left: 12px;
                    color: #666;
                }}
                pre, code {{
                    background: #f5f5f5;
                    border-radius: 4px;
                    padding: 2px 6px;
                    font-family: 'SF Mono', Menlo, monospace;
                    font-size: 13px;
                }}
                pre {{
                    padding: 12px;
                    overflow-x: auto;
                }}
            </style>
        </head>
        <body>
            {content}
        </body>
        </html>
        """

    def _escape_html(self, text: str) -> str:
        """Escape HTML special characters in plain text."""
        return (
            text.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
            .replace("'", "&#39;")
        )

    def clear(self) -> None:
        """Clear the message body."""
        self.web_view.setHtml("")


class MessageView(QWidget):
    """Combined message view with header and body."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._current_message: Message | None = None
        self._is_loading: bool = False
        self._setup_ui()

    def _setup_ui(self) -> None:
        """Set up the UI layout."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Header
        self.header = MessageHeader()
        layout.addWidget(self.header)

        # Body
        self.body = MessageBody()
        self.body.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        layout.addWidget(self.body)

        # Loading state
        self.loading_widget = QWidget()
        loading_layout = QVBoxLayout(self.loading_widget)
        loading_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        loading_icon = QLabel("⏳")
        loading_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        loading_icon.setStyleSheet("font-size: 32px;")
        loading_layout.addWidget(loading_icon)

        loading_text = QLabel("Loading message...")
        loading_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        loading_text.setStyleSheet("color: #666; font-size: 14px; margin-top: 8px;")
        loading_layout.addWidget(loading_text)

        layout.addWidget(self.loading_widget)

        # Empty state placeholder
        self.empty_widget = QWidget()
        empty_layout = QVBoxLayout(self.empty_widget)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        empty_icon = QLabel("📧")
        empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_icon.setStyleSheet("font-size: 48px;")
        empty_layout.addWidget(empty_icon)

        empty_title = QLabel("Select a message")
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_title.setStyleSheet("font-size: 16px; color: #666; margin-top: 12px;")
        empty_layout.addWidget(empty_title)

        layout.addWidget(self.empty_widget)

        # Initially show empty state
        self.header.hide()
        self.body.hide()
        self.loading_widget.hide()
        self.empty_widget.show()

    def show_loading(self) -> None:
        """Show loading state while message body is being fetched."""
        self._is_loading = True
        self.header.hide()
        self.body.hide()
        self.empty_widget.hide()
        self.loading_widget.show()

    def set_message(self, message: Message | None) -> None:
        """Set the message to display.

        Args:
            message: Message to display, or None to show empty state
        """
        self._current_message = message
        self._is_loading = False

        if message is None:
            self.header.hide()
            self.body.hide()
            self.loading_widget.hide()
            self.empty_widget.show()
            return

        self.empty_widget.hide()
        self.loading_widget.hide()
        self.header.show()
        self.body.show()

        # Update header
        self.header.set_message(message)

        # Update body
        self.body.set_content(message.body_html, message.body_text)

    def get_current_message(self) -> Message | None:
        """Get the currently displayed message."""
        return self._current_message

    def is_loading(self) -> bool:
        """Check if currently in loading state."""
        return self._is_loading

    def clear(self) -> None:
        """Clear the message view."""
        self.set_message(None)
