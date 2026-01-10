"""Main application window for PicoMail."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QSettings, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStatusBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from picomail.app import APP_NAME, APP_VERSION, get_data_dir, get_mail_dir
from picomail.core.storage import Database, MaildirStorage
from picomail.core.sync import SyncEngine, SyncProgress, SyncStatus
from picomail.ui.widgets.folder_tree import FolderTree
from picomail.ui.widgets.message_list import EmptyStateType, MessageList
from picomail.ui.widgets.message_view import MessageView
from picomail.ui.widgets.toast import ToastManager
from picomail.utils.async_helper import run_async

if TYPE_CHECKING:
    from picomail.core.models import Account, Folder, Message


@dataclass
class PendingUndo:
    """Stores data for an undoable action."""

    action: str  # "archive" or "delete"
    message_id: str
    original_folder_id: str
    target_folder_id: str
    message_subject: str  # For display


class MainWindow(QMainWindow):
    """Main application window with three-pane layout.

    Layout:
    ┌──────────┬─────────────────────┬───────────────────────────────────┐
    │ Sidebar  │   Message List      │      Message/Thread View          │
    │ (Folders)│                     │                                   │
    └──────────┴─────────────────────┴───────────────────────────────────┘
    """

    # Signals
    folder_selected = Signal(object)  # Folder
    message_selected = Signal(object)  # Message

    def __init__(self) -> None:
        super().__init__()

        # Initialize state variables first (before any signals fire)
        self._pending_send: dict | None = None
        self._send_timer: QTimer | None = None
        self._send_countdown = 0
        self._in_search_mode = False
        self._pending_undo: PendingUndo | None = None

        # Initialize storage
        self._init_storage()

        # Set up window
        self.setWindowTitle(f"{APP_NAME} {APP_VERSION}")
        self.setMinimumSize(1000, 600)
        self.resize(1400, 800)

        # Create UI components
        self._create_actions()
        self._create_menu_bar()
        self._create_toolbar()
        self._create_central_widget()
        self._create_status_bar()

        # Toast notification manager (after UI is created)
        self._toast_manager = ToastManager(self)

        # Connect signals
        self._connect_signals()

        # Load initial data
        self._load_data()

        # Set up vim-style keybindings
        self._setup_keybindings()

        # Restore window state from previous session
        self._restore_window_state()

        # Start sync engine after window is ready
        # Delay sync start to ensure UI is fully painted and responsive first
        QTimer.singleShot(1000, self._start_sync_engine)

    def _init_storage(self) -> None:
        """Initialize database and maildir storage."""
        data_dir = get_data_dir()

        # Initialize database
        self.db = Database(data_dir / "index.db")
        self.db.initialize()

        # Initialize maildir storage
        self.maildir = MaildirStorage(get_mail_dir())

        # Initialize sync engine
        self.sync_engine = SyncEngine(self.db, self.maildir)
        self.sync_engine.on_progress(self._on_sync_progress)
        self.sync_engine.on_status_change(self._on_sync_status_change)
        self.sync_engine.on_new_message(self._on_new_message_received)

    def _create_actions(self) -> None:
        """Create menu and toolbar actions."""
        # Compose
        self.action_compose = QAction("Compose", self)
        self.action_compose.setShortcut(QKeySequence("Ctrl+N"))
        self.action_compose.setToolTip("Compose new message (Ctrl+N)")

        # Reply
        self.action_reply = QAction("Reply", self)
        self.action_reply.setShortcut(QKeySequence("Ctrl+R"))
        self.action_reply.setToolTip("Reply to message (Ctrl+R)")

        # Reply All
        self.action_reply_all = QAction("Reply All", self)
        self.action_reply_all.setShortcut(QKeySequence("Ctrl+Shift+R"))
        self.action_reply_all.setToolTip("Reply to all (Ctrl+Shift+R)")

        # Forward
        self.action_forward = QAction("Forward", self)
        self.action_forward.setShortcut(QKeySequence("Ctrl+F"))
        self.action_forward.setToolTip("Forward message (Ctrl+F)")

        # Archive
        self.action_archive = QAction("Archive", self)
        self.action_archive.setShortcut(QKeySequence("E"))
        self.action_archive.setToolTip("Archive message (E)")

        # Delete
        self.action_delete = QAction("Delete", self)
        self.action_delete.setShortcut(QKeySequence("Delete"))
        self.action_delete.setToolTip("Delete message (Delete)")

        # Refresh
        self.action_refresh = QAction("Refresh", self)
        self.action_refresh.setShortcut(QKeySequence("Ctrl+Shift+N"))
        self.action_refresh.setToolTip("Sync all accounts (Ctrl+Shift+N)")

        # Command Palette
        self.action_command_palette = QAction("Command Palette", self)
        self.action_command_palette.setShortcut(QKeySequence("Ctrl+K"))
        self.action_command_palette.setToolTip("Open command palette (Ctrl+K)")

        # Add Account
        self.action_add_account = QAction("Add Account...", self)
        self.action_add_account.setToolTip("Add a new email account")

        # Snooze
        self.action_snooze = QAction("Snooze", self)
        self.action_snooze.setShortcut(QKeySequence("H"))
        self.action_snooze.setToolTip("Snooze message (H)")

    def _create_menu_bar(self) -> None:
        """Create application menu bar."""
        menu_bar = self.menuBar()

        # Tools menu
        tools_menu = menu_bar.addMenu("Tools")

        languagetool_action = tools_menu.addAction("LanguageTool Settings...")
        languagetool_action.triggered.connect(self._show_languagetool_settings)

        tools_menu.addSeparator()

        rebuild_index_action = tools_menu.addAction("Rebuild Index from Maildir")
        rebuild_index_action.triggered.connect(self._rebuild_index_from_maildir)

        migrate_eml_action = tools_menu.addAction("Add .eml Extension to Mail Files")
        migrate_eml_action.triggered.connect(self._migrate_to_eml_extension)

        # Help menu
        help_menu = menu_bar.addMenu("Help")

        shortcuts_action = help_menu.addAction("Keyboard Shortcuts")
        shortcuts_action.setShortcut(QKeySequence("?"))
        shortcuts_action.triggered.connect(self._show_shortcuts_help)

        help_menu.addSeparator()

        open_db_action = help_menu.addAction("Open Database in TablePlus")
        open_db_action.triggered.connect(self._open_database_in_tableplus)

        reveal_data_action = help_menu.addAction("Reveal Data Folder in Finder")
        reveal_data_action.triggered.connect(self._reveal_data_folder)

    def _show_languagetool_settings(self) -> None:
        """Show LanguageTool settings dialog."""
        from picomail.ui.dialogs.languagetool_settings import LanguageToolSettingsDialog

        dialog = LanguageToolSettingsDialog(self)
        dialog.exec()

    def _show_shortcuts_help(self) -> None:
        """Show keyboard shortcuts help dialog."""
        from picomail.ui.dialogs.shortcuts_help import ShortcutsHelpDialog

        dialog = ShortcutsHelpDialog(self)
        dialog.exec()

    def _rebuild_index_from_maildir(self) -> None:
        """Rebuild database index from existing Maildir files."""
        from picomail.utils.async_helper import run_async

        accounts = self.db.get_all_accounts()
        if not accounts:
            self.sync_label.setText("No accounts to index")
            return

        self.sync_label.setText("Rebuilding index from Maildir...")

        async def rebuild_all():
            total = 0
            for account in accounts:
                count = await self.sync_engine.rebuild_index_from_maildir(account)
                total += count
            self.sync_label.setText(f"Indexed {total} messages from Maildir")
            self._reload_folder_tree()
            self._refresh_current_folder()

        run_async(rebuild_all())

    def _migrate_to_eml_extension(self) -> None:
        """Migrate Maildir files to have .eml extension."""
        self.sync_label.setText("Migrating files to .eml extension...")

        migrated, skipped = self.maildir.migrate_to_eml_extension()

        if migrated > 0:
            self.sync_label.setText(f"Migrated {migrated} files to .eml (skipped {skipped})")
            # Rebuild index to update paths in database
            QMessageBox.information(
                self,
                "Migration Complete",
                f"Renamed {migrated} files to have .eml extension.\n\n"
                f"Please run 'Rebuild Index from Maildir' to update the database paths.",
            )
        else:
            self.sync_label.setText(f"No files to migrate ({skipped} already have .eml)")

    def _open_database_in_tableplus(self) -> None:
        """Open the database in TablePlus."""
        import subprocess

        subprocess.run(["open", "-a", "TablePlus", str(self.db.db_path)])

    def _reveal_data_folder(self) -> None:
        """Reveal the data folder in Finder."""
        import subprocess

        subprocess.run(["open", "-R", str(self.db.db_path)])

    def _create_toolbar(self) -> None:
        """Create main toolbar."""
        toolbar = QToolBar("Main Toolbar")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        toolbar.addAction(self.action_compose)
        toolbar.addSeparator()
        toolbar.addAction(self.action_reply)
        toolbar.addAction(self.action_reply_all)
        toolbar.addAction(self.action_forward)
        toolbar.addSeparator()
        toolbar.addAction(self.action_archive)
        toolbar.addAction(self.action_delete)
        toolbar.addSeparator()
        toolbar.addAction(self.action_refresh)
        toolbar.addSeparator()
        toolbar.addAction(self.action_add_account)

        # Spacer to push search to the right
        spacer = QWidget()
        spacer.setSizePolicy(
            spacer.sizePolicy().horizontalPolicy().Expanding,
            spacer.sizePolicy().verticalPolicy().Preferred,
        )
        toolbar.addWidget(spacer)

        # Search field
        self.search_field = QLineEdit()
        self.search_field.setPlaceholderText("Search messages... (/)")
        self.search_field.setMaximumWidth(250)
        self.search_field.setClearButtonEnabled(True)
        self.search_field.returnPressed.connect(self._on_search)
        toolbar.addWidget(self.search_field)

    def _create_central_widget(self) -> None:
        """Create the main three-pane layout."""
        central = QWidget()
        self.setCentralWidget(central)

        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Create splitter for three panes
        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left pane: Folder tree
        self.folder_tree = FolderTree()
        self.folder_tree.setMinimumWidth(150)
        self.folder_tree.setMaximumWidth(300)
        self.splitter.addWidget(self.folder_tree)

        # Middle pane: Message list
        self.message_list = MessageList()
        self.message_list.setMinimumWidth(250)
        self.splitter.addWidget(self.message_list)

        # Right pane: Message view
        self.message_view = MessageView()
        self.message_view.setMinimumWidth(400)
        self.splitter.addWidget(self.message_view)

        # Set initial sizes (200, 350, 850 for 1400px window)
        self.splitter.setSizes([200, 350, 850])

        layout.addWidget(self.splitter)

    def _create_status_bar(self) -> None:
        """Create status bar."""
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

        # Sync status
        self.sync_label = QLabel("Ready")
        self.status_bar.addWidget(self.sync_label)

        # Sync progress bar (hidden by default)
        self.sync_progress = QProgressBar()
        self.sync_progress.setMaximumWidth(200)
        self.sync_progress.setTextVisible(True)
        self.sync_progress.hide()
        self.status_bar.addWidget(self.sync_progress)

        # Unread count
        self.unread_label = QLabel("")
        self.status_bar.addPermanentWidget(self.unread_label)

        # Pending send countdown (hidden by default)
        self.send_countdown_label = QLabel("")
        self.send_countdown_label.setStyleSheet("color: #ff6b6b; font-weight: bold;")
        self.send_countdown_label.hide()
        self.status_bar.addPermanentWidget(self.send_countdown_label)

        # Undo send button (hidden by default)
        self.undo_send_button = QPushButton("Undo Send")
        self.undo_send_button.clicked.connect(self._on_undo_send)
        self.undo_send_button.hide()
        self.status_bar.addPermanentWidget(self.undo_send_button)

        # Last sync time
        self.last_sync_label = QLabel("")
        self.status_bar.addPermanentWidget(self.last_sync_label)

    def _connect_signals(self) -> None:
        """Connect widget signals."""
        # Folder tree -> Message list
        self.folder_tree.folder_selected.connect(self._on_folder_selected)

        # Message list -> Message view
        self.message_list.message_selected.connect(self._on_message_selected)
        self.message_list.message_double_clicked.connect(self._on_message_double_clicked)

        # Message list action signals (from keyboard shortcuts and context menu)
        self.message_list.reply_requested.connect(self._on_reply_message)
        self.message_list.reply_all_requested.connect(self._on_reply_all_message)
        self.message_list.forward_requested.connect(self._on_forward_message)
        self.message_list.archive_requested.connect(self._on_archive_message)
        self.message_list.delete_requested.connect(self._on_delete_message)
        self.message_list.junk_requested.connect(self._on_junk_message)

        # Context menu actions
        self.message_list.show_in_finder_requested.connect(self._on_show_in_finder)
        self.message_list.export_as_eml_requested.connect(self._on_export_as_eml)
        self.message_list.copy_message_id_requested.connect(self._on_copy_message_id)

        # Flag changes
        self.message_list.flag_toggled.connect(self._on_flag_toggled)

        # Actions
        self.action_compose.triggered.connect(self._on_compose)
        self.action_reply.triggered.connect(self._on_reply)
        self.action_reply_all.triggered.connect(self._on_reply_all)
        self.action_forward.triggered.connect(self._on_forward)
        self.action_archive.triggered.connect(self._on_archive)
        self.action_delete.triggered.connect(self._on_delete)
        self.action_refresh.triggered.connect(self._on_refresh)
        self.action_command_palette.triggered.connect(self._on_command_palette)
        self.action_add_account.triggered.connect(self._on_add_account)
        self.action_snooze.triggered.connect(self._on_snooze)

        # Clear search when folder changes
        self.search_field.textChanged.connect(self._on_search_text_changed)

    def _setup_keybindings(self) -> None:
        """Set up vim-style keybindings."""
        # These keybindings work when message list has focus
        # j/k - move down/up
        # o/Enter - open message
        # d - delete
        # e - archive
        # s - star/flag
        # r - reply
        # a - reply all
        # f - forward
        # c - compose
        # / - search
        pass  # Will be implemented in MessageList widget

    def _start_sync_engine(self) -> None:
        """Start the sync engine."""
        accounts = self.db.get_all_accounts()
        if accounts:
            self.sync_label.setText("Syncing...")
            run_async(self.sync_engine.start())

    def _load_data(self) -> None:
        """Load initial data from database (cached, instant)."""
        # Load accounts
        accounts = self.db.get_all_accounts()

        if not accounts:
            # No accounts - show welcome message
            self.sync_label.setText("No accounts configured. Click 'Add Account' to get started.")
            return

        # Build folder tree from cached data
        for account in accounts:
            folders = self.db.get_folders_for_account(account.id)
            self.folder_tree.add_account(account, folders)

        # Update unread count from cache
        self._update_unread_count()

        # Select inbox and load cached messages immediately
        self.folder_tree.select_unified_inbox()

        # Show status - sync will start shortly
        self.sync_label.setText("Ready (sync starting...)")

    def _update_unread_count(self) -> None:
        """Update the unread count display."""
        count = self.db.get_unified_unread_count("inbox")
        if count > 0:
            self.unread_label.setText(f"{count} unread")
        else:
            self.unread_label.setText("")

    @Slot(object)
    def _on_folder_selected(self, folder: Folder | None) -> None:
        """Handle folder selection."""
        # Exit search mode when folder changes (unless search field has text)
        if self._in_search_mode and not self.search_field.text().strip():
            self._in_search_mode = False
            self.sync_label.setText("Ready")

        # Skip folder load if in active search mode
        if self._in_search_mode:
            return

        # Show loading state while fetching
        self.message_list.show_loading()

        if folder is None:
            # Unified inbox selected
            messages = self.db.get_unified_messages("inbox")
            # Use celebratory empty state for empty inbox
            empty_state = EmptyStateType.ALL_CAUGHT_UP
        else:
            messages = self.db.get_messages_for_folder(folder.id)
            # Use standard empty state for other folders
            empty_state = EmptyStateType.NO_MESSAGES

        self.message_list.set_messages(messages, empty_state=empty_state)
        self.folder_selected.emit(folder)

    @Slot(object)
    def _on_message_selected(self, message: Message | None) -> None:
        """Handle message selection."""
        if message is None:
            self.message_view.set_message(None)
            self.message_selected.emit(None)
            return

        # Load body from Maildir if needed
        if message.maildir_path and not message.body_html and not message.body_text:
            parsed = self.maildir.parse_message(message.maildir_path)
            if parsed:
                message.body_text = self.maildir.extract_body_text(parsed)
                message.body_html = self.maildir.extract_body_html(parsed)

        # Show message with body
        self.message_view.set_message(message)
        self.message_selected.emit(message)

        # Mark as read if not already
        if not message.is_read:
            message.is_read = True
            self.db.update_message_flags(message.id, is_read=True)
            if message.maildir_path:
                # update_flags moves file from new/ to cur/ and returns new path
                new_path = self.maildir.update_flags(message.maildir_path, is_read=True)
                if new_path and new_path != message.maildir_path:
                    message.maildir_path = new_path
                    self.db.update_message_path(message.id, new_path)
            self._update_unread_count()

    @Slot(object)
    def _on_message_double_clicked(self, message: Message) -> None:
        """Handle message double-click (open in new window)."""
        # TODO: Open message in separate window
        pass

    @Slot()
    def _on_compose(self) -> None:
        """Open compose window."""
        accounts = self.db.get_all_accounts()
        if not accounts:
            QMessageBox.warning(self, "Error", "No accounts configured. Add an account first.")
            return

        from picomail.ui.compose import ComposeWindow

        self._compose_window = ComposeWindow(self.db, accounts, self)
        self._compose_window.message_sent.connect(self._on_message_sent)
        self._compose_window.message_queued.connect(self._on_message_queued)
        self._compose_window.show()

    @Slot()
    def _on_reply(self) -> None:
        """Reply to selected message (toolbar action)."""
        message = self.message_list.get_selected_message()
        if message:
            self._open_compose_reply(message, "reply")

    @Slot(object)
    def _on_reply_message(self, message: Message) -> None:
        """Reply to specified message (from signal)."""
        self._open_compose_reply(message, "reply")

    @Slot()
    def _on_reply_all(self) -> None:
        """Reply all to selected message (toolbar action)."""
        message = self.message_list.get_selected_message()
        if message:
            self._open_compose_reply(message, "reply_all")

    @Slot(object)
    def _on_reply_all_message(self, message: Message) -> None:
        """Reply all to specified message (from signal)."""
        self._open_compose_reply(message, "reply_all")

    @Slot()
    def _on_forward(self) -> None:
        """Forward selected message (toolbar action)."""
        message = self.message_list.get_selected_message()
        if message:
            self._open_compose_reply(message, "forward")

    @Slot(object)
    def _on_forward_message(self, message: Message) -> None:
        """Forward specified message (from signal)."""
        self._open_compose_reply(message, "forward")

    def _open_compose_reply(self, message: Message, mode: str) -> None:
        """Open compose window for reply/forward."""
        accounts = self.db.get_all_accounts()
        if not accounts:
            QMessageBox.warning(self, "Error", "No accounts configured.")
            return

        # Load full message content if needed
        if message.maildir_path and not message.body_text:
            parsed = self.maildir.parse_message(message.maildir_path)
            if parsed:
                message.body_text = self.maildir.extract_body_text(parsed)

        from picomail.ui.compose import ComposeWindow

        self._compose_window = ComposeWindow(self.db, accounts, self)
        self._compose_window.set_reply(message, mode)
        self._compose_window.message_sent.connect(self._on_message_sent)
        self._compose_window.message_queued.connect(self._on_message_queued)
        self._compose_window.show()

    @Slot(object)
    def _on_message_sent(self, message) -> None:
        """Handle message sent from compose window."""
        self.sync_label.setText("Message sent!")
        # Refresh sent folder if viewing it
        current_folder = self.folder_tree.get_selected_folder()
        if current_folder and current_folder.folder_type.value == "sent":
            messages = self.db.get_messages_for_folder(current_folder.id)
            self.message_list.set_messages(messages)

    @Slot(object, bytes, object)
    def _on_message_queued(self, account, raw_message: bytes, reply_to) -> None:
        """Handle message queued for sending with delay."""
        # Store pending send data
        self._pending_send = {
            "account": account,
            "raw_message": raw_message,
            "reply_to": reply_to,
        }
        self._send_countdown = 30  # 30 second delay

        # Show countdown UI
        self.send_countdown_label.setText(f"Sending in {self._send_countdown}s...")
        self.send_countdown_label.show()
        self.undo_send_button.show()
        self.sync_label.setText("Message queued")

        # Start countdown timer
        self._send_timer = QTimer()
        self._send_timer.timeout.connect(self._on_send_countdown_tick)
        self._send_timer.start(1000)

    @Slot()
    def _on_send_countdown_tick(self) -> None:
        """Handle countdown timer tick."""
        self._send_countdown -= 1

        if self._send_countdown <= 0:
            self._send_timer.stop()
            self._actually_send_message()
        else:
            self.send_countdown_label.setText(f"Sending in {self._send_countdown}s...")

    @Slot()
    def _on_undo_send(self) -> None:
        """Cancel the pending send."""
        if self._send_timer:
            self._send_timer.stop()
            self._send_timer = None

        self._pending_send = None
        self.send_countdown_label.hide()
        self.undo_send_button.hide()
        self.sync_label.setText("Send cancelled")

    def _actually_send_message(self) -> None:
        """Actually send the queued message."""
        if not self._pending_send:
            return

        self.send_countdown_label.setText("Sending...")
        self.undo_send_button.hide()

        account = self._pending_send["account"]
        raw_message = self._pending_send["raw_message"]

        # Send asynchronously
        run_async(self._send_message_async(account, raw_message))

    async def _send_message_async(self, account, raw_message: bytes) -> None:
        """Send the message asynchronously."""
        try:
            from picomail.core.models import BackendType

            if account.backend_type == BackendType.IMAP:
                from picomail.backends.imap_backend import IMAPBackend

                backend = IMAPBackend(account)

                from picomail.platform.keychain import CredentialManager

                creds = CredentialManager(account.id)
                password = creds.get_imap_password()

                await backend.connect()
                await backend.authenticate(password=password)
                await backend.send_message(raw_message)
                await backend.disconnect()

            elif account.backend_type == BackendType.GMAIL:
                from picomail.backends.gmail_backend import GmailBackend

                backend = GmailBackend(account)
                await backend.connect()
                await backend.send_message(raw_message)
                await backend.disconnect()

            # Success
            self._pending_send = None
            self.send_countdown_label.hide()
            self.sync_label.setText("Message sent!")

        except Exception as e:
            self._pending_send = None
            self.send_countdown_label.hide()
            self.sync_label.setText(f"Send failed: {e}")
            QMessageBox.critical(self, "Send Failed", f"Failed to send message:\n{e}")

    @Slot()
    def _on_archive(self) -> None:
        """Archive selected message (toolbar action)."""
        message = self.message_list.get_selected_message()
        if not message:
            return

        run_async(self._move_message_to_folder(message, "archive", show_toast=True))

    @Slot(object)
    def _on_archive_message(self, message: Message) -> None:
        """Archive specified message (from signal)."""
        run_async(self._move_message_to_folder(message, "archive", show_toast=True))

    @Slot()
    def _on_delete(self) -> None:
        """Delete selected message (toolbar action)."""
        message = self.message_list.get_selected_message()
        if not message:
            return

        run_async(self._move_message_to_folder(message, "trash", show_toast=True))

    @Slot(object)
    def _on_delete_message(self, message: Message) -> None:
        """Delete specified message (from signal)."""
        run_async(self._move_message_to_folder(message, "trash", show_toast=True))

    @Slot(object)
    def _on_junk_message(self, message: Message) -> None:
        """Move message to junk/spam folder (from signal)."""
        run_async(self._move_message_to_folder(message, "spam", show_toast=True))

    @Slot(object, bool)
    def _on_flag_toggled(self, message: Message, is_flagged: bool) -> None:
        """Handle flag toggle - persist to database."""
        self.db.update_message_flags(message.id, is_flagged=is_flagged)

    async def _move_message_to_folder(
        self, message: Message, target_type: str, show_toast: bool = False
    ) -> None:
        """Move a message to archive or trash folder.

        Args:
            message: Message to move
            target_type: "archive" or "trash"
            show_toast: Whether to show a toast notification with undo option
        """
        try:
            account = self.db.get_account(message.account_id)
            if not account:
                self.sync_label.setText("Account not found")
                return

            # Get source folder
            source_folder = self.db.get_folder(message.folder_id)
            if not source_folder:
                self.sync_label.setText("Source folder not found")
                return

            # Find target folder
            target_folder = self.db.get_folder_by_type(account.id, target_type)
            if not target_folder:
                self.sync_label.setText(f"No {target_type} folder found")
                return

            # Store undo data before making changes
            undo_data = PendingUndo(
                action=target_type,
                message_id=message.id,
                original_folder_id=source_folder.id,
                target_folder_id=target_folder.id,
                message_subject=message.subject or "(no subject)",
            )

            # Get backend and move on server
            backend = await self.sync_engine.get_backend(account)
            new_uid = await backend.move_message(
                message.remote_uid,
                source_folder.remote_name,
                target_folder.remote_name,
            )

            # Update local storage
            if message.maildir_path:
                self.maildir.delete_message(message.maildir_path)

            # Update database - delete from old location
            self.db.delete_message(message.id)
            self.db.update_folder_counts(source_folder.id)
            self.db.update_folder_counts(target_folder.id)

            # Refresh message list
            current_folder = self.folder_tree.get_selected_folder()
            if current_folder:
                messages = self.db.get_messages_for_folder(current_folder.id)
            else:
                messages = self.db.get_unified_messages("inbox")
            self.message_list.set_messages(messages)
            self.message_view.set_message(None)

            action = "Archived" if target_type == "archive" else "Deleted"
            self._update_unread_count()

            # Show toast with undo option
            if show_toast:
                self._pending_undo = undo_data
                self._toast_manager.show_undo(
                    f"{action} message",
                    self._undo_last_action,
                )
            else:
                self.sync_label.setText(f"{action} message")

        except Exception as e:
            if show_toast:
                self._toast_manager.show_error(f"Move failed: {e}")
            else:
                self.sync_label.setText(f"Move failed: {e}")

    def _on_show_in_finder(self, message: Message) -> None:
        """Open Finder and reveal the message file."""
        if not message.maildir_path:
            self.sync_label.setText("Message has no local file")
            return

        # Construct full path
        full_path = self.maildir.base_path / message.maildir_path
        if not full_path.exists():
            self.sync_label.setText("Message file not found")
            return

        # Use macOS 'open -R' to reveal the file in Finder
        subprocess.run(["open", "-R", str(full_path)], check=False)

    def _on_export_as_eml(self, message: Message) -> None:
        """Export the message as a .eml file to Downloads."""
        if not message.maildir_path:
            self.sync_label.setText("Message has no local file")
            return

        # Construct source path
        source_path = self.maildir.base_path / message.maildir_path
        if not source_path.exists():
            self.sync_label.setText("Message file not found")
            return

        # Create a safe filename from subject
        subject = message.subject or "no-subject"
        # Remove characters that are invalid in filenames
        safe_subject = "".join(c for c in subject if c not in r'<>:"/\|?*')
        safe_subject = safe_subject[:50].strip()  # Limit length
        if not safe_subject:
            safe_subject = "message"

        # Export to Downloads folder
        downloads = Path.home() / "Downloads"
        dest_path = downloads / f"{safe_subject}.eml"

        # Handle duplicate filenames
        counter = 1
        while dest_path.exists():
            dest_path = downloads / f"{safe_subject} ({counter}).eml"
            counter += 1

        try:
            shutil.copy2(source_path, dest_path)
            self.sync_label.setText(f"Exported to {dest_path.name}")
            # Open Finder and select the exported file
            subprocess.run(["open", "-R", str(dest_path)], check=False)
        except OSError as e:
            self.sync_label.setText(f"Export failed: {e}")

    def _on_copy_message_id(self, message: Message) -> None:
        """Copy the message ID to the clipboard."""
        clipboard = QApplication.clipboard()
        if clipboard and message.message_id:
            clipboard.setText(message.message_id)
            self.sync_label.setText("Message ID copied to clipboard")
        elif clipboard and message.id:
            clipboard.setText(message.id)
            self.sync_label.setText("Message ID copied to clipboard")
        else:
            self.sync_label.setText("No message ID available")

    @Slot()
    def _on_refresh(self) -> None:
        """Refresh/sync all accounts."""
        self.sync_label.setText("Syncing...")
        run_async(self.sync_engine.sync_all_accounts())

    @Slot()
    def _on_command_palette(self) -> None:
        """Open command palette."""
        # TODO: Implement command palette
        self.sync_label.setText("Command palette not yet implemented")

    @Slot()
    def _on_search(self) -> None:
        """Execute search query."""
        query = self.search_field.text().strip()
        if not query:
            self._exit_search_mode()
            return

        try:
            self._in_search_mode = True
            self.message_list.show_loading()
            messages = self.db.search_messages(query)
            self.message_list.set_messages(
                messages,
                empty_state=EmptyStateType.NO_SEARCH_RESULTS,
            )
            if messages:
                self.sync_label.setText(f"Search: {len(messages)} results for '{query}'")
            else:
                self.sync_label.setText(f"No results for '{query}'")
        except Exception as e:
            self.sync_label.setText(f"Search failed: {e}")

    @Slot(str)
    def _on_search_text_changed(self, text: str) -> None:
        """Handle search text changes."""
        if not text.strip() and self._in_search_mode:
            self._exit_search_mode()

    def _exit_search_mode(self) -> None:
        """Exit search mode and return to folder view."""
        self._in_search_mode = False
        current_folder = self.folder_tree.get_selected_folder()
        if current_folder:
            messages = self.db.get_messages_for_folder(current_folder.id)
            empty_state = EmptyStateType.NO_MESSAGES
        else:
            messages = self.db.get_unified_messages("inbox")
            empty_state = EmptyStateType.ALL_CAUGHT_UP
        self.message_list.set_messages(messages, empty_state=empty_state)
        self.sync_label.setText("Ready")

    @Slot()
    def _on_snooze(self) -> None:
        """Snooze selected message."""
        message = self.message_list.get_selected_message()
        if not message:
            return

        # Show snooze options menu
        menu = QMenu(self)
        menu.addAction("1 hour", lambda: self._snooze_message(message, hours=1))
        menu.addAction("3 hours", lambda: self._snooze_message(message, hours=3))
        menu.addAction("Tomorrow morning", lambda: self._snooze_message(message, tomorrow=True))
        menu.addAction("Next week", lambda: self._snooze_message(message, days=7))
        menu.addAction("Custom...", lambda: self._snooze_message_custom(message))

        if message.snoozed_until:
            menu.addSeparator()
            menu.addAction("Remove snooze", lambda: self._unsnooze_message(message))

        menu.exec(self.mapToGlobal(self.message_list.pos()))

    def _snooze_message(
        self,
        message: Message,
        hours: int = 0,
        days: int = 0,
        tomorrow: bool = False,
    ) -> None:
        """Snooze a message until a specified time."""
        now = datetime.now()

        if tomorrow:
            # Tomorrow at 9 AM
            until = (now + timedelta(days=1)).replace(hour=9, minute=0, second=0)
        else:
            until = now + timedelta(hours=hours, days=days)

        self.db.snooze_message(message.id, until)
        message.snoozed_until = until
        self.sync_label.setText(f"Snoozed until {until.strftime('%b %d, %H:%M')}")

    def _snooze_message_custom(self, message: Message) -> None:
        """Show dialog for custom snooze duration."""
        hours, ok = QInputDialog.getInt(
            self,
            "Snooze",
            "Snooze for how many hours?",
            value=24,
            min=1,
            max=720,  # 30 days
        )
        if ok:
            self._snooze_message(message, hours=hours)

    def _unsnooze_message(self, message: Message) -> None:
        """Remove snooze from a message."""
        self.db.unsnooze_message(message.id)
        message.snoozed_until = None
        self.sync_label.setText("Snooze removed")

    @Slot()
    def _on_add_account(self) -> None:
        """Open account setup wizard."""
        from picomail.ui.dialogs.account_wizard import AccountWizard

        wizard = AccountWizard(self.db, self)
        wizard.account_created.connect(self._on_account_created)
        wizard.exec()

    @Slot(object)
    def _on_account_created(self, account: Account) -> None:
        """Handle new account creation."""
        # Add to folder tree (will be populated after sync)
        self.folder_tree.add_account(account, [])

        # Trigger sync for the new account
        self.sync_label.setText(f"Syncing {account.name}...")
        run_async(self.sync_engine.sync_account(account))

    def _on_sync_progress(self, progress: SyncProgress) -> None:
        """Handle sync progress update."""
        self.sync_label.setText(progress.message)

        # Show/update progress bar when downloading messages
        if progress.total > 0:
            self.sync_progress.setMaximum(progress.total)
            self.sync_progress.setValue(progress.current)
            self.sync_progress.show()

            # Refresh message list periodically during download (every 50 messages)
            if progress.current > 0 and progress.current % 50 == 0:
                self._refresh_current_folder()
        else:
            self.sync_progress.hide()

    def _refresh_current_folder(self) -> None:
        """Refresh the message list for the currently selected folder."""
        current_folder = self.folder_tree.get_selected_folder()
        if current_folder is None:
            # Unified inbox
            messages = self.db.get_unified_messages("inbox")
        else:
            messages = self.db.get_messages_for_folder(current_folder.id)
        self.message_list.set_messages(messages, preserve_selection=True)

    def _on_sync_status_change(self, account_id: str, status: SyncStatus) -> None:
        """Handle sync status change."""
        if status == SyncStatus.IDLE:
            self.sync_label.setText("Ready")
            self.sync_progress.hide()
            self._reload_folder_tree()
            self._refresh_current_folder()
            self._update_unread_count()
        elif status == SyncStatus.SYNCING:
            self.sync_label.setText("Syncing...")
        elif status == SyncStatus.ERROR:
            self.sync_progress.hide()
            state = self.sync_engine.get_status(account_id)
            error = state.last_error if state else "Unknown error"
            self.sync_label.setText(f"Sync error: {error}")

    def _on_new_message_received(self, message: Message) -> None:
        """Handle new message notification."""
        # Update UI if viewing the folder
        current_folder = self.folder_tree.get_selected_folder()
        if current_folder and current_folder.id == message.folder_id:
            # Refresh message list
            messages = self.db.get_messages_for_folder(current_folder.id)
            self.message_list.set_messages(messages, preserve_selection=True)

        self._update_unread_count()

        # Show native macOS notification
        self._show_notification(message)

    def _show_notification(self, message: Message) -> None:
        """Show a native macOS notification for a new message."""
        try:
            from mac_notifications import client

            sender = message.get_display_from()
            subject = message.subject or "(no subject)"

            client.create_notification(
                title=f"New email from {sender}",
                subtitle=subject,
                text=message.snippet or "",
            )
        except ImportError:
            # mac-notifications not installed, skip
            pass
        except Exception:
            # Notification failed, not critical
            pass

    def _reload_folder_tree(self) -> None:
        """Reload the folder tree from database, preserving current selection."""
        # Remember current selection
        current_folder = self.folder_tree.get_selected_folder()
        current_folder_id = current_folder.id if current_folder else None

        # Clear and rebuild
        self.folder_tree.model.clear()
        self.folder_tree._setup_model()

        accounts = self.db.get_all_accounts()
        for account in accounts:
            folders = self.db.get_folders_for_account(account.id)
            self.folder_tree.add_account(account, folders)

        # Restore previous selection, or default to unified inbox
        if current_folder_id:
            self.folder_tree.select_folder(current_folder_id)
        else:
            self.folder_tree.select_unified_inbox()

    # -------------------- Undo Actions --------------------

    def _undo_last_action(self) -> None:
        """Undo the last archive/delete action."""
        if not self._pending_undo:
            return

        undo = self._pending_undo
        self._pending_undo = None

        # Trigger a sync to fetch the message back from its new location
        # This is simpler than trying to reverse the server move
        self._toast_manager.show_info("Undoing... syncing to restore message")

        async def do_undo():
            try:
                # Get the folders involved
                original_folder = self.db.get_folder(undo.original_folder_id)
                target_folder = self.db.get_folder(undo.target_folder_id)

                if not original_folder or not target_folder:
                    self._toast_manager.show_error("Could not restore: folder not found")
                    return

                account = self.db.get_account(original_folder.account_id)
                if not account:
                    self._toast_manager.show_error("Could not restore: account not found")
                    return

                # Get backend and move message back
                backend = await self.sync_engine.get_backend(account)

                # We need to find the message in the target folder by syncing first
                # Since the local message was deleted, we sync to get it back
                await self.sync_engine.sync_folder(account, target_folder)

                # Now find the message in the target folder (most recent with matching subject)
                messages = self.db.get_messages_for_folder(target_folder.id)
                restored_msg = None
                for msg in messages:
                    if msg.subject == undo.message_subject:
                        restored_msg = msg
                        break

                if restored_msg:
                    # Move it back to original folder
                    await backend.move_message(
                        restored_msg.remote_uid,
                        target_folder.remote_name,
                        original_folder.remote_name,
                    )
                    # Sync to update local state
                    await self.sync_engine.sync_folder(account, original_folder)
                    self._refresh_current_folder()
                    self._toast_manager.show_success("Message restored")
                else:
                    self._toast_manager.show_warning("Could not find message to restore")

            except Exception as e:
                self._toast_manager.show_error(f"Undo failed: {e}")

        run_async(do_undo())

    # -------------------- Window State Persistence --------------------

    def _save_window_state(self) -> None:
        """Save window geometry, splitter state, and selection."""
        settings = QSettings("PicoMail", "MainWindow")
        settings.setValue("geometry", self.saveGeometry())
        settings.setValue("windowState", self.saveState())
        settings.setValue("splitter", self.splitter.saveState())

        # Save folder selection
        if self.folder_tree.is_unified_inbox_selected():
            settings.setValue("selectedFolder", "__unified__")
        else:
            folder = self.folder_tree.get_selected_folder()
            settings.setValue("selectedFolder", folder.id if folder else "")

        # Save message selection
        message = self.message_list.get_selected_message()
        settings.setValue("selectedMessage", message.id if message else "")

    def _restore_window_state(self) -> None:
        """Restore window geometry, splitter state, and selection."""
        settings = QSettings("PicoMail", "MainWindow")

        geometry = settings.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)

        window_state = settings.value("windowState")
        if window_state:
            self.restoreState(window_state)

        splitter_state = settings.value("splitter")
        if splitter_state:
            self.splitter.restoreState(splitter_state)

        # Restore folder selection
        selected_folder_id = settings.value("selectedFolder", "")
        selected_message_id = settings.value("selectedMessage", "")

        if selected_folder_id == "__unified__":
            self.folder_tree.select_unified_inbox()
        elif selected_folder_id:
            self.folder_tree.select_folder(selected_folder_id)
        else:
            # Default to unified inbox if nothing saved
            self.folder_tree.select_unified_inbox()

        # Restore message selection after a short delay to let folder loading complete
        if selected_message_id:
            QTimer.singleShot(100, lambda: self._restore_message_selection(selected_message_id))

    def _restore_message_selection(self, message_id: str) -> None:
        """Restore the selected message by ID."""
        for i, message in enumerate(self.message_list._messages):
            if message.id == message_id:
                self.message_list.table.selectRow(i)
                return

    def closeEvent(self, event) -> None:
        """Handle window close."""
        # Save window state
        self._save_window_state()

        # Stop sync engine
        run_async(self.sync_engine.stop())

        # Close database connection
        self.db.close()
        super().closeEvent(event)
