"""Spell check dialog for blocking spell check before send."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QThread, Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QProgressDialog,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

import structlog

logger = structlog.get_logger()


class SpellCheckWorker(QObject):
    """Worker to run spell check in background thread."""

    finished = Signal(list)  # List of SpellCheckError
    error = Signal(str)

    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text

    def run(self) -> None:
        """Run spell check."""
        try:
            checker = SpellChecker()
            if not checker.is_available:
                self.finished.emit([])
                return

            errors = checker.check_text(self.text)
            self.finished.emit(errors)
        except Exception as e:
            self.error.emit(str(e))


class SpellCheckError:
    """Represents a spelling error."""

    def __init__(
        self,
        word: str,
        start: int,
        end: int,
        suggestions: list[str],
    ) -> None:
        self.word = word
        self.start = start
        self.end = end
        self.suggestions = suggestions


class SpellChecker:
    """Spell checker using macOS NSSpellChecker."""

    def __init__(self) -> None:
        self._checker = None
        self._available = False
        self._init_checker()

    def _init_checker(self) -> None:
        """Initialize the spell checker."""
        try:
            from AppKit import NSSpellChecker
            self._checker = NSSpellChecker.sharedSpellChecker()
            self._available = True
            logger.debug("NSSpellChecker initialized")
        except ImportError:
            logger.warning("AppKit not available, spell check disabled")
        except Exception as e:
            logger.warning("Failed to initialize NSSpellChecker", error=str(e))

    @property
    def is_available(self) -> bool:
        return self._available and self._checker is not None

    def check_text(self, text: str) -> list[SpellCheckError]:
        """Check text for spelling errors.

        Args:
            text: Text to check

        Returns:
            List of spelling errors found
        """
        if not self._checker:
            return []

        try:
            from Foundation import NSString

            errors = []
            ns_text = NSString.stringWithString_(text)
            offset = 0
            max_iterations = 1000  # Safety limit

            for _ in range(max_iterations):
                if offset >= len(text):
                    break

                # Find next misspelled word
                misspelled_range = self._checker.checkSpellingOfString_startingAt_(
                    ns_text, offset
                )

                # Check if we found an error
                if misspelled_range.length == 0:
                    break

                start = int(misspelled_range.location)
                length = int(misspelled_range.length)
                end = start + length

                # Safety check
                if start < 0 or end > len(text) or start >= end:
                    break

                word = text[start:end]

                # Get suggestions (with timeout protection)
                try:
                    suggestions = self._checker.guessesForWordRange_inString_language_inSpellDocumentWithTag_(
                        misspelled_range, ns_text, None, 0
                    )
                    suggestions = list(suggestions)[:10] if suggestions else []
                except Exception:
                    suggestions = []

                errors.append(SpellCheckError(
                    word=word,
                    start=start,
                    end=end,
                    suggestions=suggestions,
                ))

                # Move past this word
                offset = end
                if offset <= start:  # Safety: ensure forward progress
                    offset = start + 1

            return errors

        except Exception as e:
            logger.error("Spell check failed", error=str(e))
            return []

    def learn_word(self, word: str) -> None:
        """Add a word to the user's dictionary."""
        if self._checker:
            try:
                self._checker.learnWord_(word)
                logger.debug("Learned word", word=word)
            except Exception as e:
                logger.warning("Failed to learn word", error=str(e))

    def ignore_word(self, word: str) -> None:
        """Ignore a word for this session."""
        if self._checker:
            try:
                self._checker.ignoreWord_inSpellDocumentWithTag_(word, 0)
            except Exception as e:
                logger.warning("Failed to ignore word", error=str(e))


class SpellCheckDialog(QDialog):
    """Blocking dialog for spell checking before send.

    Shows each spelling error and requires the user to fix or ignore
    before allowing send to proceed.
    """

    # Signal emitted with corrected text when spell check is complete
    spell_check_complete = Signal(str)

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Spell Check")
        self.setMinimumSize(400, 300)

        self._original_text = text
        self._current_text = text
        self._checker = SpellChecker()
        self._errors: list[SpellCheckError] = []
        self._current_index = 0

        self._setup_ui()
        self._check_spelling()

    def _setup_ui(self) -> None:
        """Set up the dialog UI."""
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # Title
        title = QLabel("Spell Check")
        title.setStyleSheet("font-size: 16px; font-weight: bold;")
        layout.addWidget(title)

        # Current word display
        self.word_label = QLabel("")
        self.word_label.setStyleSheet(
            "font-size: 18px; color: #ff6b6b; padding: 8px; "
            "background: #fff5f5; border-radius: 4px;"
        )
        self.word_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.word_label)

        # Context display
        self.context_label = QLabel("")
        self.context_label.setWordWrap(True)
        self.context_label.setStyleSheet("color: #666; padding: 4px;")
        layout.addWidget(self.context_label)

        # Suggestions list
        suggestions_label = QLabel("Suggestions:")
        layout.addWidget(suggestions_label)

        self.suggestions_list = QListWidget()
        self.suggestions_list.setMaximumHeight(150)
        self.suggestions_list.itemDoubleClicked.connect(self._on_replace)
        layout.addWidget(self.suggestions_list)

        # Buttons
        button_layout = QHBoxLayout()
        button_layout.setSpacing(8)

        self.replace_button = QPushButton("Replace")
        self.replace_button.clicked.connect(self._on_replace)
        button_layout.addWidget(self.replace_button)

        self.ignore_button = QPushButton("Ignore")
        self.ignore_button.clicked.connect(self._on_ignore)
        button_layout.addWidget(self.ignore_button)

        self.ignore_all_button = QPushButton("Ignore All")
        self.ignore_all_button.clicked.connect(self._on_ignore_all)
        button_layout.addWidget(self.ignore_all_button)

        self.learn_button = QPushButton("Learn")
        self.learn_button.clicked.connect(self._on_learn)
        button_layout.addWidget(self.learn_button)

        layout.addLayout(button_layout)

        # Cancel/Done buttons
        action_layout = QHBoxLayout()
        action_layout.addStretch()

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        action_layout.addWidget(self.cancel_button)

        self.done_button = QPushButton("Done")
        self.done_button.clicked.connect(self._on_done)
        self.done_button.setEnabled(False)
        action_layout.addWidget(self.done_button)

        layout.addLayout(action_layout)

        # Status
        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: #888;")
        layout.addWidget(self.status_label)

    def _check_spelling(self) -> None:
        """Run spell check on the text."""
        self._errors = self._checker.check_text(self._current_text)
        self._current_index = 0

        if not self._errors:
            self._show_no_errors()
        else:
            self._show_current_error()

    def _show_current_error(self) -> None:
        """Display the current spelling error."""
        if self._current_index >= len(self._errors):
            self._show_no_errors()
            return

        error = self._errors[self._current_index]

        # Update word display
        self.word_label.setText(error.word)

        # Show context (text around the error)
        context_start = max(0, error.start - 30)
        context_end = min(len(self._current_text), error.end + 30)
        context = self._current_text[context_start:context_end]

        # Highlight the error in context
        error_start_in_context = error.start - context_start
        error_end_in_context = error.end - context_start
        highlighted = (
            context[:error_start_in_context] +
            f"**{error.word}**" +
            context[error_end_in_context:]
        )
        self.context_label.setText(f"...{highlighted}...")

        # Update suggestions
        self.suggestions_list.clear()
        self.suggestions_list.addItems(error.suggestions)
        if error.suggestions:
            self.suggestions_list.setCurrentRow(0)

        # Update status
        self.status_label.setText(
            f"Error {self._current_index + 1} of {len(self._errors)}"
        )

        # Enable buttons
        self.replace_button.setEnabled(bool(error.suggestions))
        self.ignore_button.setEnabled(True)
        self.ignore_all_button.setEnabled(True)
        self.learn_button.setEnabled(True)
        self.done_button.setEnabled(False)

    def _show_no_errors(self) -> None:
        """Show completion state with no more errors."""
        self.word_label.setText("No spelling errors!")
        self.word_label.setStyleSheet(
            "font-size: 18px; color: #2ecc71; padding: 8px; "
            "background: #f0fff0; border-radius: 4px;"
        )
        self.context_label.setText("")
        self.suggestions_list.clear()
        self.status_label.setText("Spell check complete")

        # Disable error buttons
        self.replace_button.setEnabled(False)
        self.ignore_button.setEnabled(False)
        self.ignore_all_button.setEnabled(False)
        self.learn_button.setEnabled(False)
        self.done_button.setEnabled(True)

    def _on_replace(self) -> None:
        """Replace the current error with selected suggestion."""
        selected = self.suggestions_list.currentItem()
        if not selected:
            return

        replacement = selected.text()
        error = self._errors[self._current_index]

        # Replace in text
        self._current_text = (
            self._current_text[:error.start] +
            replacement +
            self._current_text[error.end:]
        )

        # Re-run spell check to update positions
        self._check_spelling()

    def _on_ignore(self) -> None:
        """Ignore the current error."""
        error = self._errors[self._current_index]
        self._checker.ignore_word(error.word)
        self._current_index += 1
        self._show_current_error()

    def _on_ignore_all(self) -> None:
        """Ignore all instances of the current error word."""
        error = self._errors[self._current_index]
        self._checker.ignore_word(error.word)

        # Remove all errors for this word
        self._errors = [e for e in self._errors if e.word != error.word]
        self._show_current_error()

    def _on_learn(self) -> None:
        """Learn the current word."""
        error = self._errors[self._current_index]
        self._checker.learn_word(error.word)

        # Remove all errors for this word
        self._errors = [e for e in self._errors if e.word != error.word]
        self._show_current_error()

    def _on_done(self) -> None:
        """Complete spell check and return corrected text."""
        self.spell_check_complete.emit(self._current_text)
        self.accept()

    def get_corrected_text(self) -> str:
        """Get the spell-checked/corrected text."""
        return self._current_text

    @staticmethod
    def check_and_correct(text: str, parent: QWidget | None = None) -> tuple[bool, str]:
        """Static helper to run spell check dialog.

        Args:
            text: Text to check
            parent: Parent widget

        Returns:
            Tuple of (was_accepted, corrected_text)
        """
        # Run spell check in background thread with progress dialog
        errors = []
        error_occurred = None

        # Create progress dialog
        progress = QProgressDialog("Checking spelling...", "Skip", 0, 0, parent)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)

        # Create worker and thread
        thread = QThread()
        worker = SpellCheckWorker(text)
        worker.moveToThread(thread)

        def on_finished(result):
            nonlocal errors
            errors = result
            thread.quit()

        def on_error(err):
            nonlocal error_occurred
            error_occurred = err
            thread.quit()

        worker.finished.connect(on_finished)
        worker.error.connect(on_error)
        thread.started.connect(worker.run)
        thread.finished.connect(progress.close)

        thread.start()

        # Show progress and wait
        progress.exec()

        # If user cancelled or thread still running
        if progress.wasCanceled():
            thread.quit()
            thread.wait(1000)
            return (True, text)  # Skip spell check, proceed with send

        thread.wait(5000)  # Wait up to 5 seconds

        if error_occurred:
            logger.warning("Spell check error", error=error_occurred)
            return (True, text)  # Skip on error

        if not errors:
            return (True, text)  # No errors found

        # Show spell check dialog with found errors
        dialog = SpellCheckDialog(text, parent)
        dialog._errors = errors
        dialog._current_index = 0
        dialog._show_current_error()

        result = dialog.exec()
        return (result == QDialog.DialogCode.Accepted, dialog.get_corrected_text())
