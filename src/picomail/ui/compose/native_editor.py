"""Native macOS NSTextView editor for full Accessibility API support.

This editor uses native NSTextView via PyObjC, which guarantees compatibility
with macOS assistive technologies like LanguageTool Desktop, VoiceOver, etc.
"""

from __future__ import annotations

import re
from enum import Enum, auto
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QTimer, Signal, Qt
from PySide6.QtGui import QWindow
from PySide6.QtWidgets import QWidget, QVBoxLayout

import objc
from AppKit import (
    NSTextView,
    NSScrollView,
    NSFont,
    NSFontManager,
    NSMakeRange,
    NSBezelBorder,
    NSViewWidthSizable,
    NSViewHeightSizable,
    NSColor,
    NSBackgroundColorAttributeName,
    NSForegroundColorAttributeName,
    NSFontAttributeName,
    NSUnderlineStyleAttributeName,
    NSUnderlineStyleSingle,
)
from Foundation import (
    NSObject,
    NSNotificationCenter,
    NSString,
    NSMutableDictionary,
    NSRange,
)

import structlog

logger = structlog.get_logger()


class VimMode(Enum):
    """Vim editing modes."""

    NORMAL = auto()
    INSERT = auto()
    VISUAL = auto()
    VISUAL_LINE = auto()


# Markdown highlighting colors (matching the Qt version)
COLORS = {
    "header": NSColor.colorWithCalibratedRed_green_blue_alpha_(0.337, 0.612, 0.839, 1.0),  # #569CD6
    "bold": NSColor.blackColor(),
    "italic": NSColor.blackColor(),
    "code": NSColor.colorWithCalibratedRed_green_blue_alpha_(0.808, 0.569, 0.471, 1.0),  # #CE9178
    "link": NSColor.colorWithCalibratedRed_green_blue_alpha_(0.306, 0.788, 0.690, 1.0),  # #4EC9B0
    "list": NSColor.colorWithCalibratedRed_green_blue_alpha_(0.831, 0.831, 0.831, 1.0),  # #D4D4D4
    "quote": NSColor.colorWithCalibratedRed_green_blue_alpha_(0.416, 0.600, 0.333, 1.0),  # #6A9955
}


class TextViewDelegate(NSObject):
    """Delegate for NSTextView to handle text changes and key events."""

    def initWithCallback_(self, callback: Callable[[], None]):
        self = objc.super(TextViewDelegate, self).init()
        if self is None:
            return None
        self._callback = callback
        self._key_handler = None
        return self

    def setKeyHandler_(self, handler: Callable[[str, int, int], bool]):
        """Set the key event handler."""
        self._key_handler = handler

    def textDidChange_(self, notification):
        """Called when text changes."""
        if self._callback:
            self._callback()

    def textView_doCommandBySelector_(self, textView, selector) -> bool:
        """Handle commands - return True to indicate we handled it."""
        return False

    def textView_shouldChangeTextInRange_replacementString_(
        self, textView, affectedCharRange, replacementString
    ) -> bool:
        """Allow or deny text changes."""
        return True


class NativeTextEditor(QWidget):
    """Native macOS text editor using NSTextView.

    This provides full macOS Accessibility API support, enabling
    LanguageTool Desktop and other assistive technologies to work
    with the editor.

    Supports:
    - Markdown syntax highlighting
    - Vim normal/insert/visual modes
    - Common vim motions and operators
    """

    mode_changed = Signal(object)  # VimMode
    text_modified = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        # Vim mode state
        self._vim_enabled = True
        self._mode = VimMode.INSERT
        self._pending_operator = ""
        self._pending_count = ""
        self._register = ""
        self._visual_anchor = 0

        # Highlighting state
        self._highlight_timer = QTimer(self)
        self._highlight_timer.setSingleShot(True)
        self._highlight_timer.setInterval(100)
        self._highlight_timer.timeout.connect(self._apply_highlighting)

        # Set up the native view
        self._setup_native_view()

        # Set up layout
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Embed the native view
        self._embed_native_view(layout)

    def _setup_native_view(self) -> None:
        """Create and configure the NSTextView."""
        # Create scroll view
        self._scroll_view = NSScrollView.alloc().initWithFrame_(((0, 0), (400, 300)))
        self._scroll_view.setBorderType_(NSBezelBorder)
        self._scroll_view.setHasVerticalScroller_(True)
        self._scroll_view.setHasHorizontalScroller_(False)
        self._scroll_view.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)

        # Create text view
        content_size = self._scroll_view.contentSize()
        self._text_view = NSTextView.alloc().initWithFrame_(
            ((0, 0), (content_size.width, content_size.height))
        )

        # Configure text view
        self._text_view.setMinSize_((0, content_size.height))
        self._text_view.setMaxSize_((float('inf'), float('inf')))
        self._text_view.setVerticallyResizable_(True)
        self._text_view.setHorizontallyResizable_(False)
        self._text_view.setAutoresizingMask_(NSViewWidthSizable)
        self._text_view.textContainer().setContainerSize_(
            (content_size.width, float('inf'))
        )
        self._text_view.textContainer().setWidthTracksTextView_(True)

        # Set font (monospace)
        font = NSFont.fontWithName_size_("SF Mono", 13.0)
        if font is None:
            font = NSFont.fontWithName_size_("Menlo", 13.0)
        if font is None:
            font = NSFont.userFixedPitchFontOfSize_(13.0)
        self._text_view.setFont_(font)
        self._default_font = font

        # Enable rich text for highlighting
        self._text_view.setRichText_(True)
        self._text_view.setAllowsUndo_(True)

        # Enable continuous spell checking (this is what LanguageTool hooks into)
        self._text_view.setContinuousSpellCheckingEnabled_(True)
        self._text_view.setGrammarCheckingEnabled_(True)
        self._text_view.setAutomaticSpellingCorrectionEnabled_(False)

        # Set up delegate for text change notifications
        self._delegate = TextViewDelegate.alloc().initWithCallback_(self._on_text_changed)
        self._text_view.setDelegate_(self._delegate)

        # Add text view to scroll view
        self._scroll_view.setDocumentView_(self._text_view)

        # Set up key event monitoring
        self._setup_key_monitoring()

        logger.debug("Native NSTextView editor initialized")

    def _setup_key_monitoring(self) -> None:
        """Set up monitoring for key events to implement vim keybindings."""
        from AppKit import NSApplication, NSKeyDown, NSEvent

        def handle_key_event(event):
            """Global key event handler."""
            # Only handle if our text view is first responder
            if not self._text_view.window():
                return event

            first_responder = self._text_view.window().firstResponder()
            if first_responder != self._text_view:
                return event

            # Handle vim keybindings
            if self._vim_enabled and self._handle_vim_key(event):
                return None  # Consume the event

            return event

        # Install local event monitor
        self._event_monitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
            NSKeyDown, handle_key_event
        )

    def _embed_native_view(self, layout: QVBoxLayout) -> None:
        """Embed the NSScrollView into the Qt widget."""
        # Get the native view's pointer
        view_ptr = objc.pyobjc_id(self._scroll_view)

        # Create a QWindow from the native view
        window = QWindow.fromWinId(view_ptr)

        # Create a container widget
        container = QWidget.createWindowContainer(window, self)
        container.setMinimumSize(100, 100)

        layout.addWidget(container)

        # Store reference
        self._container = container
        self._qwindow = window

    def _on_text_changed(self) -> None:
        """Handle text changes from NSTextView."""
        self.text_modified.emit()
        # Schedule highlighting update
        self._highlight_timer.start()

    def _apply_highlighting(self) -> None:
        """Apply markdown syntax highlighting to the text."""
        text = self.toPlainText()
        if not text:
            return

        storage = self._text_view.textStorage()
        storage.beginEditing()

        # Reset to default style
        full_range = NSMakeRange(0, len(text))
        storage.removeAttribute_range_(NSForegroundColorAttributeName, full_range)
        storage.removeAttribute_range_(NSUnderlineStyleAttributeName, full_range)
        storage.addAttribute_value_range_(NSFontAttributeName, self._default_font, full_range)

        # Define markdown patterns
        patterns = [
            # Headers
            (r"^#{1,6}\s+.+$", COLORS["header"], True, False),
            # Bold
            (r"\*\*[^*]+\*\*|__[^_]+__", None, True, False),
            # Italic
            (r"(?<!\*)\*(?!\*)[^*]+\*(?!\*)", None, False, True),
            (r"(?<!_)_(?!_)[^_]+_(?!_)", None, False, True),
            # Inline code
            (r"`[^`]+`", COLORS["code"], False, False),
            # Links
            (r"\[[^\]]+\]\([^)]+\)", COLORS["link"], False, True),
            # Lists
            (r"^\s*[-*+]\s+", COLORS["list"], False, False),
            (r"^\s*\d+\.\s+", COLORS["list"], False, False),
            # Block quotes
            (r"^>\s+.+$", COLORS["quote"], False, True),
        ]

        for pattern, color, bold, italic in patterns:
            try:
                for match in re.finditer(pattern, text, re.MULTILINE):
                    start = match.start()
                    length = match.end() - match.start()
                    match_range = NSMakeRange(start, length)

                    if color:
                        storage.addAttribute_value_range_(
                            NSForegroundColorAttributeName, color, match_range
                        )

                    if bold or italic:
                        font_manager = NSFontManager.sharedFontManager()
                        traits = 0
                        if bold:
                            traits |= 2  # NSBoldFontMask
                        if italic:
                            traits |= 1  # NSItalicFontMask

                        styled_font = font_manager.convertFont_toHaveTrait_(
                            self._default_font, traits
                        )
                        if styled_font:
                            storage.addAttribute_value_range_(
                                NSFontAttributeName, styled_font, match_range
                            )

                    if pattern.startswith(r"\[[^\]]+\]"):  # Links get underline
                        storage.addAttribute_value_range_(
                            NSUnderlineStyleAttributeName, NSUnderlineStyleSingle, match_range
                        )
            except Exception as e:
                logger.debug("Highlighting pattern failed", pattern=pattern, error=str(e))

        storage.endEditing()

    def _handle_vim_key(self, event) -> bool:
        """Handle vim keybindings. Returns True if event was consumed."""
        from AppKit import NSEventModifierFlagCommand, NSEventModifierFlagControl

        key_code = event.keyCode()
        chars = event.characters() or ""
        modifiers = event.modifierFlags()

        # Escape key (key code 53)
        if key_code == 53:
            self.set_mode(VimMode.NORMAL)
            self._pending_operator = ""
            self._pending_count = ""
            return True

        # In insert mode, pass through most keys
        if self._mode == VimMode.INSERT:
            return False

        # Normal mode
        if self._mode == VimMode.NORMAL:
            return self._handle_normal_mode(chars, modifiers)

        # Visual mode
        if self._mode in (VimMode.VISUAL, VimMode.VISUAL_LINE):
            return self._handle_visual_mode(chars, modifiers)

        return False

    def _handle_normal_mode(self, chars: str, modifiers: int) -> bool:
        """Handle normal mode key events."""
        if not chars:
            return False

        text = chars[0] if chars else ""

        # Count prefix
        if text.isdigit() and (self._pending_count or text != "0"):
            self._pending_count += text
            return True

        count = int(self._pending_count) if self._pending_count else 1
        self._pending_count = ""

        # Movement keys
        if text == "h":
            self._move_cursor(-count, 0)
            return True
        if text == "j":
            self._move_cursor(0, count)
            return True
        if text == "k":
            self._move_cursor(0, -count)
            return True
        if text == "l":
            self._move_cursor(count, 0)
            return True

        if text == "w":
            self._move_word_forward(count)
            return True
        if text == "b":
            self._move_word_backward(count)
            return True

        if text == "0":
            self._move_to_line_start()
            return True
        if text == "$":
            self._move_to_line_end()
            return True

        # Mode switching
        if text == "i":
            self.set_mode(VimMode.INSERT)
            return True
        if text == "a":
            self._move_cursor(1, 0)
            self.set_mode(VimMode.INSERT)
            return True
        if text == "A":
            self._move_to_line_end()
            self.set_mode(VimMode.INSERT)
            return True
        if text == "I":
            self._move_to_line_start()
            self.set_mode(VimMode.INSERT)
            return True
        if text == "o":
            self._move_to_line_end()
            self._text_view.insertText_("\n")
            self.set_mode(VimMode.INSERT)
            return True
        if text == "O":
            self._move_to_line_start()
            self._text_view.insertText_("\n")
            self._move_cursor(0, -1)
            self.set_mode(VimMode.INSERT)
            return True

        # Visual mode
        if text == "v":
            self.set_mode(VimMode.VISUAL)
            return True
        if text == "V":
            self.set_mode(VimMode.VISUAL_LINE)
            return True

        # Document movement
        if text == "G":
            self._move_to_end()
            return True
        if text == "g":
            if self._pending_operator == "g":
                self._move_to_start()
                self._pending_operator = ""
            else:
                self._pending_operator = "g"
            return True

        # Delete
        if text == "x":
            self._delete_char()
            return True
        if text == "d":
            if self._pending_operator == "d":
                self._delete_line()
                self._pending_operator = ""
            else:
                self._pending_operator = "d"
            return True

        # Yank
        if text == "y":
            if self._pending_operator == "y":
                self._yank_line()
                self._pending_operator = ""
            else:
                self._pending_operator = "y"
            return True

        # Paste
        if text == "p":
            self._paste_after()
            return True
        if text == "P":
            self._paste_before()
            return True

        # Undo/Redo
        if text == "u":
            self._text_view.undoManager().undo()
            return True

        return False

    def _handle_visual_mode(self, chars: str, modifiers: int) -> bool:
        """Handle visual mode key events."""
        if not chars:
            return False

        text = chars[0]

        # Movement extends selection
        if text in "hjkl":
            # TODO: Extend selection
            return True

        # Delete/yank selection
        if text in "dx":
            self._delete_selection()
            self.set_mode(VimMode.NORMAL)
            return True
        if text == "y":
            self._yank_selection()
            self.set_mode(VimMode.NORMAL)
            return True

        # Change selection
        if text == "c":
            self._delete_selection()
            self.set_mode(VimMode.INSERT)
            return True

        # Exit visual mode
        if text == "v" or text == "\x1b":  # v or Escape
            self._text_view.setSelectedRange_(NSMakeRange(
                self._text_view.selectedRange().location, 0
            ))
            self.set_mode(VimMode.NORMAL)
            return True

        return False

    # Cursor movement helpers
    def _move_cursor(self, dx: int, dy: int) -> None:
        """Move cursor by character/line offset."""
        text = self.toPlainText()
        if not text:
            return

        current_range = self._text_view.selectedRange()
        pos = current_range.location

        if dy != 0:
            # Line movement
            lines = text.split("\n")
            current_line = 0
            char_count = 0
            col = 0

            for i, line in enumerate(lines):
                if char_count + len(line) >= pos:
                    current_line = i
                    col = pos - char_count
                    break
                char_count += len(line) + 1  # +1 for newline

            new_line = max(0, min(len(lines) - 1, current_line + dy))
            new_col = min(col, len(lines[new_line]))

            new_pos = sum(len(lines[i]) + 1 for i in range(new_line)) + new_col
            new_pos = max(0, min(len(text), new_pos))
        else:
            # Character movement
            new_pos = max(0, min(len(text), pos + dx))

        self._text_view.setSelectedRange_(NSMakeRange(new_pos, 0))

    def _move_word_forward(self, count: int = 1) -> None:
        """Move cursor forward by word."""
        text = self.toPlainText()
        pos = self._text_view.selectedRange().location

        for _ in range(count):
            # Skip current word
            while pos < len(text) and text[pos].isalnum():
                pos += 1
            # Skip whitespace
            while pos < len(text) and not text[pos].isalnum():
                pos += 1

        self._text_view.setSelectedRange_(NSMakeRange(pos, 0))

    def _move_word_backward(self, count: int = 1) -> None:
        """Move cursor backward by word."""
        text = self.toPlainText()
        pos = self._text_view.selectedRange().location

        for _ in range(count):
            # Skip whitespace
            while pos > 0 and not text[pos - 1].isalnum():
                pos -= 1
            # Skip word
            while pos > 0 and text[pos - 1].isalnum():
                pos -= 1

        self._text_view.setSelectedRange_(NSMakeRange(pos, 0))

    def _move_to_line_start(self) -> None:
        """Move cursor to start of current line."""
        text = self.toPlainText()
        pos = self._text_view.selectedRange().location

        while pos > 0 and text[pos - 1] != "\n":
            pos -= 1

        self._text_view.setSelectedRange_(NSMakeRange(pos, 0))

    def _move_to_line_end(self) -> None:
        """Move cursor to end of current line."""
        text = self.toPlainText()
        pos = self._text_view.selectedRange().location

        while pos < len(text) and text[pos] != "\n":
            pos += 1

        self._text_view.setSelectedRange_(NSMakeRange(pos, 0))

    def _move_to_start(self) -> None:
        """Move cursor to start of document."""
        self._text_view.setSelectedRange_(NSMakeRange(0, 0))

    def _move_to_end(self) -> None:
        """Move cursor to end of document."""
        text = self.toPlainText()
        self._text_view.setSelectedRange_(NSMakeRange(len(text), 0))

    def _delete_char(self) -> None:
        """Delete character under cursor."""
        current_range = self._text_view.selectedRange()
        if current_range.location < len(self.toPlainText()):
            self._text_view.setSelectedRange_(NSMakeRange(current_range.location, 1))
            self._text_view.delete_(None)

    def _delete_line(self) -> None:
        """Delete current line."""
        text = self.toPlainText()
        pos = self._text_view.selectedRange().location

        # Find line start
        line_start = pos
        while line_start > 0 and text[line_start - 1] != "\n":
            line_start -= 1

        # Find line end (including newline)
        line_end = pos
        while line_end < len(text) and text[line_end] != "\n":
            line_end += 1
        if line_end < len(text):
            line_end += 1  # Include the newline

        # Store in register and delete
        self._register = text[line_start:line_end]
        self._text_view.setSelectedRange_(NSMakeRange(line_start, line_end - line_start))
        self._text_view.delete_(None)

    def _yank_line(self) -> None:
        """Yank (copy) current line."""
        text = self.toPlainText()
        pos = self._text_view.selectedRange().location

        # Find line boundaries
        line_start = pos
        while line_start > 0 and text[line_start - 1] != "\n":
            line_start -= 1

        line_end = pos
        while line_end < len(text) and text[line_end] != "\n":
            line_end += 1
        if line_end < len(text):
            line_end += 1

        self._register = text[line_start:line_end]

    def _delete_selection(self) -> None:
        """Delete the current selection."""
        selected_range = self._text_view.selectedRange()
        if selected_range.length > 0:
            text = self.toPlainText()
            self._register = text[selected_range.location:selected_range.location + selected_range.length]
            self._text_view.delete_(None)

    def _yank_selection(self) -> None:
        """Yank the current selection."""
        selected_range = self._text_view.selectedRange()
        if selected_range.length > 0:
            text = self.toPlainText()
            self._register = text[selected_range.location:selected_range.location + selected_range.length]
        self._text_view.setSelectedRange_(NSMakeRange(selected_range.location, 0))

    def _paste_after(self) -> None:
        """Paste register contents after cursor."""
        if self._register:
            self._move_cursor(1, 0)
            self._text_view.insertText_(self._register)

    def _paste_before(self) -> None:
        """Paste register contents before cursor."""
        if self._register:
            self._text_view.insertText_(self._register)

    # Public interface (matching MarkdownEditor)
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

            if mode == VimMode.VISUAL:
                self._visual_anchor = self._text_view.selectedRange().location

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
        text = self.toPlainText()
        pos = self._text_view.selectedRange().location

        # Calculate line and column
        line = 1
        col = 1
        for i, char in enumerate(text):
            if i >= pos:
                break
            if char == "\n":
                line += 1
                col = 1
            else:
                col += 1

        return f"Line {line}, Col {col}"

    def toPlainText(self) -> str:
        """Get the plain text content."""
        return str(self._text_view.string())

    def setPlainText(self, text: str) -> None:
        """Set the plain text content."""
        self._text_view.setString_(text)
        self._apply_highlighting()

    def insertPlainText(self, text: str) -> None:
        """Insert text at cursor position."""
        self._text_view.insertText_(text)

    def clear(self) -> None:
        """Clear all text."""
        self._text_view.setString_("")

    def setFocus(self) -> None:
        """Set focus to the text view."""
        super().setFocus()
        if self._text_view.window():
            self._text_view.window().makeFirstResponder_(self._text_view)

    def undo(self) -> None:
        """Undo last edit."""
        self._text_view.undoManager().undo()

    def redo(self) -> None:
        """Redo last undone edit."""
        self._text_view.undoManager().redo()

    def selectAll(self) -> None:
        """Select all text."""
        text = self.toPlainText()
        self._text_view.setSelectedRange_(NSMakeRange(0, len(text)))

    def textCursor(self):
        """Return a cursor-like object for compatibility with Qt text cursor API."""
        return TextCursorCompat(self)

    def setTextCursor(self, cursor) -> None:
        """Set cursor position from a compatibility cursor object."""
        if isinstance(cursor, TextCursorCompat):
            self._text_view.setSelectedRange_(NSMakeRange(cursor._position, cursor._selection_length))

    def cleanup(self) -> None:
        """Clean up resources."""
        from AppKit import NSEvent
        if hasattr(self, "_event_monitor") and self._event_monitor:
            NSEvent.removeMonitor_(self._event_monitor)
            self._event_monitor = None

    def __del__(self) -> None:
        """Destructor."""
        self.cleanup()


class TextCursorCompat:
    """Compatibility class mimicking QTextCursor API for the native editor."""

    class MoveOperation:
        Left = "left"
        Right = "right"

    class MoveMode:
        MoveAnchor = "move"
        KeepAnchor = "keep"

    def __init__(self, editor: NativeTextEditor):
        self._editor = editor
        selected_range = editor._text_view.selectedRange()
        self._position = selected_range.location
        self._selection_length = selected_range.length
        self._anchor = self._position

    def position(self) -> int:
        return self._position

    def setPosition(self, pos: int) -> None:
        self._position = pos
        self._selection_length = 0
        self._anchor = pos

    def blockNumber(self) -> int:
        text = self._editor.toPlainText()
        return text[:self._position].count("\n")

    def columnNumber(self) -> int:
        text = self._editor.toPlainText()
        last_newline = text.rfind("\n", 0, self._position)
        return self._position - last_newline - 1 if last_newline >= 0 else self._position

    def hasSelection(self) -> bool:
        return self._selection_length > 0

    def selectedText(self) -> str:
        if not self.hasSelection():
            return ""
        text = self._editor.toPlainText()
        start = min(self._position, self._anchor)
        end = max(self._position, self._anchor)
        return text[start:end]

    def insertText(self, text: str) -> None:
        """Insert text at current position, replacing selection if any."""
        tv = self._editor._text_view
        if self.hasSelection():
            start = min(self._position, self._anchor)
            tv.setSelectedRange_(NSMakeRange(start, self._selection_length))
        else:
            tv.setSelectedRange_(NSMakeRange(self._position, 0))
        tv.insertText_(text)
        self._position = tv.selectedRange().location
        self._selection_length = 0
        self._anchor = self._position

    def movePosition(self, operation, mode=None, n: int = 1) -> None:
        """Move cursor position."""
        if mode is None:
            mode = self.MoveMode.MoveAnchor

        if operation == self.MoveOperation.Left:
            new_pos = max(0, self._position - n)
        elif operation == self.MoveOperation.Right:
            text_len = len(self._editor.toPlainText())
            new_pos = min(text_len, self._position + n)
        else:
            return

        if mode == self.MoveMode.MoveAnchor:
            self._anchor = new_pos
            self._selection_length = 0
        else:  # KeepAnchor
            self._selection_length = abs(new_pos - self._anchor)

        self._position = new_pos
