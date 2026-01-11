"""Markdown editor with vim keybindings and LanguageTool integration."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum, auto

import aiohttp
import structlog
from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QKeyEvent,
    QPainter,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from picomail.utils.async_helper import run_async

logger = structlog.get_logger()


class VimMode(Enum):
    """Vim editing modes."""

    NORMAL = auto()
    INSERT = auto()
    VISUAL = auto()
    VISUAL_LINE = auto()


@dataclass
class LanguageToolError:
    """Represents a LanguageTool error."""

    offset: int
    length: int
    message: str
    short_message: str
    replacements: list[str]
    rule_id: str
    rule_category: str  # e.g., "TYPOS", "GRAMMAR", "STYLE"

    @property
    def is_spelling(self) -> bool:
        """Check if this is a spelling error."""
        return self.rule_category in ("TYPOS", "SPELLING")

    @property
    def end(self) -> int:
        """Get the end offset."""
        return self.offset + self.length


class LanguageToolChecker:
    """Client for LanguageTool cloud API.

    Uses the LanguageTool API (api.languagetoolplus.com for premium,
    api.languagetool.org for free tier) to check text for spelling
    and grammar errors.
    """

    # API endpoints
    FREE_API_URL = "https://api.languagetool.org/v2/check"
    PREMIUM_API_URL = "https://api.languagetoolplus.com/v2/check"

    def __init__(self) -> None:
        self._email: str | None = None
        self._api_key: str | None = None
        self._available: bool | None = None
        self._load_credentials()

    def _load_credentials(self) -> None:
        """Load credentials from keychain."""
        from picomail.platform.keychain import get_languagetool_credentials

        self._email, self._api_key = get_languagetool_credentials()

    def reload_credentials(self) -> None:
        """Reload credentials from keychain (call after settings change)."""
        self._load_credentials()

    @property
    def has_credentials(self) -> bool:
        """Check if API credentials are configured."""
        return bool(self._email and self._api_key)

    @property
    def api_url(self) -> str:
        """Get the appropriate API URL based on credentials."""
        return self.PREMIUM_API_URL if self.has_credentials else self.FREE_API_URL

    async def check_text(self, text: str, language: str = "auto") -> list[LanguageToolError]:
        """Check text for errors using LanguageTool.

        Args:
            text: The text to check
            language: Language code (e.g., "en-US") or "auto" for auto-detect

        Returns:
            List of LanguageToolError objects
        """
        if not text.strip():
            return []

        try:
            async with aiohttp.ClientSession() as session:
                data = {
                    "text": text,
                    "language": language,
                    "enabledOnly": "false",
                }

                # Add credentials if available (for premium API)
                if self.has_credentials:
                    data["username"] = self._email
                    data["apiKey"] = self._api_key

                async with session.post(
                    self.api_url, data=data, timeout=aiohttp.ClientTimeout(total=10)
                ) as resp:
                    if resp.status == 401:
                        logger.warning("LanguageTool API authentication failed - check credentials")
                        return []
                    if resp.status == 403:
                        logger.warning(
                            "LanguageTool API access denied - may need premium subscription"
                        )
                        return []
                    if resp.status != 200:
                        logger.warning("LanguageTool API error", status=resp.status)
                        return []

                    result = await resp.json()
                    return self._parse_response(result)

        except aiohttp.ClientConnectorError:
            logger.debug("LanguageTool API not reachable")
            self._available = False
            return []
        except Exception as e:
            logger.warning("LanguageTool check failed", error=str(e))
            return []

    def _parse_response(self, response: dict) -> list[LanguageToolError]:
        """Parse LanguageTool API response into error objects."""
        errors = []

        for match in response.get("matches", []):
            replacements = [r["value"] for r in match.get("replacements", [])[:10]]
            rule = match.get("rule", {})

            errors.append(
                LanguageToolError(
                    offset=match["offset"],
                    length=match["length"],
                    message=match.get("message", ""),
                    short_message=match.get("shortMessage", ""),
                    replacements=replacements,
                    rule_id=rule.get("id", ""),
                    rule_category=rule.get("category", {}).get("id", ""),
                )
            )

        return errors


class MarkdownHighlighter(QSyntaxHighlighter):
    """Syntax highlighter for Markdown."""

    def __init__(self, document: QTextDocument) -> None:
        super().__init__(document)
        self._setup_formats()
        self._setup_rules()

    def _setup_formats(self) -> None:
        """Set up text formats for different Markdown elements."""
        # Headers
        self.header_format = QTextCharFormat()
        self.header_format.setForeground(QColor("#569CD6"))
        self.header_format.setFontWeight(QFont.Weight.Bold)

        # Bold
        self.bold_format = QTextCharFormat()
        self.bold_format.setFontWeight(QFont.Weight.Bold)

        # Italic
        self.italic_format = QTextCharFormat()
        self.italic_format.setFontItalic(True)

        # Code
        self.code_format = QTextCharFormat()
        self.code_format.setForeground(QColor("#CE9178"))
        self.code_format.setFontFamily("Menlo")

        # Link
        self.link_format = QTextCharFormat()
        self.link_format.setForeground(QColor("#4EC9B0"))
        self.link_format.setFontUnderline(True)

        # List
        self.list_format = QTextCharFormat()
        self.list_format.setForeground(QColor("#D4D4D4"))

        # Quote
        self.quote_format = QTextCharFormat()
        self.quote_format.setForeground(QColor("#6A9955"))
        self.quote_format.setFontItalic(True)

    def _setup_rules(self) -> None:
        """Set up highlighting rules."""
        self.rules = [
            # Headers (# text)
            (re.compile(r"^#{1,6}\s+.+$", re.MULTILINE), self.header_format),
            # Bold (**text** or __text__)
            (re.compile(r"\*\*[^*]+\*\*|\__[^_]+\__"), self.bold_format),
            # Italic (*text* or _text_)
            (re.compile(r"(?<!\*)\*(?!\*)[^*]+\*(?!\*)"), self.italic_format),
            (re.compile(r"(?<!_)_(?!_)[^_]+_(?!_)"), self.italic_format),
            # Inline code (`code`)
            (re.compile(r"`[^`]+`"), self.code_format),
            # Code blocks (```...```)
            (re.compile(r"```[\s\S]*?```", re.MULTILINE), self.code_format),
            # Links ([text](url))
            (re.compile(r"\[[^\]]+\]\([^)]+\)"), self.link_format),
            # Lists (- item or * item or 1. item)
            (re.compile(r"^\s*[-*+]\s+", re.MULTILINE), self.list_format),
            (re.compile(r"^\s*\d+\.\s+", re.MULTILINE), self.list_format),
            # Block quotes (> text)
            (re.compile(r"^>\s+.+$", re.MULTILINE), self.quote_format),
        ]

    def highlightBlock(self, text: str) -> None:
        """Apply highlighting to a block of text."""
        for pattern, fmt in self.rules:
            for match in pattern.finditer(text):
                self.setFormat(match.start(), match.end() - match.start(), fmt)


class ErrorPopup(QFrame):
    """Popup widget for displaying LanguageTool error details.

    Shows the error message, category, and clickable suggestion buttons,
    similar to LanguageTool's native popup UI.
    """

    # Signals
    replacement_selected = Signal(object, str)  # (error, replacement)
    ignore_selected = Signal(object)  # error

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        # Make it a popup window
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)

        self._error: LanguageToolError | None = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        """Set up the popup UI."""
        self.setStyleSheet("""
            ErrorPopup {
                background-color: #2d2d2d;
                border: 1px solid #555;
                border-radius: 8px;
            }
            QLabel {
                color: #ffffff;
            }
            QPushButton {
                border: none;
                border-radius: 4px;
                padding: 6px 12px;
                font-size: 13px;
                min-width: 60px;
            }
            QPushButton#suggestion {
                background-color: #4a7dbd;
                color: white;
            }
            QPushButton#suggestion:hover {
                background-color: #5a8dcd;
            }
            QPushButton#ignore {
                background-color: #444;
                color: #ccc;
            }
            QPushButton#ignore:hover {
                background-color: #555;
            }
            QPushButton#close {
                background-color: transparent;
                color: #888;
                font-size: 16px;
                min-width: 24px;
                padding: 2px;
            }
            QPushButton#close:hover {
                color: #fff;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)

        # Header row with category and close button
        header = QHBoxLayout()
        header.setSpacing(8)

        self.category_label = QLabel("Style")
        self.category_label.setStyleSheet("color: #888; font-size: 12px;")
        header.addWidget(self.category_label)

        header.addStretch()

        close_btn = QPushButton("×")
        close_btn.setObjectName("close")
        close_btn.setFixedSize(24, 24)
        close_btn.clicked.connect(self.hide)
        header.addWidget(close_btn)

        layout.addLayout(header)

        # Message
        self.message_label = QLabel()
        self.message_label.setWordWrap(True)
        self.message_label.setStyleSheet("font-size: 13px; line-height: 1.4;")
        self.message_label.setMaximumWidth(350)
        layout.addWidget(self.message_label)

        # Suggestions container
        self.suggestions_widget = QWidget()
        self.suggestions_layout = QHBoxLayout(self.suggestions_widget)
        self.suggestions_layout.setContentsMargins(0, 4, 0, 0)
        self.suggestions_layout.setSpacing(6)
        layout.addWidget(self.suggestions_widget)

        # Flow layout for wrapping suggestions
        self.suggestions_flow = QWidget()
        self.suggestions_flow_layout = QVBoxLayout(self.suggestions_flow)
        self.suggestions_flow_layout.setContentsMargins(0, 0, 0, 0)
        self.suggestions_flow_layout.setSpacing(6)
        layout.addWidget(self.suggestions_flow)

        self.setMinimumWidth(200)
        self.setMaximumWidth(400)

    def show_error(self, error: LanguageToolError, global_pos: QPoint) -> None:
        """Show the popup for a specific error.

        Args:
            error: The LanguageTool error to display
            global_pos: Global screen position to show popup at
        """
        self._error = error

        # Set category
        category = error.rule_category.replace("_", " ").title()
        if error.is_spelling:
            category = "Spelling"
        self.category_label.setText(category)

        # Set message
        self.message_label.setText(error.message)

        # Clear old suggestions
        self._clear_suggestions()

        # Add suggestion buttons (in rows to wrap)
        suggestions = error.replacements[:6]  # Limit to 6 suggestions
        if suggestions:
            row_layout = QHBoxLayout()
            row_layout.setSpacing(6)

            for i, suggestion in enumerate(suggestions):
                btn = QPushButton(suggestion)
                btn.setObjectName("suggestion")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda checked, s=suggestion: self._on_suggestion_clicked(s))
                row_layout.addWidget(btn)

                # Start new row after 3 buttons
                if (i + 1) % 3 == 0 and i < len(suggestions) - 1:
                    row_layout.addStretch()
                    self.suggestions_flow_layout.addLayout(row_layout)
                    row_layout = QHBoxLayout()
                    row_layout.setSpacing(6)

            # Add ignore button to last row
            ignore_btn = QPushButton("Ignore")
            ignore_btn.setObjectName("ignore")
            ignore_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            ignore_btn.clicked.connect(self._on_ignore_clicked)
            row_layout.addWidget(ignore_btn)
            row_layout.addStretch()
            self.suggestions_flow_layout.addLayout(row_layout)
        else:
            # Just ignore button if no suggestions
            row_layout = QHBoxLayout()
            ignore_btn = QPushButton("Ignore")
            ignore_btn.setObjectName("ignore")
            ignore_btn.clicked.connect(self._on_ignore_clicked)
            row_layout.addWidget(ignore_btn)
            row_layout.addStretch()
            self.suggestions_flow_layout.addLayout(row_layout)

        # Adjust size and position
        self.adjustSize()

        # Position popup below the click point, adjust if off screen
        screen = self.screen().geometry() if self.screen() else None
        popup_rect = self.geometry()
        popup_rect.moveTopLeft(global_pos + QPoint(0, 5))

        if screen:
            # Keep popup on screen
            if popup_rect.right() > screen.right():
                popup_rect.moveRight(screen.right() - 10)
            if popup_rect.bottom() > screen.bottom():
                popup_rect.moveBottom(global_pos.y() - 5)

        self.move(popup_rect.topLeft())
        self.show()
        self.raise_()

    def _clear_suggestions(self) -> None:
        """Clear all suggestion buttons."""
        while self.suggestions_flow_layout.count():
            item = self.suggestions_flow_layout.takeAt(0)
            if item.layout():
                while item.layout().count():
                    child = item.layout().takeAt(0)
                    if child.widget():
                        child.widget().deleteLater()

    def _on_suggestion_clicked(self, suggestion: str) -> None:
        """Handle suggestion button click."""
        if self._error:
            self.replacement_selected.emit(self._error, suggestion)
        self.hide()

    def _on_ignore_clicked(self) -> None:
        """Handle ignore button click."""
        if self._error:
            self.ignore_selected.emit(self._error)
        self.hide()


class ErrorGutter(QWidget):
    """Gutter widget showing error indicators for each line.

    Displays colored markers in the left margin for lines containing
    spelling or grammar errors, similar to IDE error gutters.
    """

    # Signal emitted when a line indicator is clicked
    line_clicked = Signal(int, QPoint)  # line_number, global_pos

    # Gutter width in pixels
    GUTTER_WIDTH = 4

    def __init__(self, editor: MarkdownEditor) -> None:
        super().__init__(editor)
        self._editor = editor
        self._error_lines: dict[int, str] = {}  # line_num -> error_type ("spelling" or "grammar")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_error_lines(self, error_lines: dict[int, str]) -> None:
        """Set which lines have errors.

        Args:
            error_lines: Dict mapping line numbers to error type
        """
        self._error_lines = error_lines
        self.update()

    def mousePressEvent(self, event) -> None:
        """Handle click on gutter to show error popup."""
        if event.button() != Qt.MouseButton.LeftButton:
            return

        # Find which line was clicked
        block = self._editor.firstVisibleBlock()
        block_number = block.blockNumber()
        top = int(
            self._editor.blockBoundingGeometry(block).translated(self._editor.contentOffset()).top()
        )
        bottom = top + int(self._editor.blockBoundingRect(block).height())

        y = event.pos().y()

        while block.isValid():
            if top <= y < bottom:
                # Found the clicked line
                if block_number in self._error_lines:
                    self.line_clicked.emit(block_number, event.globalPos())
                return

            block = block.next()
            top = bottom
            bottom = top + int(self._editor.blockBoundingRect(block).height())
            block_number += 1

    def sizeHint(self) -> QSize:
        return QSize(self.GUTTER_WIDTH, 0)

    def paintEvent(self, event) -> None:
        """Paint error indicators in the gutter."""
        painter = QPainter(self)

        # Fill background
        painter.fillRect(event.rect(), QColor("#2d2d2d"))

        block = self._editor.firstVisibleBlock()
        block_number = block.blockNumber()
        top = int(
            self._editor.blockBoundingGeometry(block).translated(self._editor.contentOffset()).top()
        )
        bottom = top + int(self._editor.blockBoundingRect(block).height())

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                line_num = block_number

                if line_num in self._error_lines:
                    error_type = self._error_lines[line_num]

                    # Choose color based on error type
                    if error_type == "spelling":
                        color = QColor("#ff4444")  # Red for spelling
                    else:
                        color = QColor("#ffaa00")  # Orange for grammar

                    # Draw a colored bar for this line
                    painter.fillRect(
                        0,
                        top,
                        self.GUTTER_WIDTH,
                        int(self._editor.blockBoundingRect(block).height()),
                        color,
                    )

            block = block.next()
            top = bottom
            bottom = top + int(self._editor.blockBoundingRect(block).height())
            block_number += 1

        painter.end()


class MarkdownEditor(QPlainTextEdit):
    """Markdown editor with vim keybindings and LanguageTool integration.

    Supports:
    - Markdown syntax highlighting
    - Vim normal/insert/visual modes
    - Common vim motions (hjkl, w, b, e, 0, $, gg, G)
    - Common vim operators (d, c, y, p)
    - Inline spell/grammar checking via LanguageTool
    """

    mode_changed = Signal(VimMode)
    text_modified = Signal()

    # Debounce delay for LanguageTool checks (milliseconds)
    LT_CHECK_DELAY = 500

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        # Set up font (Menlo is always available on macOS)
        font = QFont("Menlo", 13)
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.setFont(font)

        # Enable line wrapping
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)

        # Set up syntax highlighting
        self._highlighter = MarkdownHighlighter(self.document())

        # Vim mode state
        self._vim_enabled = True
        self._mode = VimMode.INSERT  # Start in insert mode for convenience
        self._pending_operator = ""
        self._pending_text_object = ""  # For iw, aw text objects
        self._pending_count = ""
        self._register = ""  # Yank register

        # Visual mode anchor
        self._visual_anchor = 0

        # LanguageTool integration
        self._lt_checker = LanguageToolChecker()
        self._lt_errors: list[LanguageToolError] = []
        self._lt_enabled = True
        self._lt_check_timer = QTimer(self)
        self._lt_check_timer.setSingleShot(True)
        self._lt_check_timer.setInterval(self.LT_CHECK_DELAY)
        self._lt_check_timer.timeout.connect(self._run_lt_check)
        self._lt_last_text = ""

        # Error gutter (IDE-style line indicators)
        self._error_gutter = ErrorGutter(self)
        self._error_gutter.line_clicked.connect(self._on_gutter_line_clicked)
        self._update_gutter_geometry()

        # Error popup (click to show)
        self._error_popup = ErrorPopup()
        self._error_popup.replacement_selected.connect(self._apply_replacement)
        self._error_popup.ignore_selected.connect(self._ignore_error)

        # Connect signals
        self.textChanged.connect(self._on_text_changed)
        self.blockCountChanged.connect(self._update_gutter_geometry)
        self.updateRequest.connect(self._update_gutter)

        # Enable mouse tracking for cursor changes on errors
        self.setMouseTracking(True)

        # Set up context menu
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

        # Enable accessibility for macOS assistive technologies
        self.setAccessibleName("Message Body")
        self.setAccessibleDescription("Email message composition area")

    def _update_gutter_geometry(self) -> None:
        """Update the gutter widget geometry."""
        gutter_width = ErrorGutter.GUTTER_WIDTH
        self.setViewportMargins(gutter_width, 0, 0, 0)
        cr = self.contentsRect()
        self._error_gutter.setGeometry(QRect(cr.left(), cr.top(), gutter_width, cr.height()))

    def _update_gutter(self, rect: QRect, dy: int) -> None:
        """Update gutter when editor scrolls or content changes."""
        if dy:
            self._error_gutter.scroll(0, dy)
        else:
            self._error_gutter.update(0, rect.y(), self._error_gutter.width(), rect.height())

    def resizeEvent(self, event) -> None:
        """Handle resize to update gutter geometry."""
        super().resizeEvent(event)
        self._update_gutter_geometry()

    @property
    def vim_enabled(self) -> bool:
        return self._vim_enabled

    @vim_enabled.setter
    def vim_enabled(self, value: bool) -> None:
        self._vim_enabled = value
        if not value:
            self._mode = VimMode.INSERT

    @property
    def mode(self) -> VimMode:
        return self._mode

    def set_mode(self, mode: VimMode) -> None:
        """Set the current vim mode."""
        if self._mode != mode:
            self._mode = mode
            self.mode_changed.emit(mode)

            # Handle visual mode
            if mode == VimMode.VISUAL:
                self._visual_anchor = self.textCursor().position()

    def _on_text_changed(self) -> None:
        """Handle text changes."""
        self.text_modified.emit()

        # Trigger LanguageTool check (debounced)
        if self._lt_enabled:
            self._lt_check_timer.start()

    # -------------------- LanguageTool Integration --------------------

    @property
    def languagetool_enabled(self) -> bool:
        """Check if LanguageTool checking is enabled."""
        return self._lt_enabled

    @languagetool_enabled.setter
    def languagetool_enabled(self, value: bool) -> None:
        """Enable or disable LanguageTool checking."""
        self._lt_enabled = value
        if not value:
            self._lt_errors = []
            self._update_lt_highlights()

    def _run_lt_check(self) -> None:
        """Run LanguageTool check (called by debounce timer)."""
        text = self.toPlainText()

        # Skip if text hasn't changed
        if text == self._lt_last_text:
            return

        self._lt_last_text = text
        run_async(self._do_lt_check(text))

    async def _do_lt_check(self, text: str) -> None:
        """Perform async LanguageTool check."""
        errors = await self._lt_checker.check_text(text)

        # Filter out errors in quoted text (lines starting with ">")
        # This ignores spelling errors in earlier email threads
        errors = self._filter_quoted_errors(text, errors)

        self._lt_errors = errors
        self._update_lt_highlights()

    def _filter_quoted_errors(
        self, text: str, errors: list[LanguageToolError]
    ) -> list[LanguageToolError]:
        """Filter out errors that occur in quoted/replied text.

        Excludes:
        - Everything after an attribution line like "On January 10, 2026 at 14:34, X wrote:"
        - Forwarded message blocks
        - Lines starting with ">" (standard email quote format)
        """
        if not errors:
            return errors

        # Find the start of quoted content (attribution line)
        # Matches patterns like:
        #   "On January 10, 2026 at 14:34, Name <email> wrote:"
        #   "On 10 Jan 2026, at 14:22, Name wrote:"
        #   "On Mon, Jan 10, 2026 at 2:34 PM Name wrote:"
        attribution_pattern = re.compile(r"^On\s+.+?\s+wrote:\s*$", re.MULTILINE | re.IGNORECASE)

        # Find forwarded message markers
        forward_pattern = re.compile(
            r"^-{5,}\s*(Forwarded message|Original Message)\s*-{0,}", re.MULTILINE | re.IGNORECASE
        )

        # Find the earliest marker that starts quoted content
        quoted_start = len(text)  # Default: nothing is quoted

        # Check for attribution line
        attr_match = attribution_pattern.search(text)
        if attr_match:
            quoted_start = min(quoted_start, attr_match.start())

        # Check for forwarded message marker
        fwd_match = forward_pattern.search(text)
        if fwd_match:
            quoted_start = min(quoted_start, fwd_match.start())

        # Filter out errors that are in the quoted section (after attribution)
        # or on lines starting with ">"
        def is_excluded(error: LanguageToolError) -> bool:
            # Everything after the attribution/forward line is excluded
            if error.offset >= quoted_start:
                return True

            # Also exclude individual quoted lines (starting with ">")
            # Find the line containing this error
            line_start = text.rfind("\n", 0, error.offset) + 1
            line_end = text.find("\n", error.offset)
            if line_end == -1:
                line_end = len(text)
            line = text[line_start:line_end]

            if line.lstrip().startswith(">"):
                return True

            return False

        return [e for e in errors if not is_excluded(e)]

    def _update_lt_highlights(self) -> None:
        """Update the error highlighting using extraSelections.

        Styled like IDE error highlighting with:
        - Colored gutter indicator for lines with errors
        - Prominent underlines on the specific error words
        """
        selections = []
        error_lines: dict[int, str] = {}  # line_num -> error_type
        doc_length = len(self.toPlainText())

        for error in self._lt_errors:
            # Skip errors that are now out of bounds (text changed since check)
            if error.offset >= doc_length or error.end > doc_length:
                continue

            # Word-level underline highlight
            selection = QTextEdit.ExtraSelection()

            cursor = QTextCursor(self.document())
            cursor.setPosition(error.offset)
            cursor.setPosition(error.offset + error.length, QTextCursor.MoveMode.KeepAnchor)
            selection.cursor = cursor

            # Track which line this error is on (spelling takes priority for gutter color)
            line_num = cursor.block().blockNumber()
            if line_num not in error_lines or error.is_spelling:
                error_lines[line_num] = "spelling" if error.is_spelling else "grammar"

            # Prominent underline styling
            fmt = QTextCharFormat()
            if error.is_spelling:
                # Red for spelling errors
                fmt.setUnderlineStyle(QTextCharFormat.UnderlineStyle.SingleUnderline)
                fmt.setUnderlineColor(QColor("#ff4444"))
                fmt.setFontUnderline(True)
            else:
                # Orange for grammar/style warnings
                fmt.setUnderlineStyle(QTextCharFormat.UnderlineStyle.SingleUnderline)
                fmt.setUnderlineColor(QColor("#ffaa00"))
                fmt.setFontUnderline(True)

            selection.format = fmt
            selections.append(selection)

        # Update gutter with error line indicators
        self._error_gutter.set_error_lines(error_lines)

        self.setExtraSelections(selections)

    def _get_error_at_position(self, pos: int) -> LanguageToolError | None:
        """Get the error at a given text position."""
        for error in self._lt_errors:
            if error.offset <= pos < error.end:
                return error
        return None

    def _get_error_at_cursor(self, cursor: QTextCursor) -> LanguageToolError | None:
        """Get the error at the cursor position."""
        return self._get_error_at_position(cursor.position())

    def mouseMoveEvent(self, event) -> None:
        """Change cursor to pointing hand when hovering over errors."""
        super().mouseMoveEvent(event)

        if not self._lt_enabled or not self._lt_errors:
            self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
            return

        # Get position under mouse
        cursor = self.cursorForPosition(event.pos())
        pos = cursor.position()

        error = self._get_error_at_position(pos)
        if error:
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.viewport().setCursor(Qt.CursorShape.IBeamCursor)

    def mousePressEvent(self, event) -> None:
        """Handle click to show error popup."""
        if event.button() == Qt.MouseButton.LeftButton and self._lt_enabled and self._lt_errors:
            # Check if clicking on an error
            cursor = self.cursorForPosition(event.pos())
            pos = cursor.position()
            error = self._get_error_at_position(pos)

            if error:
                # Show error popup at click position
                self._error_popup.show_error(error, event.globalPos())
                return

        # Default behavior for other clicks
        super().mousePressEvent(event)

    def _on_gutter_line_clicked(self, line_number: int, global_pos: QPoint) -> None:
        """Handle click on gutter line indicator to show first error on that line."""
        # Find the first error on this line
        for error in self._lt_errors:
            cursor = QTextCursor(self.document())
            cursor.setPosition(error.offset)
            if cursor.block().blockNumber() == line_number:
                self._error_popup.show_error(error, global_pos)
                return

    def _show_context_menu(self, pos: QPoint) -> None:
        """Show context menu with spelling suggestions."""
        cursor = self.cursorForPosition(pos)
        error = self._get_error_at_cursor(cursor)

        menu = QMenu(self)

        if error and error.replacements:
            # Add suggestions at the top
            for replacement in error.replacements[:10]:
                action = menu.addAction(replacement)
                action.setData(("replace", error, replacement))
                action.triggered.connect(
                    lambda checked, r=replacement, e=error: self._apply_replacement(e, r)
                )

            menu.addSeparator()

            # Add "Ignore" option
            ignore_action = menu.addAction(
                f"Ignore '{self.toPlainText()[error.offset : error.end]}'"
            )
            ignore_action.triggered.connect(lambda: self._ignore_error(error))

            menu.addSeparator()

        # Add standard context menu actions
        menu.addAction("Cut", self.cut, "Ctrl+X")
        menu.addAction("Copy", self.copy, "Ctrl+C")
        menu.addAction("Paste", self.paste, "Ctrl+V")
        menu.addSeparator()
        menu.addAction("Select All", self.selectAll, "Ctrl+A")

        menu.exec(self.mapToGlobal(pos))

    def _apply_replacement(self, error: LanguageToolError, replacement: str) -> None:
        """Apply a spelling/grammar replacement."""
        cursor = QTextCursor(self.document())
        cursor.setPosition(error.offset)
        cursor.setPosition(error.offset + error.length, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(replacement)

        # Remove this error from the list (positions will be rechecked on next change)
        if error in self._lt_errors:
            self._lt_errors.remove(error)
            self._update_lt_highlights()

    def _ignore_error(self, error: LanguageToolError) -> None:
        """Ignore an error (remove from current list)."""
        if error in self._lt_errors:
            self._lt_errors.remove(error)
            self._update_lt_highlights()

    # -------------------- Vim Keybindings --------------------

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Handle key press events with vim keybindings."""
        if not self._vim_enabled:
            super().keyPressEvent(event)
            return

        key = event.key()
        text = event.text()
        modifiers = event.modifiers()

        # Handle Escape - always go to normal mode
        if key == Qt.Key.Key_Escape:
            self.set_mode(VimMode.NORMAL)
            self._pending_operator = ""
            self._pending_text_object = ""
            self._pending_count = ""
            return

        # Insert mode - pass through most keys
        if self._mode == VimMode.INSERT:
            if key == Qt.Key.Key_Escape:
                self.set_mode(VimMode.NORMAL)
            else:
                super().keyPressEvent(event)
            return

        # Normal mode
        if self._mode == VimMode.NORMAL:
            self._handle_normal_mode(key, text, modifiers)
            return

        # Visual mode
        if self._mode in (VimMode.VISUAL, VimMode.VISUAL_LINE):
            self._handle_visual_mode(key, text, modifiers)
            return

    def _handle_normal_mode(self, key: int, text: str, modifiers) -> None:
        """Handle key press in normal mode."""
        cursor = self.textCursor()

        # Count prefix (1-9 to start, 0-9 to continue)
        if text.isdigit() and (self._pending_count or text != "0"):
            self._pending_count += text
            return

        count = int(self._pending_count) if self._pending_count else 1
        self._pending_count = ""

        # Handle pending operator + motion/text-object (must come before single-key commands)
        if self._pending_operator in ("d", "c", "y"):
            handled = self._handle_operator_pending(text, cursor, count)
            if handled:
                return

        # Handle inner/a text objects: iw, aw
        if self._pending_text_object in ("i", "a") and self._pending_operator in ("d", "c", "y"):
            handled = self._handle_text_object(text, cursor)
            if handled:
                return

        # Movement keys
        if text == "h":
            cursor.movePosition(cursor.MoveOperation.Left, cursor.MoveMode.MoveAnchor, count)
            self.setTextCursor(cursor)
            return

        if text == "j":
            cursor.movePosition(cursor.MoveOperation.Down, cursor.MoveMode.MoveAnchor, count)
            self.setTextCursor(cursor)
            return

        if text == "k":
            cursor.movePosition(cursor.MoveOperation.Up, cursor.MoveMode.MoveAnchor, count)
            self.setTextCursor(cursor)
            return

        if text == "l":
            cursor.movePosition(cursor.MoveOperation.Right, cursor.MoveMode.MoveAnchor, count)
            self.setTextCursor(cursor)
            return

        if text == "w":
            for _ in range(count):
                cursor.movePosition(cursor.MoveOperation.NextWord, cursor.MoveMode.MoveAnchor)
            self.setTextCursor(cursor)
            return

        if text == "b":
            for _ in range(count):
                cursor.movePosition(cursor.MoveOperation.PreviousWord, cursor.MoveMode.MoveAnchor)
            self.setTextCursor(cursor)
            return

        if text == "e":
            for _ in range(count):
                # Vim 'e': move to end of word, skipping whitespace if needed
                doc = self.document()
                pos = cursor.position()
                text_len = doc.characterCount() - 1

                # Skip whitespace first
                while pos < text_len and doc.characterAt(pos).isspace():
                    pos += 1

                # Now move to end of word
                if pos < text_len:
                    cursor.setPosition(pos)
                    # Move through word characters to find end
                    while pos < text_len:
                        next_char = doc.characterAt(pos)
                        if next_char.isspace():
                            break
                        pos += 1
                    # Position at last char of word (not after it)
                    if pos > cursor.position():
                        cursor.setPosition(pos - 1)

            self.setTextCursor(cursor)
            return

        if text == "0":
            cursor.movePosition(cursor.MoveOperation.StartOfLine, cursor.MoveMode.MoveAnchor)
            self.setTextCursor(cursor)
            return

        if text == "$":
            cursor.movePosition(cursor.MoveOperation.EndOfLine, cursor.MoveMode.MoveAnchor)
            self.setTextCursor(cursor)
            return

        if text == "^":
            cursor.movePosition(cursor.MoveOperation.StartOfLine, cursor.MoveMode.MoveAnchor)
            # Move to first non-whitespace
            line = cursor.block().text()
            indent = len(line) - len(line.lstrip())
            cursor.movePosition(cursor.MoveOperation.Right, cursor.MoveMode.MoveAnchor, indent)
            self.setTextCursor(cursor)
            return

        # Mode switching
        if text == "i":
            self.set_mode(VimMode.INSERT)
            return

        if text == "I":
            cursor.movePosition(cursor.MoveOperation.StartOfLine, cursor.MoveMode.MoveAnchor)
            line = cursor.block().text()
            indent = len(line) - len(line.lstrip())
            cursor.movePosition(cursor.MoveOperation.Right, cursor.MoveMode.MoveAnchor, indent)
            self.setTextCursor(cursor)
            self.set_mode(VimMode.INSERT)
            return

        if text == "a":
            cursor.movePosition(cursor.MoveOperation.Right, cursor.MoveMode.MoveAnchor)
            self.setTextCursor(cursor)
            self.set_mode(VimMode.INSERT)
            return

        if text == "A":
            cursor.movePosition(cursor.MoveOperation.EndOfLine, cursor.MoveMode.MoveAnchor)
            self.setTextCursor(cursor)
            self.set_mode(VimMode.INSERT)
            return

        if text == "o":
            cursor.movePosition(cursor.MoveOperation.EndOfLine, cursor.MoveMode.MoveAnchor)
            self.setTextCursor(cursor)
            self.insertPlainText("\n")
            self.set_mode(VimMode.INSERT)
            return

        if text == "O":
            cursor.movePosition(cursor.MoveOperation.StartOfLine, cursor.MoveMode.MoveAnchor)
            self.setTextCursor(cursor)
            self.insertPlainText("\n")
            cursor.movePosition(cursor.MoveOperation.Up, cursor.MoveMode.MoveAnchor)
            self.setTextCursor(cursor)
            self.set_mode(VimMode.INSERT)
            return

        # Visual mode
        if text == "v":
            self.set_mode(VimMode.VISUAL)
            return

        if text == "V":
            self.set_mode(VimMode.VISUAL_LINE)
            cursor.movePosition(cursor.MoveOperation.StartOfLine, cursor.MoveMode.MoveAnchor)
            self._visual_anchor = cursor.position()
            cursor.movePosition(cursor.MoveOperation.EndOfLine, cursor.MoveMode.KeepAnchor)
            self.setTextCursor(cursor)
            return

        # Document movement
        if text == "G":
            cursor.movePosition(cursor.MoveOperation.End, cursor.MoveMode.MoveAnchor)
            self.setTextCursor(cursor)
            return

        if text == "g":
            self._pending_operator = "g"
            return

        if self._pending_operator == "g" and text == "g":
            cursor.movePosition(cursor.MoveOperation.Start, cursor.MoveMode.MoveAnchor)
            self.setTextCursor(cursor)
            self._pending_operator = ""
            return

        # Delete operations
        if text == "x":
            cursor.deleteChar()
            return

        if text == "X":
            cursor.deletePreviousChar()
            return

        # D - delete to end of line
        if text == "D":
            cursor.movePosition(cursor.MoveOperation.EndOfLine, cursor.MoveMode.KeepAnchor)
            self._register = cursor.selectedText()
            cursor.removeSelectedText()
            return

        # C - change to end of line
        if text == "C":
            cursor.movePosition(cursor.MoveOperation.EndOfLine, cursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
            self.set_mode(VimMode.INSERT)
            return

        if text == "d":
            if self._pending_operator == "d":
                # dd - delete line
                cursor.movePosition(cursor.MoveOperation.StartOfLine, cursor.MoveMode.MoveAnchor)
                cursor.movePosition(cursor.MoveOperation.Down, cursor.MoveMode.KeepAnchor, count)
                self._register = cursor.selectedText()
                cursor.removeSelectedText()
                self._pending_operator = ""
            else:
                self._pending_operator = "d"
            return

        # Yank
        if text == "y":
            if self._pending_operator == "y":
                # yy - yank line
                cursor.movePosition(cursor.MoveOperation.StartOfLine, cursor.MoveMode.MoveAnchor)
                cursor.movePosition(cursor.MoveOperation.Down, cursor.MoveMode.KeepAnchor, count)
                self._register = cursor.selectedText()
                cursor.clearSelection()
                self.setTextCursor(cursor)
                self._pending_operator = ""
            else:
                self._pending_operator = "y"
            return

        # Paste
        if text == "p":
            if self._register:
                cursor.movePosition(cursor.MoveOperation.Right, cursor.MoveMode.MoveAnchor)
                cursor.insertText(self._register)
            return

        if text == "P":
            if self._register:
                cursor.insertText(self._register)
            return

        # Change
        if text == "c":
            if self._pending_operator == "c":
                # cc - change line
                cursor.movePosition(cursor.MoveOperation.StartOfLine, cursor.MoveMode.MoveAnchor)
                cursor.movePosition(cursor.MoveOperation.EndOfLine, cursor.MoveMode.KeepAnchor)
                cursor.removeSelectedText()
                self._pending_operator = ""
                self.set_mode(VimMode.INSERT)
            else:
                self._pending_operator = "c"
            return

        # Undo/Redo
        if text == "u":
            self.undo()
            return

        if modifiers == Qt.KeyboardModifier.ControlModifier and text == "r":
            self.redo()
            return

    def _handle_operator_pending(self, text: str, cursor: QTextCursor, count: int) -> bool:
        """Handle keys when an operator (d, c, y) is pending. Returns True if handled."""
        op = self._pending_operator

        # dw/cw/yw - operator + word motion
        if text == "w":
            self._pending_operator = ""
            cursor.movePosition(cursor.MoveOperation.NextWord, cursor.MoveMode.KeepAnchor)
            self._register = cursor.selectedText()
            if op in ("d", "c"):
                cursor.removeSelectedText()
            else:
                cursor.clearSelection()
                self.setTextCursor(cursor)
            if op == "c":
                self.set_mode(VimMode.INSERT)
            return True

        # di*/ci*/yi* - "inner" text objects
        if text == "i":
            self._pending_text_object = "i"
            return True

        # da*/ca*/ya* - "a" text objects (includes surrounding)
        if text == "a":
            self._pending_text_object = "a"
            return True

        # Operator not completed - reset
        self._pending_operator = ""
        return False

    def _handle_text_object(self, text: str, cursor: QTextCursor) -> bool:
        """Handle text object completion (iw, aw). Returns True if handled."""
        obj_type = self._pending_text_object
        op = self._pending_operator

        if text == "w":
            self._pending_operator = ""
            self._pending_text_object = ""

            # Select word under cursor
            cursor.select(cursor.SelectionType.WordUnderCursor)

            if obj_type == "a":
                # "a word" includes trailing space
                start = cursor.selectionStart()
                end = cursor.selectionEnd()
                doc = self.document()
                if end < doc.characterCount() - 1:
                    next_char = doc.characterAt(end)
                    if next_char == " ":
                        cursor.setPosition(start)
                        cursor.setPosition(end + 1, cursor.MoveMode.KeepAnchor)

            self._register = cursor.selectedText()
            if op in ("d", "c"):
                cursor.removeSelectedText()
            else:
                cursor.clearSelection()
                self.setTextCursor(cursor)
            if op == "c":
                self.set_mode(VimMode.INSERT)
            return True

        # Unknown text object - reset
        self._pending_operator = ""
        self._pending_text_object = ""
        return False

    def _handle_visual_mode(self, key: int, text: str, modifiers) -> None:
        """Handle key press in visual mode."""
        cursor = self.textCursor()

        # Movement extends selection
        if text == "h":
            cursor.movePosition(cursor.MoveOperation.Left, cursor.MoveMode.KeepAnchor)
            self.setTextCursor(cursor)
            return

        if text == "j":
            cursor.movePosition(cursor.MoveOperation.Down, cursor.MoveMode.KeepAnchor)
            self.setTextCursor(cursor)
            return

        if text == "k":
            cursor.movePosition(cursor.MoveOperation.Up, cursor.MoveMode.KeepAnchor)
            self.setTextCursor(cursor)
            return

        if text == "l":
            cursor.movePosition(cursor.MoveOperation.Right, cursor.MoveMode.KeepAnchor)
            self.setTextCursor(cursor)
            return

        if text == "w":
            cursor.movePosition(cursor.MoveOperation.NextWord, cursor.MoveMode.KeepAnchor)
            self.setTextCursor(cursor)
            return

        if text == "b":
            cursor.movePosition(cursor.MoveOperation.PreviousWord, cursor.MoveMode.KeepAnchor)
            self.setTextCursor(cursor)
            return

        # Delete selection
        if text == "d" or text == "x":
            self._register = cursor.selectedText()
            cursor.removeSelectedText()
            self.set_mode(VimMode.NORMAL)
            return

        # Yank selection
        if text == "y":
            self._register = cursor.selectedText()
            cursor.clearSelection()
            self.setTextCursor(cursor)
            self.set_mode(VimMode.NORMAL)
            return

        # Change selection
        if text == "c":
            cursor.removeSelectedText()
            self.set_mode(VimMode.INSERT)
            return

        # Exit visual mode
        if key == Qt.Key.Key_Escape or text == "v":
            cursor.clearSelection()
            self.setTextCursor(cursor)
            self.set_mode(VimMode.NORMAL)
            return

    def get_mode_text(self) -> str:
        """Get display text for current mode."""
        mode_names = {
            VimMode.NORMAL: "NORMAL",
            VimMode.INSERT: "INSERT",
            VimMode.VISUAL: "VISUAL",
            VimMode.VISUAL_LINE: "V-LINE",
        }
        return mode_names.get(self._mode, "UNKNOWN")

    def get_cursor_info(self) -> str:
        """Get cursor position info."""
        cursor = self.textCursor()
        line = cursor.blockNumber() + 1
        col = cursor.columnNumber() + 1
        return f"Line {line}, Col {col}"
