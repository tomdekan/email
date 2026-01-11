"""Message view widget for PicoMail."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from picomail.core.models import Attachment, Message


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
        self.from_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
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
        self.to_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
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
            html_content = (
                f"<pre style='white-space: pre-wrap; font-family: system-ui;'>{escaped}</pre>"
            )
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


class AttachmentChip(QWidget):
    """Individual attachment display chip with download action."""

    clicked = Signal()
    download_clicked = Signal()

    # File type icons
    ICONS = {
        "application/pdf": "📄",
        "image/": "🖼️",
        "audio/": "🎵",
        "video/": "🎬",
        "text/": "📝",
        "application/zip": "📦",
        "application/x-zip": "📦",
        "application/x-rar": "📦",
        "application/vnd.ms-excel": "📊",
        "application/vnd.openxmlformats-officedocument.spreadsheetml": "📊",
        "application/vnd.ms-powerpoint": "📽️",
        "application/vnd.openxmlformats-officedocument.presentationml": "📽️",
        "application/msword": "📘",
        "application/vnd.openxmlformats-officedocument.wordprocessingml": "📘",
    }

    def __init__(
        self,
        filename: str,
        size_bytes: int,
        content_type: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.filename = filename
        self.size_bytes = size_bytes
        self.content_type = content_type
        self._setup_ui()

    def _setup_ui(self) -> None:
        """Set up the chip UI."""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(6)

        # Icon based on content type
        icon = self._get_icon()
        icon_label = QLabel(icon)
        layout.addWidget(icon_label)

        # Filename
        name_label = QLabel(self.filename or "attachment")
        name_label.setStyleSheet("font-weight: 500;")
        layout.addWidget(name_label)

        # Size
        size_label = QLabel(f"({self._format_size()})")
        size_label.setStyleSheet("color: #666; font-size: 12px;")
        layout.addWidget(size_label)

        # Download button
        download_btn = QPushButton("⬇")
        download_btn.setFixedSize(24, 24)
        download_btn.setToolTip("Download")
        download_btn.setStyleSheet("""
            QPushButton {
                border: none;
                border-radius: 12px;
                background: transparent;
            }
            QPushButton:hover {
                background: #e0e0e0;
            }
        """)
        download_btn.clicked.connect(self.download_clicked.emit)
        layout.addWidget(download_btn)

        # Chip styling
        self.setStyleSheet("""
            AttachmentChip {
                background: #f0f0f0;
                border: 1px solid #e0e0e0;
                border-radius: 16px;
            }
            AttachmentChip:hover {
                background: #e8e8e8;
                border-color: #d0d0d0;
            }
        """)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _get_icon(self) -> str:
        """Get icon based on content type."""
        # Check exact matches first
        if self.content_type in self.ICONS:
            return self.ICONS[self.content_type]

        # Check prefix matches
        for prefix, icon in self.ICONS.items():
            if self.content_type.startswith(prefix):
                return icon

        return "📎"

    def _format_size(self) -> str:
        """Format file size in human readable form."""
        if self.size_bytes < 1024:
            return f"{self.size_bytes} B"
        elif self.size_bytes < 1024 * 1024:
            return f"{self.size_bytes / 1024:.1f} KB"
        else:
            return f"{self.size_bytes / (1024 * 1024):.1f} MB"

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """Handle double-click to open attachment."""
        self.clicked.emit()
        super().mouseDoubleClickEvent(event)


class AttachmentPanel(QWidget):
    """Panel displaying message attachments."""

    download_requested = Signal(object)  # Attachment
    open_requested = Signal(object)  # Attachment

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._attachments: list[Attachment] = []
        self._setup_ui()

    def _setup_ui(self) -> None:
        """Set up the panel UI."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(0)

        # Header row
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 4)

        self.header_label = QLabel("📎 Attachments")
        self.header_label.setStyleSheet("font-weight: 600; color: #444;")
        header_layout.addWidget(self.header_label)

        header_layout.addStretch()

        # Download all button
        self.download_all_btn = QPushButton("Download All")
        self.download_all_btn.setStyleSheet("""
            QPushButton {
                border: 1px solid #ccc;
                border-radius: 4px;
                padding: 4px 12px;
                background: white;
            }
            QPushButton:hover {
                background: #f0f0f0;
            }
        """)
        self.download_all_btn.clicked.connect(self._download_all)
        header_layout.addWidget(self.download_all_btn)

        layout.addLayout(header_layout)

        # Scrollable area for attachment chips
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setMaximumHeight(80)

        self.chips_container = QWidget()
        self.chips_layout = QHBoxLayout(self.chips_container)
        self.chips_layout.setContentsMargins(0, 4, 0, 0)
        self.chips_layout.setSpacing(8)
        self.chips_layout.addStretch()

        scroll.setWidget(self.chips_container)
        layout.addWidget(scroll)

        # Separator
        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.HLine)
        separator.setFrameShadow(QFrame.Shadow.Sunken)
        layout.addWidget(separator)

        # Initially hidden
        self.hide()

    def set_attachments(self, attachments: list[Attachment]) -> None:
        """Set the attachments to display.

        Args:
            attachments: List of Attachment objects (non-inline only)
        """
        self._attachments = [a for a in attachments if not a.is_inline]

        # Clear existing chips
        while self.chips_layout.count() > 1:  # Keep the stretch
            item = self.chips_layout.takeAt(0)
            widget = item.widget() if item else None
            if widget:
                widget.deleteLater()

        if not self._attachments:
            self.hide()
            return

        # Update header
        count = len(self._attachments)
        self.header_label.setText(f"📎 {count} Attachment{'s' if count > 1 else ''}")

        # Add chips
        for attachment in self._attachments:
            chip = AttachmentChip(
                filename=attachment.filename or "attachment",
                size_bytes=attachment.size_bytes,
                content_type=attachment.content_type,
            )
            chip.clicked.connect(lambda a=attachment: self.open_requested.emit(a))
            chip.download_clicked.connect(lambda a=attachment: self.download_requested.emit(a))
            self.chips_layout.insertWidget(self.chips_layout.count() - 1, chip)

        self.show()

    def _download_all(self) -> None:
        """Request download of all attachments."""
        for attachment in self._attachments:
            self.download_requested.emit(attachment)

    def clear(self) -> None:
        """Clear all attachments."""
        self._attachments = []
        while self.chips_layout.count() > 1:
            item = self.chips_layout.takeAt(0)
            widget = item.widget() if item else None
            if widget:
                widget.deleteLater()
        self.hide()


class MessageView(QWidget):
    """Combined message view with header and body."""

    # Signals for attachment actions
    attachment_download_requested = Signal(object)  # Attachment
    attachment_open_requested = Signal(object)  # Attachment

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._current_message: Message | None = None
        self._current_attachments: list[Attachment] = []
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

        # Attachments (shown below header when present)
        self.attachment_panel = AttachmentPanel()
        self.attachment_panel.download_requested.connect(self.attachment_download_requested.emit)
        self.attachment_panel.open_requested.connect(self.attachment_open_requested.emit)
        layout.addWidget(self.attachment_panel)

        # Body
        self.body = MessageBody()
        self.body.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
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
        self.attachment_panel.hide()
        self.empty_widget.hide()
        self.loading_widget.show()

    def hide_placeholder(self) -> None:
        """Hide all placeholders (for when folder is empty)."""
        self.header.hide()
        self.body.hide()
        self.attachment_panel.hide()
        self.loading_widget.hide()
        self.empty_widget.hide()

    def set_message(
        self,
        message: Message | None,
        attachments: list[Attachment] | None = None,
    ) -> None:
        """Set the message to display.

        Args:
            message: Message to display, or None to show empty state
            attachments: Optional list of attachments for the message
        """
        self._current_message = message
        self._current_attachments = attachments or []
        self._is_loading = False

        if message is None:
            self.header.hide()
            self.body.hide()
            self.attachment_panel.clear()
            self.loading_widget.hide()
            self.empty_widget.show()
            return

        self.empty_widget.hide()
        self.loading_widget.hide()
        self.header.show()
        self.body.show()

        # Update header
        self.header.set_message(message)

        # Update attachments
        if self._current_attachments:
            self.attachment_panel.set_attachments(self._current_attachments)
        else:
            self.attachment_panel.clear()

        # Update body
        self.body.set_content(message.body_html, message.body_text)

    def set_attachments(self, attachments: list[Attachment]) -> None:
        """Update the displayed attachments.

        Args:
            attachments: List of attachments for the current message
        """
        self._current_attachments = attachments
        if attachments:
            self.attachment_panel.set_attachments(attachments)
        else:
            self.attachment_panel.clear()

    def get_current_message(self) -> Message | None:
        """Get the currently displayed message."""
        return self._current_message

    def get_current_attachments(self) -> list[Attachment]:
        """Get the currently displayed attachments."""
        return self._current_attachments

    def is_loading(self) -> bool:
        """Check if currently in loading state."""
        return self._is_loading

    def clear(self) -> None:
        """Clear the message view."""
        self.set_message(None)
