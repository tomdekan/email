"""Settings dialog with tabbed interface."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from picomail.app import get_data_dir
from picomail.platform.keychain import (
    delete_languagetool_credentials,
    get_languagetool_credentials,
    save_languagetool_credentials,
)

if TYPE_CHECKING:
    from picomail.core.models import Account
    from picomail.core.storage import Database


class SettingsDialog(QDialog):
    """Settings dialog with tabbed navigation."""

    settings_changed = Signal()

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Settings")
        self.setMinimumSize(550, 450)

        self._setup_ui()
        self._load_settings()

    def _setup_ui(self) -> None:
        """Set up the dialog UI with tabs."""
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Tab widget
        self.tabs = QTabWidget()
        self.tabs.addTab(self._create_general_tab(), "General")
        self.tabs.addTab(self._create_writing_tab(), "Writing")
        self.tabs.addTab(self._create_accounts_tab(), "Accounts")
        self.tabs.addTab(self._create_advanced_tab(), "Advanced")
        layout.addWidget(self.tabs)

        # Dialog buttons
        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self._save_and_close)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

    # -------------------- General Tab --------------------

    def _create_general_tab(self) -> QWidget:
        """Create General settings tab."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setSpacing(16)

        # Send settings
        send_group = QGroupBox("Sending")
        send_layout = QFormLayout(send_group)
        send_layout.setSpacing(8)

        send_delay_layout = QHBoxLayout()
        self.send_delay_spin = QSpinBox()
        self.send_delay_spin.setRange(5, 120)
        self.send_delay_spin.setSuffix(" seconds")
        self.send_delay_spin.setToolTip("Time to undo a sent message before it's actually sent")
        send_delay_layout.addWidget(self.send_delay_spin)
        send_delay_layout.addStretch()
        send_layout.addRow("Undo send delay:", send_delay_layout)

        layout.addWidget(send_group)

        # Startup settings
        startup_group = QGroupBox("Startup")
        startup_layout = QVBoxLayout(startup_group)

        self.start_unified_checkbox = QCheckBox("Start in Unified Inbox")
        self.start_unified_checkbox.setToolTip(
            "When checked, always start in Unified Inbox. "
            "Otherwise, restore last selected folder."
        )
        startup_layout.addWidget(self.start_unified_checkbox)

        layout.addWidget(startup_group)

        layout.addStretch()
        return tab

    # -------------------- Writing Tab --------------------

    def _create_writing_tab(self) -> QWidget:
        """Create Writing settings tab (LanguageTool)."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setSpacing(16)

        # LanguageTool settings
        lt_group = QGroupBox("LanguageTool")
        lt_layout = QVBoxLayout(lt_group)
        lt_layout.setSpacing(12)

        # Header
        header = QLabel(
            "Configure LanguageTool API for spell and grammar checking.\n"
            "Get your API key from: languagetool.org/premium"
        )
        header.setWordWrap(True)
        header.setStyleSheet("color: #666;")
        lt_layout.addWidget(header)

        # Form
        form = QFormLayout()
        form.setSpacing(8)

        self.lt_email_edit = QLineEdit()
        self.lt_email_edit.setPlaceholderText("your@email.com")
        form.addRow("Email:", self.lt_email_edit)

        self.lt_api_key_edit = QLineEdit()
        self.lt_api_key_edit.setPlaceholderText("Your API key")
        self.lt_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("API Key:", self.lt_api_key_edit)

        # Show/hide API key button
        self.lt_show_key_button = QPushButton("Show")
        self.lt_show_key_button.setCheckable(True)
        self.lt_show_key_button.setMaximumWidth(60)
        self.lt_show_key_button.toggled.connect(self._toggle_api_key_visibility)
        form.addRow("", self.lt_show_key_button)

        lt_layout.addLayout(form)

        # Status and buttons
        self.lt_status_label = QLabel("")
        self.lt_status_label.setStyleSheet("color: #888;")
        lt_layout.addWidget(self.lt_status_label)

        button_row = QHBoxLayout()
        self.lt_test_button = QPushButton("Test Connection")
        self.lt_test_button.clicked.connect(self._test_languagetool)
        button_row.addWidget(self.lt_test_button)

        self.lt_clear_button = QPushButton("Clear Credentials")
        self.lt_clear_button.setStyleSheet("color: #ff6b6b;")
        self.lt_clear_button.clicked.connect(self._clear_languagetool)
        button_row.addWidget(self.lt_clear_button)

        button_row.addStretch()
        lt_layout.addLayout(button_row)

        layout.addWidget(lt_group)
        layout.addStretch()
        return tab

    def _toggle_api_key_visibility(self, checked: bool) -> None:
        """Toggle API key visibility."""
        if checked:
            self.lt_api_key_edit.setEchoMode(QLineEdit.EchoMode.Normal)
            self.lt_show_key_button.setText("Hide")
        else:
            self.lt_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
            self.lt_show_key_button.setText("Show")

    def _test_languagetool(self) -> None:
        """Test the LanguageTool API connection."""
        from picomail.utils.async_helper import run_async

        email = self.lt_email_edit.text().strip()
        api_key = self.lt_api_key_edit.text().strip()

        if not email or not api_key:
            self.lt_status_label.setText("Please enter email and API key")
            self.lt_status_label.setStyleSheet("color: #ff6b6b;")
            return

        self.lt_status_label.setText("Testing connection...")
        self.lt_status_label.setStyleSheet("color: #888;")
        self.lt_test_button.setEnabled(False)

        async def do_test() -> None:
            import aiohttp

            try:
                async with aiohttp.ClientSession() as session:
                    data = {
                        "text": "This is a tset.",
                        "language": "en-US",
                        "username": email,
                        "apiKey": api_key,
                    }

                    async with session.post(
                        "https://api.languagetoolplus.com/v2/check",
                        data=data,
                        timeout=aiohttp.ClientTimeout(total=10),
                    ) as resp:
                        if resp.status == 200:
                            result = await resp.json()
                            matches = len(result.get("matches", []))
                            self.lt_status_label.setText(
                                f"Success! Found {matches} issue(s) in test."
                            )
                            self.lt_status_label.setStyleSheet("color: #2ecc71;")
                        elif resp.status == 401:
                            self.lt_status_label.setText("Authentication failed")
                            self.lt_status_label.setStyleSheet("color: #ff6b6b;")
                        elif resp.status == 403:
                            self.lt_status_label.setText("Access denied - check subscription")
                            self.lt_status_label.setStyleSheet("color: #ff6b6b;")
                        else:
                            self.lt_status_label.setText(f"API error: {resp.status}")
                            self.lt_status_label.setStyleSheet("color: #ff6b6b;")

            except Exception as e:
                self.lt_status_label.setText(f"Error: {e}")
                self.lt_status_label.setStyleSheet("color: #ff6b6b;")
            finally:
                self.lt_test_button.setEnabled(True)

        run_async(do_test())

    def _clear_languagetool(self) -> None:
        """Clear LanguageTool credentials."""
        result = QMessageBox.question(
            self,
            "Clear Credentials",
            "Remove your LanguageTool credentials?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if result == QMessageBox.StandardButton.Yes:
            delete_languagetool_credentials()
            self.lt_email_edit.clear()
            self.lt_api_key_edit.clear()
            self.lt_status_label.setText("Credentials cleared")
            self.lt_status_label.setStyleSheet("color: #888;")

    # -------------------- Accounts Tab --------------------

    def _create_accounts_tab(self) -> QWidget:
        """Create Accounts settings tab."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setSpacing(12)

        # Account list
        self.account_list = QListWidget()
        self.account_list.setMinimumHeight(150)
        self.account_list.currentRowChanged.connect(self._on_account_selected)
        layout.addWidget(self.account_list)

        # Account actions
        button_row = QHBoxLayout()

        self.remove_account_button = QPushButton("Remove Account")
        self.remove_account_button.setStyleSheet("color: #ff6b6b;")
        self.remove_account_button.setEnabled(False)
        self.remove_account_button.clicked.connect(self._remove_account)
        button_row.addWidget(self.remove_account_button)

        button_row.addStretch()
        layout.addLayout(button_row)

        # Info label
        info = QLabel("To add a new account, use the 'Add Account' button in the main toolbar.")
        info.setStyleSheet("color: #888; font-size: 12px;")
        info.setWordWrap(True)
        layout.addWidget(info)

        layout.addStretch()

        # Load accounts
        self._refresh_account_list()

        return tab

    def _refresh_account_list(self) -> None:
        """Refresh the account list."""
        self.account_list.clear()
        accounts = self.db.get_all_accounts()
        for account in accounts:
            item = QListWidgetItem(f"{account.name} <{account.email}>")
            item.setData(Qt.ItemDataRole.UserRole, account)
            self.account_list.addItem(item)

    def _on_account_selected(self, row: int) -> None:
        """Handle account selection."""
        self.remove_account_button.setEnabled(row >= 0)

    def _remove_account(self) -> None:
        """Remove the selected account."""
        item = self.account_list.currentItem()
        if not item:
            return

        account: Account = item.data(Qt.ItemDataRole.UserRole)

        result = QMessageBox.warning(
            self,
            "Remove Account",
            f"Remove '{account.name}' ({account.email})?\n\n"
            "This will delete all local messages and folders for this account. "
            "Messages on the server will not be affected.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )

        if result == QMessageBox.StandardButton.Yes:
            # Delete from database
            self.db.delete_account(account.id)

            # Delete credentials from keychain
            from picomail.platform.keychain import CredentialManager

            creds = CredentialManager(account.id)
            creds.delete_all()

            self._refresh_account_list()
            self.settings_changed.emit()

    # -------------------- Advanced Tab --------------------

    def _create_advanced_tab(self) -> QWidget:
        """Create Advanced settings tab."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setSpacing(16)

        # Debug tools
        debug_group = QGroupBox("Debug Tools")
        debug_layout = QVBoxLayout(debug_group)
        debug_layout.setSpacing(8)

        open_db_button = QPushButton("Open Database in TablePlus")
        open_db_button.clicked.connect(self._open_database)
        debug_layout.addWidget(open_db_button)

        reveal_data_button = QPushButton("Reveal Data Folder in Finder")
        reveal_data_button.clicked.connect(self._reveal_data_folder)
        debug_layout.addWidget(reveal_data_button)

        layout.addWidget(debug_group)

        # Data info
        info_group = QGroupBox("Data Location")
        info_layout = QVBoxLayout(info_group)

        data_dir = get_data_dir()
        data_label = QLabel(str(data_dir))
        data_label.setStyleSheet("color: #888; font-family: monospace; font-size: 11px;")
        data_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info_layout.addWidget(data_label)

        layout.addWidget(info_group)

        layout.addStretch()
        return tab

    def _open_database(self) -> None:
        """Open the database in TablePlus."""
        db_path = get_data_dir() / "index.db"
        subprocess.run(["open", "-a", "TablePlus", str(db_path)], check=False)

    def _reveal_data_folder(self) -> None:
        """Reveal the data folder in Finder."""
        data_dir = get_data_dir()
        subprocess.run(["open", "-R", str(data_dir / "index.db")], check=False)

    # -------------------- Load/Save --------------------

    def _load_settings(self) -> None:
        """Load settings from QSettings and keychain."""
        settings = QSettings("PicoMail", "Settings")

        # General
        send_delay: Any = settings.value("send_delay", 30)
        self.send_delay_spin.setValue(int(send_delay) if send_delay is not None else 30)

        start_unified: Any = settings.value("start_unified_inbox", True)
        self.start_unified_checkbox.setChecked(
            start_unified in (True, "true", "True", 1) if start_unified is not None else True
        )

        # LanguageTool
        email, api_key = get_languagetool_credentials()
        if email:
            self.lt_email_edit.setText(email)
        if api_key:
            self.lt_api_key_edit.setText(api_key)
            self.lt_status_label.setText("Credentials configured")

    def _save_and_close(self) -> None:
        """Save settings and close dialog."""
        settings = QSettings("PicoMail", "Settings")

        # General
        settings.setValue("send_delay", self.send_delay_spin.value())
        settings.setValue("start_unified_inbox", self.start_unified_checkbox.isChecked())

        # LanguageTool
        email = self.lt_email_edit.text().strip()
        api_key = self.lt_api_key_edit.text().strip()

        if email and api_key:
            if not save_languagetool_credentials(email, api_key):
                QMessageBox.warning(self, "Error", "Failed to save LanguageTool credentials.")
                return
        elif not email and not api_key:
            # Allow clearing
            delete_languagetool_credentials()
        elif email or api_key:
            QMessageBox.warning(
                self, "Incomplete", "Enter both email and API key, or clear both."
            )
            return

        self.settings_changed.emit()
        self.accept()


def get_send_delay() -> int:
    """Get the configured send delay in seconds."""
    settings = QSettings("PicoMail", "Settings")
    value: Any = settings.value("send_delay", 30)
    return int(value) if value is not None else 30


def get_start_unified_inbox() -> bool:
    """Get whether to start in unified inbox."""
    settings = QSettings("PicoMail", "Settings")
    value: Any = settings.value("start_unified_inbox", True)
    return value in (True, "true", "True", 1) if value is not None else True
