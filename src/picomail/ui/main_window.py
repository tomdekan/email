"""Main application window for PicoMail."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer, Qt, Signal, Slot
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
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

from picomail.app import APP_NAME, APP_VERSION, get_data_dir, get_mail_dir
from picomail.core.storage import Database, MaildirStorage
from picomail.core.sync import SyncEngine, SyncProgress, SyncStatus
from picomail.ui.widgets.folder_tree import FolderTree
from picomail.ui.widgets.message_list import MessageList
from picomail.ui.widgets.message_view import MessageView
from picomail.utils.async_helper import run_async

if TYPE_CHECKING:
    from picomail.core.models import Account, Folder, Message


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

        # Initialize storage
        self._init_storage()

        # Set up window
        self.setWindowTitle(f"{APP_NAME} {APP_VERSION}")
        self.setMinimumSize(1000, 600)
        self.resize(1400, 800)

        # Create UI components
        self._create_actions()
        self._create_toolbar()
        self._create_central_widget()
        self._create_status_bar()

        # Connect signals
        self._connect_signals()

        # Load initial data
        self._load_data()

        # Set up vim-style keybindings
        self._setup_keybindings()

        # Pending send state
        self._pending_send: dict | None = None
        self._send_timer: QTimer | None = None
        self._send_countdown = 0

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

    def _load_data(self) -> None:
        """Load initial data from database."""
        # Load accounts
        accounts = self.db.get_all_accounts()

        if not accounts:
            # No accounts - show welcome message
            self.sync_label.setText("No accounts configured. Click 'Add Account' to get started.")
            return

        # Build folder tree
        for account in accounts:
            folders = self.db.get_folders_for_account(account.id)
            self.folder_tree.add_account(account, folders)

        # Update unread count
        self._update_unread_count()

        # Select inbox by default
        self.folder_tree.select_unified_inbox()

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
        if folder is None:
            # Unified inbox selected
            messages = self.db.get_unified_messages("inbox")
        else:
            messages = self.db.get_messages_for_folder(folder.id)

        self.message_list.set_messages(messages)
        self.folder_selected.emit(folder)

    @Slot(object)
    def _on_message_selected(self, message: Message | None) -> None:
        """Handle message selection."""
        if message:
            # Load full message content from Maildir
            if message.maildir_path:
                parsed = self.maildir.parse_message(message.maildir_path)
                if parsed:
                    message.body_text = self.maildir.extract_body_text(parsed)
                    message.body_html = self.maildir.extract_body_html(parsed)

            # Mark as read if not already
            if not message.is_read:
                message.is_read = True
                self.db.update_message_flags(message.id, is_read=True)
                if message.maildir_path:
                    self.maildir.update_flags(message.maildir_path, is_read=True)
                self._update_unread_count()

        self.message_view.set_message(message)
        self.message_selected.emit(message)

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
        """Reply to selected message."""
        message = self.message_list.get_selected_message()
        if message:
            self._open_compose_reply(message, "reply")

    @Slot()
    def _on_reply_all(self) -> None:
        """Reply all to selected message."""
        message = self.message_list.get_selected_message()
        if message:
            self._open_compose_reply(message, "reply_all")

    @Slot()
    def _on_forward(self) -> None:
        """Forward selected message."""
        message = self.message_list.get_selected_message()
        if message:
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
        """Archive selected message."""
        message = self.message_list.get_selected_message()
        if message:
            # TODO: Move message to archive
            self.sync_label.setText("Archive not yet implemented")

    @Slot()
    def _on_delete(self) -> None:
        """Delete selected message."""
        message = self.message_list.get_selected_message()
        if message:
            # TODO: Move message to trash
            self.sync_label.setText("Delete not yet implemented")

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

    def _on_sync_status_change(self, account_id: str, status: SyncStatus) -> None:
        """Handle sync status change."""
        if status == SyncStatus.IDLE:
            self.sync_label.setText("Ready")
            self._reload_folder_tree()
            self._update_unread_count()
        elif status == SyncStatus.SYNCING:
            self.sync_label.setText("Syncing...")
        elif status == SyncStatus.ERROR:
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
            self.message_list.set_messages(messages)

        self._update_unread_count()

        # TODO: Show native notification

    def _reload_folder_tree(self) -> None:
        """Reload the folder tree from database."""
        # Clear and rebuild
        self.folder_tree.model.clear()
        self.folder_tree._setup_model()

        accounts = self.db.get_all_accounts()
        for account in accounts:
            folders = self.db.get_folders_for_account(account.id)
            self.folder_tree.add_account(account, folders)

        # Re-select inbox to show messages
        self.folder_tree.select_unified_inbox()

    def closeEvent(self, event) -> None:
        """Handle window close."""
        # Stop sync engine
        run_async(self.sync_engine.stop())

        # Close database connection
        self.db.close()
        super().closeEvent(event)
