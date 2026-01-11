"""Folder tree widget for PicoMail."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QTreeView, QVBoxLayout, QWidget

if TYPE_CHECKING:
    from picomail.core.models import Account, Folder


class FolderTree(QWidget):
    """Folder tree sidebar widget.

    Displays a hierarchical view of folders across all accounts,
    with a "Unified Inbox" at the top that aggregates all inboxes.
    """

    # Emitted when a folder is selected (None for unified inbox)
    folder_selected = Signal(object)

    # Role for storing folder data in model items
    FOLDER_ROLE = Qt.ItemDataRole.UserRole + 1
    ACCOUNT_ROLE = Qt.ItemDataRole.UserRole + 2
    IS_UNIFIED_ROLE = Qt.ItemDataRole.UserRole + 3

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self._setup_ui()
        self._setup_model()
        self._connect_signals()

    def _setup_ui(self) -> None:
        """Set up the UI layout."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.tree = QTreeView()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(16)
        self.tree.setAnimated(True)
        self.tree.setExpandsOnDoubleClick(False)
        layout.addWidget(self.tree)

    def _setup_model(self) -> None:
        """Set up the tree model."""
        self.model = QStandardItemModel()
        self.tree.setModel(self.model)

        # Reconnect selection model signals (setModel creates a new selection model)
        self.tree.selectionModel().currentChanged.connect(self._on_selection_changed)

        # Add "Unified Inbox" at the top
        self.unified_item = QStandardItem("Unified Inbox")
        self.unified_item.setData(None, self.FOLDER_ROLE)
        self.unified_item.setData(True, self.IS_UNIFIED_ROLE)
        self.unified_item.setEditable(False)
        self.model.appendRow(self.unified_item)

    def _connect_signals(self) -> None:
        """Connect widget signals."""
        # Note: currentChanged is connected in _setup_model since setModel() replaces the selection model
        self.tree.clicked.connect(self._on_item_clicked)

    def add_account(self, account: Account, folders: list[Folder]) -> None:
        """Add an account and its folders to the tree.

        Args:
            account: Account to add
            folders: List of folders for this account
        """
        # Create account item
        account_item = QStandardItem(account.name)
        account_item.setData(account, self.ACCOUNT_ROLE)
        account_item.setEditable(False)

        # Sort folders: special folders first, then alphabetically
        def folder_sort_key(f: Folder) -> tuple[int, str]:
            priority = {
                "inbox": 0,
                "drafts": 1,
                "sent": 2,
                "archive": 3,
                "spam": 4,
                "trash": 5,
            }
            return (priority.get(f.folder_type.value, 10), f.name.lower())

        folders = sorted(folders, key=folder_sort_key)

        # Add folders
        for folder in folders:
            folder_item = self._create_folder_item(folder)
            account_item.appendRow(folder_item)

        self.model.appendRow(account_item)

        # Expand account
        self.tree.expand(account_item.index())

    def _create_folder_item(self, folder: Folder) -> QStandardItem:
        """Create a tree item for a folder."""
        # Show unread count if any
        if folder.unread_count > 0:
            text = f"{folder.get_display_name()} ({folder.unread_count})"
        else:
            text = folder.get_display_name()

        item = QStandardItem(text)
        item.setData(folder, self.FOLDER_ROLE)
        item.setData(False, self.IS_UNIFIED_ROLE)
        item.setEditable(False)

        return item

    def update_folder(self, folder: Folder) -> None:
        """Update a folder's display (e.g., after unread count changes)."""
        # Find and update the folder item
        for row in range(self.model.rowCount()):
            account_item = self.model.item(row)
            if account_item.data(self.IS_UNIFIED_ROLE):
                continue

            for child_row in range(account_item.rowCount()):
                folder_item = account_item.child(child_row)
                item_folder = folder_item.data(self.FOLDER_ROLE)
                if item_folder and item_folder.id == folder.id:
                    # Update text
                    if folder.unread_count > 0:
                        text = f"{folder.get_display_name()} ({folder.unread_count})"
                    else:
                        text = folder.get_display_name()
                    folder_item.setText(text)
                    folder_item.setData(folder, self.FOLDER_ROLE)
                    return

    def select_unified_inbox(self) -> None:
        """Select the unified inbox."""
        index = self.unified_item.index()
        self.tree.setCurrentIndex(index)
        self.folder_selected.emit(None)

    def select_folder(self, folder_id: str) -> None:
        """Select a specific folder by ID."""
        for row in range(self.model.rowCount()):
            account_item = self.model.item(row)
            if account_item.data(self.IS_UNIFIED_ROLE):
                continue

            for child_row in range(account_item.rowCount()):
                folder_item = account_item.child(child_row)
                folder = folder_item.data(self.FOLDER_ROLE)
                if folder and folder.id == folder_id:
                    self.tree.setCurrentIndex(folder_item.index())
                    self.folder_selected.emit(folder)
                    return

    def _on_selection_changed(self, current, previous) -> None:
        """Handle tree selection change."""
        item = self.model.itemFromIndex(current)
        if item:
            if item.data(self.IS_UNIFIED_ROLE):
                self.folder_selected.emit(None)
            else:
                folder = item.data(self.FOLDER_ROLE)
                if folder:
                    self.folder_selected.emit(folder)

    def _on_item_clicked(self, index) -> None:
        """Handle item click."""
        item = self.model.itemFromIndex(index)
        if item:
            # Toggle expansion for account items
            account = item.data(self.ACCOUNT_ROLE)
            if account:
                if self.tree.isExpanded(index):
                    self.tree.collapse(index)
                else:
                    self.tree.expand(index)

    def get_selected_folder(self) -> Folder | None:
        """Get the currently selected folder."""
        indexes = self.tree.selectedIndexes()
        if indexes:
            item = self.model.itemFromIndex(indexes[0])
            if item and not item.data(self.IS_UNIFIED_ROLE):
                return item.data(self.FOLDER_ROLE)
        return None

    def is_unified_inbox_selected(self) -> bool:
        """Check if the Unified Inbox is selected."""
        indexes = self.tree.selectedIndexes()
        if indexes:
            item = self.model.itemFromIndex(indexes[0])
            if item and item.data(self.IS_UNIFIED_ROLE):
                return True
        return False
