"""Markdown editor with vim keybindings."""

from __future__ import annotations

from enum import Enum, auto
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QKeyEvent,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextDocument,
)
from PySide6.QtWidgets import QPlainTextEdit, QWidget

import re


class VimMode(Enum):
    """Vim editing modes."""

    NORMAL = auto()
    INSERT = auto()
    VISUAL = auto()
    VISUAL_LINE = auto()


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


class MarkdownEditor(QPlainTextEdit):
    """Markdown editor with vim keybindings.

    Supports:
    - Markdown syntax highlighting
    - Vim normal/insert/visual modes
    - Common vim motions (hjkl, w, b, e, 0, $, gg, G)
    - Common vim operators (d, c, y, p)
    """

    mode_changed = Signal(VimMode)
    text_modified = Signal()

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

        # Connect signals
        self.textChanged.connect(self._on_text_changed)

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
