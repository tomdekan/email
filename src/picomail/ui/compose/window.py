"""Compose window for writing and sending emails."""

from __future__ import annotations

import email
import email.encoders
import email.mime.base
import email.mime.multipart
import email.mime.text
import email.utils
import mimetypes
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

import structlog
from PySide6.QtCore import QFileSystemWatcher, Qt, QTimer, Signal, Slot
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStatusBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from picomail.ui.compose.address_bar import AddressField, SubjectField
from picomail.ui.compose.editor import MarkdownEditor, VimMode
from picomail.utils.async_helper import run_async

if TYPE_CHECKING:
    from picomail.core.models import Account, Message
    from picomail.core.storage import Database

logger = structlog.get_logger()


class ComposeWindow(QMainWindow):
    """Window for composing new email messages.

    Features:
    - Markdown editor with vim keybindings
    - Live HTML preview
    - Address autocomplete
    - Spell check before send
    - Undo send (30-second delay)
    """

    message_sent = Signal(object)  # Message
    message_queued = Signal(object, bytes, object)  # Account, raw_message, reply_to_message
    message_discarded = Signal()

    # Undo send delay in seconds
    UNDO_SEND_DELAY = 30

    def __init__(
        self,
        db: Database,
        accounts: list[Account],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.accounts = accounts

        # State
        self._reply_to_message: Message | None = None
        self._reply_mode: str | None = None  # "reply", "reply_all", "forward"
        self._attachments: list[Path] = []
        self._sending = False
        self._send_timer: QTimer | None = None
        self._send_countdown = 0

        # External editor state
        self._external_edit_path: Path | None = None
        self._file_watcher: QFileSystemWatcher | None = None
        self._file_poll_timer: QTimer | None = None  # Fallback polling for file changes
        self._last_external_mtime: float = 0  # Track file modification time
        self._last_external_content: str = ""  # Track file content for comparison
        self._syncing_from_external: bool = False  # Prevent infinite sync loops
        self._sync_to_external_timer: QTimer | None = None  # Debounce writes to file

        self.setWindowTitle("Compose")
        self.setMinimumSize(800, 600)
        self.resize(1000, 700)

        self._create_ui()
        self._connect_signals()

    def _create_ui(self) -> None:
        """Create the compose window UI."""
        # Central widget
        central = QWidget()
        self.setCentralWidget(central)

        layout = QVBoxLayout(central)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # Header section
        self._create_header(layout)

        # Main content area with editor and preview
        self._create_content(layout)

        # Toolbar
        self._create_toolbar()

        # Status bar
        self._create_status_bar()

    def _create_header(self, layout: QVBoxLayout) -> None:
        """Create the header with address fields."""
        header = QWidget()
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(4)

        # From field (account selector)
        from_row = QHBoxLayout()
        from_row.setSpacing(8)

        from_label = QLabel("From:")
        from_label.setMinimumWidth(50)
        from_label.setStyleSheet("font-weight: bold;")
        from_row.addWidget(from_label)

        self.from_combo = QComboBox()
        for account in self.accounts:
            self.from_combo.addItem(
                f"{account.name} <{account.email}>",
                account.id,
            )
        from_row.addWidget(self.from_combo, 1)
        header_layout.addLayout(from_row)

        # To field
        self.to_field = AddressField("To", self.db, header)
        header_layout.addWidget(self.to_field)

        # Cc field (initially hidden)
        self.cc_field = AddressField("Cc", self.db, header)
        self.cc_field.hide()
        header_layout.addWidget(self.cc_field)

        # Bcc field (initially hidden)
        self.bcc_field = AddressField("Bcc", self.db, header)
        self.bcc_field.hide()
        header_layout.addWidget(self.bcc_field)

        # Cc/Bcc toggle buttons
        toggle_row = QHBoxLayout()
        toggle_row.addStretch()

        self.cc_button = QPushButton("+Cc")
        self.cc_button.setFlat(True)
        self.cc_button.clicked.connect(self._toggle_cc)
        toggle_row.addWidget(self.cc_button)

        self.bcc_button = QPushButton("+Bcc")
        self.bcc_button.setFlat(True)
        self.bcc_button.clicked.connect(self._toggle_bcc)
        toggle_row.addWidget(self.bcc_button)

        header_layout.addLayout(toggle_row)

        # Subject field
        self.subject_field = SubjectField(header)
        header_layout.addWidget(self.subject_field)

        layout.addWidget(header)

    def _create_content(self, layout: QVBoxLayout) -> None:
        """Create the main content area with editor and preview."""
        # Splitter for editor and preview
        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        # Markdown editor
        editor_widget = QWidget()
        editor_layout = QVBoxLayout(editor_widget)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(4)

        editor_label = QLabel("Markdown")
        editor_label.setStyleSheet("font-weight: bold; color: #888;")
        editor_layout.addWidget(editor_label)

        self.editor = MarkdownEditor()
        self.editor.setPlaceholderText("Write your message in Markdown...")
        editor_layout.addWidget(self.editor)

        self.splitter.addWidget(editor_widget)

        # HTML preview
        preview_widget = QWidget()
        preview_layout = QVBoxLayout(preview_widget)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.setSpacing(4)

        preview_label = QLabel("Preview")
        preview_label.setStyleSheet("font-weight: bold; color: #888;")
        preview_layout.addWidget(preview_label)

        self.preview = QWebEngineView()
        self.preview.setHtml("<html><body></body></html>")
        preview_layout.addWidget(self.preview)

        self.splitter.addWidget(preview_widget)

        # Set initial sizes
        self.splitter.setSizes([500, 500])

        layout.addWidget(self.splitter, 1)

        # Attachments bar
        self.attachments_widget = QWidget()
        attachments_layout = QHBoxLayout(self.attachments_widget)
        attachments_layout.setContentsMargins(0, 0, 0, 0)

        attachments_label = QLabel("Attachments:")
        attachments_label.setStyleSheet("font-weight: bold;")
        attachments_layout.addWidget(attachments_label)

        self.attachments_list = QLabel("")
        attachments_layout.addWidget(self.attachments_list, 1)

        self.attachments_widget.hide()
        layout.addWidget(self.attachments_widget)

    def _create_toolbar(self) -> None:
        """Create the toolbar."""
        toolbar = QToolBar("Compose Toolbar")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        # Formatting buttons
        self.bold_action = toolbar.addAction("Bold")
        self.bold_action.setShortcut("Ctrl+B")
        self.bold_action.triggered.connect(lambda: self._insert_format("**", "**"))

        self.italic_action = toolbar.addAction("Italic")
        self.italic_action.setShortcut("Ctrl+I")
        self.italic_action.triggered.connect(lambda: self._insert_format("*", "*"))

        self.link_action = toolbar.addAction("Link")
        self.link_action.setShortcut("Ctrl+K")
        self.link_action.triggered.connect(self._insert_link)

        self.code_action = toolbar.addAction("Code")
        self.code_action.triggered.connect(lambda: self._insert_format("`", "`"))

        toolbar.addSeparator()

        # Attach button
        self.attach_action = toolbar.addAction("Attach")
        self.attach_action.triggered.connect(self._attach_file)

        toolbar.addSeparator()

        # Vim toggle
        self.vim_action = toolbar.addAction("Vim: ON")
        self.vim_action.setCheckable(True)
        self.vim_action.setChecked(True)
        self.vim_action.triggered.connect(self._toggle_vim)

        # Edit in Cursor
        self.cursor_action = toolbar.addAction("Edit in Cursor")
        self.cursor_action.setShortcut("Ctrl+Shift+E")
        self.cursor_action.triggered.connect(self._edit_in_cursor)

        # Spacer
        spacer = QWidget()
        spacer.setSizePolicy(
            spacer.sizePolicy().horizontalPolicy().Expanding,
            spacer.sizePolicy().verticalPolicy().Preferred,
        )
        toolbar.addWidget(spacer)

        # Discard button
        self.discard_action = toolbar.addAction("Discard")
        self.discard_action.triggered.connect(self._discard)

        # Send button
        self.send_action = toolbar.addAction("Send")
        self.send_action.setShortcut("Ctrl+Return")
        self.send_action.triggered.connect(self._send)

    def _create_status_bar(self) -> None:
        """Create the status bar."""
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

        # Vim mode indicator
        self.mode_label = QLabel("INSERT")
        self.mode_label.setStyleSheet("font-weight: bold; padding: 2px 8px;")
        self.status_bar.addWidget(self.mode_label)

        # Cursor position
        self.cursor_label = QLabel("Line 1, Col 1")
        self.status_bar.addWidget(self.cursor_label)

        # Spacer
        self.status_bar.addPermanentWidget(QLabel(""))

        # Undo send countdown (hidden by default)
        self.countdown_label = QLabel("")
        self.countdown_label.setStyleSheet("color: #ff6b6b; font-weight: bold;")
        self.status_bar.addPermanentWidget(self.countdown_label)

        # Undo send button (hidden by default)
        self.undo_send_button = QPushButton("Undo Send")
        self.undo_send_button.clicked.connect(self._undo_send)
        self.undo_send_button.hide()
        self.status_bar.addPermanentWidget(self.undo_send_button)

    def _connect_signals(self) -> None:
        """Connect widget signals."""
        self.editor.mode_changed.connect(self._on_mode_changed)
        self.editor.cursorPositionChanged.connect(self._on_cursor_changed)
        self.editor.text_modified.connect(self._update_preview)
        self.editor.textChanged.connect(self._on_editor_text_changed)

    @Slot(VimMode)
    def _on_mode_changed(self, mode: VimMode) -> None:
        """Handle vim mode change."""
        self.mode_label.setText(self.editor.get_mode_text())

    @Slot()
    def _on_cursor_changed(self) -> None:
        """Handle cursor position change."""
        self.cursor_label.setText(self.editor.get_cursor_info())

    def _update_preview(self) -> None:
        """Update the HTML preview from markdown."""
        markdown_text = self.editor.toPlainText()

        try:
            import markdown2

            html_content = markdown2.markdown(
                markdown_text, extras=["fenced-code-blocks", "tables", "strike", "task_list"]
            )
        except ImportError:
            # Fallback if markdown2 not installed
            html_content = f"<pre>{markdown_text}</pre>"

        # Wrap in basic HTML template
        html = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <style>
                body {{
                    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
                    font-size: 14px;
                    line-height: 1.6;
                    padding: 16px;
                    color: #333;
                    max-width: 800px;
                }}
                pre, code {{
                    background: #f4f4f4;
                    padding: 2px 6px;
                    border-radius: 3px;
                    font-family: 'SF Mono', Menlo, monospace;
                    font-size: 13px;
                }}
                pre {{
                    padding: 12px;
                    overflow-x: auto;
                }}
                blockquote {{
                    border-left: 3px solid #ccc;
                    margin-left: 0;
                    padding-left: 16px;
                    color: #666;
                }}
                a {{
                    color: #0366d6;
                }}
                h1, h2, h3, h4, h5, h6 {{
                    margin-top: 24px;
                    margin-bottom: 16px;
                }}
            </style>
        </head>
        <body>
            {html_content}
        </body>
        </html>
        """
        self.preview.setHtml(html)

    @Slot()
    def _toggle_cc(self) -> None:
        """Toggle Cc field visibility."""
        if self.cc_field.isVisible():
            self.cc_field.hide()
            self.cc_button.setText("+Cc")
        else:
            self.cc_field.show()
            self.cc_button.setText("-Cc")
            self.cc_field.setFocus()

    @Slot()
    def _toggle_bcc(self) -> None:
        """Toggle Bcc field visibility."""
        if self.bcc_field.isVisible():
            self.bcc_field.hide()
            self.bcc_button.setText("+Bcc")
        else:
            self.bcc_field.show()
            self.bcc_button.setText("-Bcc")
            self.bcc_field.setFocus()

    @Slot()
    def _toggle_vim(self) -> None:
        """Toggle vim mode."""
        self.editor.vim_enabled = self.vim_action.isChecked()
        self.vim_action.setText(f"Vim: {'ON' if self.editor.vim_enabled else 'OFF'}")
        if self.editor.vim_enabled:
            self.mode_label.show()
        else:
            self.mode_label.hide()

    @Slot()
    def _edit_in_cursor(self) -> None:
        """Open draft in Cursor for external editing."""
        # Create temp file with draft content
        temp_dir = Path(tempfile.gettempdir()) / "picomail_drafts"
        temp_dir.mkdir(exist_ok=True)

        # Use subject or timestamp for filename
        subject = self.subject_field.text().strip() or "draft"
        safe_subject = "".join(c if c.isalnum() or c in " -_" else "_" for c in subject)[:50]
        self._external_edit_path = temp_dir / f"{safe_subject}.md"

        # Write current content
        content = self.editor.toPlainText()
        self._external_edit_path.write_text(content)
        self._last_external_content = content
        self._last_external_mtime = self._external_edit_path.stat().st_mtime

        # Set up file watcher (may not work reliably on all platforms)
        if self._file_watcher:
            self._file_watcher.removePaths(self._file_watcher.files())
        else:
            self._file_watcher = QFileSystemWatcher(self)
            self._file_watcher.fileChanged.connect(self._on_external_edit)

        self._file_watcher.addPath(str(self._external_edit_path))

        # Set up polling timer as fallback (more reliable than QFileSystemWatcher)
        if not self._file_poll_timer:
            self._file_poll_timer = QTimer(self)
            self._file_poll_timer.timeout.connect(self._poll_external_file)
        self._file_poll_timer.start(500)  # Check every 500ms

        # Open in Cursor (use -r to reuse window, -g to go to file)
        try:
            subprocess.Popen(["cursor", "-r", "-g", str(self._external_edit_path)])
            self.status_bar.showMessage(
                f"Editing in Cursor (save with Cmd+S to sync): {self._external_edit_path.name}",
                8000,
            )
            logger.info("Opened draft in Cursor", path=str(self._external_edit_path))
        except FileNotFoundError:
            # Try 'code' as fallback (VS Code)
            try:
                subprocess.Popen(["code", "-r", "-g", str(self._external_edit_path)])
                self.status_bar.showMessage(
                    f"Editing in VS Code (save with Cmd+S to sync): {self._external_edit_path.name}",
                    8000,
                )
            except FileNotFoundError:
                self.status_bar.showMessage(
                    "Error: Neither 'cursor' nor 'code' command found", 5000
                )
                logger.error("External editor not found")

    @Slot()
    def _on_editor_text_changed(self) -> None:
        """Handle text changes in the editor - sync to external file."""
        # Skip if we're syncing from external edit (prevent infinite loop)
        if self._syncing_from_external:
            return

        # Skip if no external edit session active
        if not self._external_edit_path or not self._external_edit_path.exists():
            return

        # Debounce: cancel any pending write and schedule a new one
        if self._sync_to_external_timer:
            self._sync_to_external_timer.stop()
        else:
            self._sync_to_external_timer = QTimer(self)
            self._sync_to_external_timer.setSingleShot(True)
            self._sync_to_external_timer.timeout.connect(self._sync_to_external_file)

        # Write after 300ms of no typing
        self._sync_to_external_timer.start(300)

    @Slot()
    def _sync_to_external_file(self) -> None:
        """Write editor content to external file."""
        if not self._external_edit_path:
            return

        try:
            content = self.editor.toPlainText()

            # Skip if content hasn't changed
            if content == self._last_external_content:
                return

            # Temporarily remove from watcher to avoid triggering our own write
            if self._file_watcher:
                self._file_watcher.removePath(str(self._external_edit_path))

            self._external_edit_path.write_text(content)

            # Update tracking
            self._last_external_content = content
            self._last_external_mtime = self._external_edit_path.stat().st_mtime

            # Re-add to watcher
            if self._file_watcher:
                self._file_watcher.addPath(str(self._external_edit_path))

            logger.debug("Synced editor to external file", path=str(self._external_edit_path))
        except Exception as e:
            logger.error("Failed to sync to external file", error=str(e))

    @Slot()
    def _poll_external_file(self) -> None:
        """Poll external file for changes (fallback for unreliable QFileSystemWatcher)."""
        if not self._external_edit_path:
            return

        if not self._external_edit_path.exists():
            logger.warning(
                "External edit file no longer exists", path=str(self._external_edit_path)
            )
            return

        try:
            current_mtime = self._external_edit_path.stat().st_mtime

            # Check if file was modified externally
            if current_mtime > self._last_external_mtime:
                new_content = self._external_edit_path.read_text()

                logger.debug(
                    "File mtime changed",
                    old_mtime=self._last_external_mtime,
                    new_mtime=current_mtime,
                    content_changed=(new_content != self._last_external_content),
                )

                # Only update if content actually changed
                if new_content != self._last_external_content:
                    self._last_external_mtime = current_mtime
                    self._last_external_content = new_content

                    # Update editor
                    current_editor_content = self.editor.toPlainText()
                    if new_content != current_editor_content:
                        self._syncing_from_external = True

                        cursor = self.editor.textCursor()
                        pos = cursor.position()

                        self.editor.setPlainText(new_content)

                        cursor = self.editor.textCursor()
                        cursor.setPosition(min(pos, len(new_content)))
                        self.editor.setTextCursor(cursor)

                        self._syncing_from_external = False

                        self.status_bar.showMessage("Draft updated from Cursor", 3000)
                        logger.info("Synced from Cursor", path=str(self._external_edit_path))
                else:
                    # mtime changed but content same - just update mtime
                    self._last_external_mtime = current_mtime
        except Exception as e:
            logger.error("Failed to poll external file", error=str(e))

    @Slot(str)
    def _on_external_edit(self, path: str) -> None:
        """Handle external file modification."""
        file_path = Path(path)
        if not file_path.exists():
            return

        try:
            new_content = file_path.read_text()
            current_content = self.editor.toPlainText()

            if new_content != current_content:
                # Set flag to prevent sync loop
                self._syncing_from_external = True

                # Preserve cursor position approximately
                cursor = self.editor.textCursor()
                pos = cursor.position()

                self.editor.setPlainText(new_content)

                # Restore cursor position (clamped to new length)
                cursor = self.editor.textCursor()
                cursor.setPosition(min(pos, len(new_content)))
                self.editor.setTextCursor(cursor)

                # Clear flag
                self._syncing_from_external = False

                self.status_bar.showMessage("Draft updated from external editor", 3000)
                logger.debug("External edit synced", path=path)
        except Exception as e:
            logger.error("Failed to sync external edit", error=str(e))

        # Re-add path to watcher (some systems remove it after modification)
        if self._file_watcher and path not in self._file_watcher.files():
            self._file_watcher.addPath(path)

    def _insert_format(self, prefix: str, suffix: str) -> None:
        """Insert formatting around selection or at cursor."""
        cursor = self.editor.textCursor()
        if cursor.hasSelection():
            text = cursor.selectedText()
            cursor.insertText(f"{prefix}{text}{suffix}")
        else:
            cursor.insertText(f"{prefix}{suffix}")
            # Move cursor between markers
            cursor.movePosition(cursor.MoveOperation.Left, cursor.MoveMode.MoveAnchor, len(suffix))
            self.editor.setTextCursor(cursor)

    @Slot()
    def _insert_link(self) -> None:
        """Insert a markdown link."""
        cursor = self.editor.textCursor()
        if cursor.hasSelection():
            text = cursor.selectedText()
            cursor.insertText(f"[{text}](url)")
        else:
            cursor.insertText("[text](url)")
        self.editor.setTextCursor(cursor)

    @Slot()
    def _attach_file(self) -> None:
        """Open file dialog to attach files."""
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Attach Files",
            "",
            "All Files (*)",
        )
        for file_path in files:
            path = Path(file_path)
            if path not in self._attachments:
                self._attachments.append(path)

        self._update_attachments_display()

    def _update_attachments_display(self) -> None:
        """Update the attachments display."""
        if self._attachments:
            names = [p.name for p in self._attachments]
            self.attachments_list.setText(", ".join(names))
            self.attachments_widget.show()
        else:
            self.attachments_widget.hide()

    @Slot()
    def _send(self) -> None:
        """Start the send process with spell check and undo delay."""
        if self._sending:
            return

        # Validate fields
        if not self.to_field.text().strip():
            QMessageBox.warning(self, "Error", "Please enter at least one recipient.")
            self.to_field.setFocus()
            return

        if not self.subject_field.text().strip():
            result = QMessageBox.question(
                self,
                "No Subject",
                "Send without a subject?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if result != QMessageBox.StandardButton.Yes:
                self.subject_field.setFocus()
                return

        # Run spell check (with option to skip)
        text = self.editor.toPlainText()
        if text.strip():
            try:
                from picomail.ui.dialogs.spell_dialog import SpellCheckDialog, SpellChecker

                # Quick check if spell checker is available
                checker = SpellChecker()
                if not checker.is_available:
                    # Spell check not available, ask to continue
                    result = QMessageBox.question(
                        self,
                        "Spell Check Unavailable",
                        "Spell check is not available on this system. Send anyway?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    )
                    if result != QMessageBox.StandardButton.Yes:
                        return
                else:
                    # Check for errors first
                    errors = checker.check_text(text)
                    if errors:
                        # Show spell check dialog
                        accepted, corrected_text = SpellCheckDialog.check_and_correct(text, self)
                        if not accepted:
                            # User cancelled spell check
                            return
                        # Update editor with corrected text
                        if corrected_text != text:
                            self.editor.setPlainText(corrected_text)
                    # If no errors, proceed without dialog

            except Exception as e:
                # If spell check fails, ask if they want to continue
                logger.warning("Spell check error", error=str(e))
                result = QMessageBox.question(
                    self,
                    "Spell Check Error",
                    f"Spell check encountered an error: {e}\n\nSend anyway?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if result != QMessageBox.StandardButton.Yes:
                    return

        # Build message and queue for sending
        account_id = self.from_combo.currentData()
        account = next((a for a in self.accounts if a.id == account_id), None)

        if not account:
            QMessageBox.warning(self, "Error", "No account selected.")
            return

        try:
            raw_message = self._build_message(account)
            # Emit signal with message data for main window to handle
            self.message_queued.emit(account, raw_message, self._reply_to_message)
            # Close compose window immediately
            self.close()
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to prepare message:\n{e}")

    def _update_countdown(self) -> None:
        """Update the countdown display."""
        self.countdown_label.setText(f"Sending in {self._send_countdown}s...")

    @Slot()
    def _countdown_tick(self) -> None:
        """Handle countdown timer tick."""
        self._send_countdown -= 1

        if self._send_countdown <= 0:
            self._send_timer.stop()
            self._actually_send()
        else:
            self._update_countdown()

    @Slot()
    def _undo_send(self) -> None:
        """Cancel the pending send."""
        if self._send_timer:
            self._send_timer.stop()
            self._send_timer = None

        self._sending = False
        self.send_action.setEnabled(True)
        self.undo_send_button.hide()
        self.countdown_label.setText("")
        self.status_bar.showMessage("Send cancelled", 3000)

    def _actually_send(self) -> None:
        """Actually send the message."""
        self.countdown_label.setText("Sending...")

        # Get selected account
        account_id = self.from_combo.currentData()
        account = next((a for a in self.accounts if a.id == account_id), None)

        if not account:
            self._send_failed("No account selected")
            return

        # Build message
        try:
            raw_message = self._build_message(account)
            run_async(self._send_message(account, raw_message))
        except Exception as e:
            self._send_failed(str(e))

    async def _send_message(self, account, raw_message: bytes) -> None:
        """Send the message asynchronously."""
        try:
            if account.backend_type.value == "imap":
                from picomail.backends.imap_backend import IMAPBackend

                backend = IMAPBackend(account)

                from picomail.platform.keychain import CredentialManager

                creds = CredentialManager(account.id)
                password = creds.get_imap_password()

                await backend.connect()
                await backend.authenticate(password=password)
                await backend.send_message(raw_message)
                await backend.disconnect()

            self._send_succeeded()

        except Exception as e:
            logger.error("Failed to send message", error=str(e))
            self._send_failed(str(e))

    def _send_succeeded(self) -> None:
        """Handle successful send."""
        self._sending = False
        self.undo_send_button.hide()
        self.countdown_label.setText("")
        self.status_bar.showMessage("Message sent!", 3000)

        # Emit signal and close
        self.message_sent.emit(None)  # TODO: Return actual message
        self.close()

    def _send_failed(self, error: str) -> None:
        """Handle send failure."""
        self._sending = False
        self.send_action.setEnabled(True)
        self.undo_send_button.hide()
        self.countdown_label.setText("")

        QMessageBox.critical(self, "Send Failed", f"Failed to send message:\n{error}")

    def _build_message(self, account) -> bytes:
        """Build the email message."""
        # Get markdown and convert to HTML
        markdown_text = self.editor.toPlainText()

        try:
            import markdown2

            html_content = markdown2.markdown(
                markdown_text, extras=["fenced-code-blocks", "tables", "strike"]
            )
        except ImportError:
            html_content = f"<pre>{markdown_text}</pre>"

        # Create multipart message
        # Build text/html alternative part
        alt_part = email.mime.multipart.MIMEMultipart("alternative")

        text_part = email.mime.text.MIMEText(markdown_text, "plain", "utf-8")
        alt_part.attach(text_part)

        full_html = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="utf-8">
            <style>
                body {{ font-family: -apple-system, sans-serif; font-size: 14px; line-height: 1.6; }}
                pre, code {{ background: #f4f4f4; padding: 2px 6px; border-radius: 3px; }}
            </style>
        </head>
        <body>
            {html_content}
        </body>
        </html>
        """
        html_part = email.mime.text.MIMEText(full_html, "html", "utf-8")
        alt_part.attach(html_part)

        # If attachments, wrap in mixed; otherwise use alternative directly
        if self._attachments:
            msg = email.mime.multipart.MIMEMultipart("mixed")
            msg.attach(alt_part)

            for attachment_path in self._attachments:
                content_type, _ = mimetypes.guess_type(str(attachment_path))
                if content_type is None:
                    content_type = "application/octet-stream"
                maintype, subtype = content_type.split("/", 1)

                with open(attachment_path, "rb") as f:
                    attachment_data = f.read()

                attachment_part = email.mime.base.MIMEBase(maintype, subtype)
                attachment_part.set_payload(attachment_data)
                email.encoders.encode_base64(attachment_part)
                attachment_part.add_header(
                    "Content-Disposition",
                    "attachment",
                    filename=attachment_path.name,
                )
                msg.attach(attachment_part)
        else:
            msg = alt_part

        # Headers
        msg["From"] = f"{account.name} <{account.email}>"
        msg["To"] = self.to_field.text()
        if self.cc_field.text():
            msg["Cc"] = self.cc_field.text()
        msg["Subject"] = self.subject_field.text()
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg["Message-ID"] = email.utils.make_msgid(domain=account.email.split("@")[-1])

        # Reply headers
        if self._reply_to_message and self._reply_to_message.message_id:
            msg["In-Reply-To"] = f"<{self._reply_to_message.message_id}>"
            refs = self._reply_to_message.references or []
            refs.append(self._reply_to_message.message_id)
            msg["References"] = " ".join(f"<{r}>" for r in refs)

        return msg.as_bytes()

    @Slot()
    def _discard(self) -> None:
        """Discard the message."""
        if self.editor.toPlainText().strip():
            result = QMessageBox.question(
                self,
                "Discard Message",
                "Are you sure you want to discard this message?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if result != QMessageBox.StandardButton.Yes:
                return

        self.message_discarded.emit()
        self.close()

    def set_reply(self, message: Message, mode: str = "reply") -> None:
        """Set up the compose window for a reply.

        Args:
            message: Message to reply to
            mode: "reply", "reply_all", or "forward"
        """
        self._reply_to_message = message
        self._reply_mode = mode

        if mode == "forward":
            self.setWindowTitle("Forward")
            self.subject_field.set_text(f"Fwd: {message.subject}")
            self.to_field.setFocus()

            # Quote original message
            self._set_forward_content(message)

        else:
            self.setWindowTitle("Reply" if mode == "reply" else "Reply All")

            # Set subject
            subject = message.subject or ""
            if not subject.lower().startswith("re:"):
                subject = f"Re: {subject}"
            self.subject_field.set_text(subject)

            # Set recipients
            if message.from_address:
                self.to_field.set_text(str(message.from_address))

            if mode == "reply_all":
                # Add other recipients to Cc
                other_recipients = []
                if message.to_addresses:
                    other_recipients.extend(str(a) for a in message.to_addresses)
                if message.cc_addresses:
                    other_recipients.extend(str(a) for a in message.cc_addresses)

                # Remove our own address
                account_id = self.from_combo.currentData()
                account = next((a for a in self.accounts if a.id == account_id), None)
                if account:
                    other_recipients = [
                        r for r in other_recipients if account.email.lower() not in r.lower()
                    ]

                if other_recipients:
                    self._toggle_cc()
                    self.cc_field.set_text(", ".join(other_recipients))

            # Quote original message
            self._set_reply_content(message)

            self.editor.setFocus()

    def _set_reply_content(self, message: Message) -> None:
        """Set editor content for a reply."""
        # Format date
        date_str = ""
        if message.date_sent:
            date_str = message.date_sent.strftime("%B %d, %Y at %H:%M")

        from_str = str(message.from_address) if message.from_address else "Unknown"

        # Get quoted text
        quoted = ""
        if message.body_text:
            # Add > prefix to each line
            lines = message.body_text.strip().split("\n")
            quoted = "\n".join(f"> {line}" for line in lines)

        content = f"""

On {date_str}, {from_str} wrote:

{quoted}
"""
        self.editor.setPlainText(content)
        # Move cursor to beginning
        cursor = self.editor.textCursor()
        cursor.setPosition(0)
        self.editor.setTextCursor(cursor)

    def _set_forward_content(self, message: Message) -> None:
        """Set editor content for a forward."""
        # Format headers
        date_str = ""
        if message.date_sent:
            date_str = message.date_sent.strftime("%B %d, %Y at %H:%M")

        from_str = str(message.from_address) if message.from_address else "Unknown"
        to_str = ", ".join(str(a) for a in message.to_addresses) if message.to_addresses else ""
        subject = message.subject or "(no subject)"

        # Get original text
        body = message.body_text or ""

        content = f"""

---------- Forwarded message ---------
From: {from_str}
Date: {date_str}
Subject: {subject}
To: {to_str}

{body}
"""
        self.editor.setPlainText(content)
        # Move cursor to beginning
        cursor = self.editor.textCursor()
        cursor.setPosition(0)
        self.editor.setTextCursor(cursor)

    def _has_unsaved_content(self) -> bool:
        """Check if there's content worth saving as a draft."""
        # Check if there's any body content
        body = self.editor.toPlainText().strip()
        if not body:
            return False

        # If replying/forwarding, check if user added content beyond the quote
        if self._reply_mode:
            # Count lines that don't start with > (quote marker)
            user_lines = [line for line in body.split("\n") if not line.strip().startswith(">")]
            user_content = "\n".join(user_lines).strip()
            # Filter out the "On ... wrote:" line
            if user_content and "wrote:" not in user_content:
                return True
            # Check if there's content before the quote
            lines = body.split("\n")
            for line in lines:
                if line.strip().startswith(">") or "wrote:" in line:
                    break
                if line.strip():
                    return True
            return False

        return True

    def _save_draft(self) -> bool:
        """Save the current message as a draft.

        Returns:
            True if draft was saved successfully.
        """
        from datetime import datetime

        from picomail.core.models import Address, Message

        # Get selected account
        account_id = self.from_combo.currentData()
        account = next((a for a in self.accounts if a.id == account_id), None)
        if not account:
            return False

        # Find drafts folder for this account
        drafts_folder = self.db.get_folder_by_type(account_id, "drafts")
        if not drafts_folder:
            # No drafts folder - can't save
            logger.warning("No drafts folder found for account", account_id=account_id)
            return False

        # Build message
        to_text = self.to_field.text().strip()
        cc_text = self.cc_field.text().strip() if self.cc_field.isVisible() else ""
        subject = self.subject_field.text().strip()
        body = self.editor.toPlainText()

        draft = Message(
            account_id=account_id,
            folder_id=drafts_folder.id,
            subject=subject or "(No subject)",
            from_address=Address(email=account.email, name=account.name),
            to_addresses=Address.parse_list(to_text) if to_text else [],
            cc_addresses=Address.parse_list(cc_text) if cc_text else [],
            date_sent=datetime.now(),
            date_received=datetime.now(),
            body_text=body,
            snippet=body[:100] if body else "",
            is_read=True,
            is_draft=True,
        )

        # Set reply references if replying
        if self._reply_to_message:
            draft.in_reply_to = self._reply_to_message.message_id
            if self._reply_to_message.references:
                draft.references = self._reply_to_message.references.copy()
            if self._reply_to_message.message_id:
                draft.references.append(self._reply_to_message.message_id)

        try:
            self.db.save_message(draft)
            logger.info("Saved draft", subject=subject)
            return True
        except Exception as e:
            logger.error("Failed to save draft", error=str(e))
            return False

    def closeEvent(self, event) -> None:
        """Handle window close."""
        # Check for unsaved content
        if self._has_unsaved_content() and not self._sending:
            result = QMessageBox.question(
                self,
                "Save Draft?",
                "Do you want to save this message as a draft?",
                QMessageBox.StandardButton.Save
                | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Save,
            )

            if result == QMessageBox.StandardButton.Cancel:
                event.ignore()
                return
            elif result == QMessageBox.StandardButton.Save:
                if not self._save_draft():
                    # Failed to save - ask if user wants to discard anyway
                    retry = QMessageBox.warning(
                        self,
                        "Save Failed",
                        "Could not save draft. Discard message anyway?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    )
                    if retry != QMessageBox.StandardButton.Yes:
                        event.ignore()
                        return

        # Cancel any pending send
        if self._send_timer:
            self._send_timer.stop()

        # Cancel any pending sync timers
        if self._sync_to_external_timer:
            self._sync_to_external_timer.stop()
        if self._file_poll_timer:
            self._file_poll_timer.stop()

        # Clean up file watcher and temp file
        if self._file_watcher:
            self._file_watcher.removePaths(self._file_watcher.files())
        if self._external_edit_path and self._external_edit_path.exists():
            try:
                self._external_edit_path.unlink()
            except OSError:
                pass

        super().closeEvent(event)
