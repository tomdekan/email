"""Markdown editor with vim keybindings and LanguageTool integration."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum, auto
from typing import TYPE_CHECKING

import aiohttp
import structlog

from PySide6.QtCore import Qt, Signal, QTimer, QPoint, QSize, QRect
from PySide6.QtGui import (
    QColor,
    QFont,
    QKeyEvent,
    QPainter,
    QPen,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import QPlainTextEdit, QWidget, QToolTip, QMenu, QTextEdit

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
                    self.api_url,
                    data=data,
                    timeout=aiohttp.ClientTimeout(total=10)
                ) as resp:
                    if resp.status == 401:
                        logger.warning("LanguageTool API authentication failed - check credentials")
                        return []
                    if resp.status == 403:
                        logger.warning("LanguageTool API access denied - may need premium subscription")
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

            errors.append(LanguageToolError(
                offset=match["offset"],
                length=match["length"],
                message=match.get("message", ""),
                short_message=match.get("shortMessage", ""),
                replacements=replacements,
                rule_id=rule.get("id", ""),
                rule_category=rule.get("category", {}).get("id", ""),
            ))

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
        self.code_format.setFontFamily("SF Mono, Menlo, Monaco, monospace")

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


class ErrorGutter(QWidget):
    """Gutter widget showing error indicators for each line.

    Displays colored markers in the left margin for lines containing
    spelling or grammar errors, similar to IDE error gutters.
    """

    # Gutter width in pixels
    GUTTER_WIDTH = 4

    def __init__(self, editor: "MarkdownEditor") -> None:
        super().__init__(editor)
        self._editor = editor
        self._error_lines: dict[int, str] = {}  # line_num -> error_type ("spelling" or "grammar")

    def set_error_lines(self, error_lines: dict[int, str]) -> None:
        """Set which lines have errors.

        Args:
            error_lines: Dict mapping line numbers to error type
        """
        self._error_lines = error_lines
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(self.GUTTER_WIDTH, 0)

    def paintEvent(self, event) -> None:
        """Paint error indicators in the gutter."""
        painter = QPainter(self)

        # Fill background
        painter.fillRect(event.rect(), QColor("#2d2d2d"))

        block = self._editor.firstVisibleBlock()
        block_number = block.blockNumber()
        top = int(self._editor.blockBoundingGeometry(block).translated(
            self._editor.contentOffset()).top())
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
                        0, top,
                        self.GUTTER_WIDTH, int(self._editor.blockBoundingRect(block).height()),
                        color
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

        # Set up font
        font = QFont("SF Mono, Menlo, Monaco, Consolas", 13)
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
        self._update_gutter_geometry()

        # Connect signals
        self.textChanged.connect(self._on_text_changed)
        self.blockCountChanged.connect(self._update_gutter_geometry)
        self.updateRequest.connect(self._update_gutter)

        # Enable mouse tracking for tooltips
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
        self._error_gutter.setGeometry(
            QRect(cr.left(), cr.top(), gutter_width, cr.height())
        )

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
        """Filter out errors that occur in quoted text.

        Quoted text is detected by lines starting with ">" (standard email quote format)
        or lines that are part of forwarded message headers.
        """
        if not errors:
            return errors

        # Build a set of character positions that are in quoted text
        quoted_ranges: list[tuple[int, int]] = []
        lines = text.split("\n")
        pos = 0

        in_forwarded_header = False

        for line in lines:
            line_start = pos
            line_end = pos + len(line)

            # Detect quoted lines (start with ">")
            is_quoted = line.lstrip().startswith(">")

            # Detect forwarded message header block
            if "---------- Forwarded message" in line or "-------- Original Message" in line:
                in_forwarded_header = True
            if in_forwarded_header and line.strip() == "":
                in_forwarded_header = False

            # Also skip "On ... wrote:" lines
            is_attribution = " wrote:" in line and line.strip().startswith("On ")

            if is_quoted or in_forwarded_header or is_attribution:
                quoted_ranges.append((line_start, line_end))

            pos = line_end + 1  # +1 for the newline

        # Filter errors
        def is_in_quoted(error: LanguageToolError) -> bool:
            for start, end in quoted_ranges:
                if start <= error.offset < end:
                    return True
            return False

        return [e for e in errors if not is_in_quoted(e)]

    def _update_lt_highlights(self) -> None:
        """Update the error highlighting using extraSelections.

        Styled like IDE error highlighting with:
        - Colored gutter indicator for lines with errors
        - Prominent underlines on the specific error words
        """
        selections = []
        error_lines: dict[int, str] = {}  # line_num -> error_type

        for error in self._lt_errors:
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
        """Show tooltip for errors on hover."""
        super().mouseMoveEvent(event)

        if not self._lt_enabled or not self._lt_errors:
            return

        # Get position under mouse
        cursor = self.cursorForPosition(event.pos())
        pos = cursor.position()

        error = self._get_error_at_position(pos)
        if error:
            # Build tooltip text
            tooltip = error.message
            if error.replacements:
                suggestions = ", ".join(error.replacements[:5])
                tooltip += f"\n\nSuggestions: {suggestions}"

            QToolTip.showText(event.globalPos(), tooltip, self)
        else:
            QToolTip.hideText()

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
            ignore_action = menu.addAction(f"Ignore '{self.toPlainText()[error.offset:error.end]}'")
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
                cursor.movePosition(cursor.MoveOperation.EndOfWord, cursor.MoveMode.MoveAnchor)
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
