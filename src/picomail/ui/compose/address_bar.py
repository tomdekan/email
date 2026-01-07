"""Address bar with autocomplete for email recipients."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCompleter,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QWidget,
)

if TYPE_CHECKING:
    from picomail.core.storage import Database


class AddressLineEdit(QLineEdit):
    """Line edit with email address autocomplete."""

    def __init__(self, db: Database | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._setup_completer()

    def _setup_completer(self) -> None:
        """Set up the autocomplete completer."""
        if not self.db:
            return

        # Get known addresses from database
        addresses = self.db.get_known_addresses()

        completer = QCompleter(addresses, self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.setCompleter(completer)

    def refresh_addresses(self) -> None:
        """Refresh the autocomplete addresses."""
        self._setup_completer()


class AddressField(QWidget):
    """Address field with label and autocomplete input."""

    text_changed = Signal(str)

    def __init__(
        self,
        label: str,
        db: Database | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self._setup_ui(label)

    def _setup_ui(self, label_text: str) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # Label
        label = QLabel(f"{label_text}:")
        label.setMinimumWidth(50)
        label.setStyleSheet("font-weight: bold;")
        layout.addWidget(label)

        # Input
        self.input = AddressLineEdit(self.db, self)
        self.input.setPlaceholderText("Enter email addresses...")
        self.input.textChanged.connect(self.text_changed.emit)
        layout.addWidget(self.input, 1)

    def text(self) -> str:
        """Get the current text."""
        return self.input.text()

    def set_text(self, text: str) -> None:
        """Set the text."""
        self.input.setText(text)

    def set_placeholder(self, text: str) -> None:
        """Set placeholder text."""
        self.input.setPlaceholderText(text)

    def setFocus(self) -> None:
        """Set focus to the input."""
        self.input.setFocus()


class SubjectField(QWidget):
    """Subject line field."""

    text_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # Label
        label = QLabel("Subject:")
        label.setMinimumWidth(50)
        label.setStyleSheet("font-weight: bold;")
        layout.addWidget(label)

        # Input
        self.input = QLineEdit()
        self.input.setPlaceholderText("Subject")
        self.input.textChanged.connect(self.text_changed.emit)
        layout.addWidget(self.input, 1)

    def text(self) -> str:
        """Get the current text."""
        return self.input.text()

    def set_text(self, text: str) -> None:
        """Set the text."""
        self.input.setText(text)

    def setFocus(self) -> None:
        """Set focus to the input."""
        self.input.setFocus()
