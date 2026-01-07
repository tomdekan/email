"""Account setup wizard for adding email accounts."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal, Slot

from picomail.utils.async_helper import run_async
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
    QWizard,
    QWizardPage,
)

from picomail.core.models import Account, BackendType, GmailConfig, IMAPConfig
from picomail.platform.keychain import CredentialManager

if TYPE_CHECKING:
    from picomail.core.storage import Database


# Common IMAP server configurations
KNOWN_PROVIDERS = {
    "gmail.com": {
        "name": "Gmail",
        "imap_host": "imap.gmail.com",
        "imap_port": 993,
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 587,
        "use_oauth": True,
    },
    "outlook.com": {
        "name": "Outlook.com",
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "smtp_host": "smtp.office365.com",
        "smtp_port": 587,
        "use_oauth": False,
    },
    "hotmail.com": {
        "name": "Outlook.com",
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "smtp_host": "smtp.office365.com",
        "smtp_port": 587,
        "use_oauth": False,
    },
    "icloud.com": {
        "name": "iCloud",
        "imap_host": "imap.mail.me.com",
        "imap_port": 993,
        "smtp_host": "smtp.mail.me.com",
        "smtp_port": 587,
        "use_oauth": False,
    },
    "yahoo.com": {
        "name": "Yahoo Mail",
        "imap_host": "imap.mail.yahoo.com",
        "imap_port": 993,
        "smtp_host": "smtp.mail.yahoo.com",
        "smtp_port": 587,
        "use_oauth": False,
    },
    "fastmail.com": {
        "name": "Fastmail",
        "imap_host": "imap.fastmail.com",
        "imap_port": 993,
        "smtp_host": "smtp.fastmail.com",
        "smtp_port": 587,
        "use_oauth": False,
    },
}


class AccountTypePageWidget(QWidget):
    """Page for selecting account type."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(20)

        # Title
        title = QLabel("Add Email Account")
        title.setStyleSheet("font-size: 18px; font-weight: bold;")
        layout.addWidget(title)

        # Description
        desc = QLabel("Select your email provider or choose manual setup:")
        layout.addWidget(desc)

        # Provider selection
        self.provider_group = QButtonGroup(self)

        # Gmail option
        self.gmail_radio = QRadioButton("Gmail (recommended for Gmail accounts)")
        self.gmail_radio.setChecked(True)
        self.provider_group.addButton(self.gmail_radio, 0)
        layout.addWidget(self.gmail_radio)

        # IMAP option
        self.imap_radio = QRadioButton("IMAP (works with most email providers)")
        self.provider_group.addButton(self.imap_radio, 1)
        layout.addWidget(self.imap_radio)

        layout.addStretch()

    def get_selected_type(self) -> BackendType:
        """Get the selected backend type."""
        if self.gmail_radio.isChecked():
            return BackendType.GMAIL
        return BackendType.IMAP


class EmailPageWidget(QWidget):
    """Page for entering email address."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(20)

        # Title
        title = QLabel("Enter Your Email Address")
        title.setStyleSheet("font-size: 18px; font-weight: bold;")
        layout.addWidget(title)

        # Form
        form = QFormLayout()
        form.setSpacing(12)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Your Name")
        form.addRow("Display Name:", self.name_edit)

        self.email_edit = QLineEdit()
        self.email_edit.setPlaceholderText("you@example.com")
        form.addRow("Email Address:", self.email_edit)

        layout.addLayout(form)
        layout.addStretch()

    def get_name(self) -> str:
        return self.name_edit.text().strip()

    def get_email(self) -> str:
        return self.email_edit.text().strip()


class IMAPConfigPageWidget(QWidget):
    """Page for IMAP server configuration."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(20)

        # Title
        title = QLabel("IMAP Server Settings")
        title.setStyleSheet("font-size: 18px; font-weight: bold;")
        layout.addWidget(title)

        # Form
        form = QFormLayout()
        form.setSpacing(12)

        # IMAP settings
        self.imap_host_edit = QLineEdit()
        self.imap_host_edit.setPlaceholderText("imap.example.com")
        form.addRow("IMAP Server:", self.imap_host_edit)

        self.imap_port_spin = QSpinBox()
        self.imap_port_spin.setRange(1, 65535)
        self.imap_port_spin.setValue(993)
        form.addRow("IMAP Port:", self.imap_port_spin)

        self.imap_ssl_check = QCheckBox("Use SSL/TLS")
        self.imap_ssl_check.setChecked(True)
        form.addRow("", self.imap_ssl_check)

        # SMTP settings
        form.addRow(QLabel(""))  # Spacer
        smtp_label = QLabel("SMTP Settings (for sending)")
        smtp_label.setStyleSheet("font-weight: bold;")
        form.addRow(smtp_label)

        self.smtp_host_edit = QLineEdit()
        self.smtp_host_edit.setPlaceholderText("smtp.example.com")
        form.addRow("SMTP Server:", self.smtp_host_edit)

        self.smtp_port_spin = QSpinBox()
        self.smtp_port_spin.setRange(1, 65535)
        self.smtp_port_spin.setValue(587)
        form.addRow("SMTP Port:", self.smtp_port_spin)

        self.smtp_tls_check = QCheckBox("Use STARTTLS")
        self.smtp_tls_check.setChecked(True)
        form.addRow("", self.smtp_tls_check)

        # Username
        form.addRow(QLabel(""))  # Spacer
        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("Usually your email address")
        form.addRow("Username:", self.username_edit)

        layout.addLayout(form)
        layout.addStretch()

    def set_from_email(self, email: str) -> None:
        """Auto-fill settings based on email domain."""
        self.username_edit.setText(email)

        # Check for known providers
        domain = email.split("@")[-1].lower() if "@" in email else ""
        if domain in KNOWN_PROVIDERS:
            provider = KNOWN_PROVIDERS[domain]
            self.imap_host_edit.setText(provider["imap_host"])
            self.imap_port_spin.setValue(provider["imap_port"])
            self.smtp_host_edit.setText(provider["smtp_host"])
            self.smtp_port_spin.setValue(provider["smtp_port"])

    def get_config(self) -> IMAPConfig:
        return IMAPConfig(
            host=self.imap_host_edit.text().strip(),
            port=self.imap_port_spin.value(),
            use_ssl=self.imap_ssl_check.isChecked(),
            username=self.username_edit.text().strip(),
            smtp_host=self.smtp_host_edit.text().strip(),
            smtp_port=self.smtp_port_spin.value(),
            smtp_use_tls=self.smtp_tls_check.isChecked(),
        )


class PasswordPageWidget(QWidget):
    """Page for entering password."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(20)

        # Title
        title = QLabel("Enter Your Password")
        title.setStyleSheet("font-size: 18px; font-weight: bold;")
        layout.addWidget(title)

        # Description
        desc = QLabel(
            "Enter your email password. If you have 2-factor authentication enabled,\n"
            "you may need to create an app-specific password."
        )
        desc.setWordWrap(True)
        layout.addWidget(desc)

        # Form
        form = QFormLayout()
        form.setSpacing(12)

        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("Your password")
        form.addRow("Password:", self.password_edit)

        layout.addLayout(form)
        layout.addStretch()

    def get_password(self) -> str:
        return self.password_edit.text()


class TestConnectionPageWidget(QWidget):
    """Page for testing the connection."""

    connection_tested = Signal(bool, str)  # success, message

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(20)

        # Title
        title = QLabel("Testing Connection")
        title.setStyleSheet("font-size: 18px; font-weight: bold;")
        layout.addWidget(title)

        # Status
        self.status_label = QLabel("Click 'Test Connection' to verify your settings.")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        # Progress bar
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)  # Indeterminate
        self.progress.hide()
        layout.addWidget(self.progress)

        # Test button
        self.test_button = QPushButton("Test Connection")
        self.test_button.clicked.connect(self._on_test_clicked)
        layout.addWidget(self.test_button)

        layout.addStretch()

        # Store account info for testing
        self._account: Account | None = None
        self._password: str | None = None

    def set_account_info(self, account: Account, password: str) -> None:
        """Set account info for connection test."""
        self._account = account
        self._password = password

    @Slot()
    def _on_test_clicked(self) -> None:
        """Start connection test."""
        if not self._account:
            return

        self.test_button.setEnabled(False)
        self.progress.show()
        self.status_label.setText("Connecting...")

        # Run test in background
        run_async(self._test_connection())

    async def _test_connection(self) -> None:
        """Test the connection asynchronously."""
        try:
            if self._account.backend_type == BackendType.IMAP:
                from picomail.backends.imap_backend import IMAPBackend
                backend = IMAPBackend(self._account)

                self.status_label.setText("Connecting to server...")
                await backend.connect()

                self.status_label.setText("Authenticating...")
                await backend.authenticate(password=self._password)

                self.status_label.setText("Checking folders...")
                folders = await backend.list_folders()

                await backend.disconnect()

                self.status_label.setText(
                    f"Success! Found {len(folders)} folders."
                )
                self.connection_tested.emit(True, "Connection successful")

            else:
                # Gmail - would use OAuth
                self.status_label.setText("Gmail OAuth not yet implemented")
                self.connection_tested.emit(False, "Gmail OAuth not yet implemented")

        except Exception as e:
            self.status_label.setText(f"Connection failed: {e}")
            self.connection_tested.emit(False, str(e))

        finally:
            self.progress.hide()
            self.test_button.setEnabled(True)


class AccountWizard(QDialog):
    """Wizard dialog for adding a new email account."""

    account_created = Signal(object)  # Account

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._account: Account | None = None

        self.setWindowTitle("Add Account")
        self.setMinimumSize(500, 400)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        # Stacked widget for pages
        self.pages = QStackedWidget()

        # Page 0: Account type
        self.type_page = AccountTypePageWidget()
        self.pages.addWidget(self.type_page)

        # Page 1: Email address
        self.email_page = EmailPageWidget()
        self.pages.addWidget(self.email_page)

        # Page 2: IMAP config (for IMAP type)
        self.imap_page = IMAPConfigPageWidget()
        self.pages.addWidget(self.imap_page)

        # Page 3: Password
        self.password_page = PasswordPageWidget()
        self.pages.addWidget(self.password_page)

        # Page 4: Test connection
        self.test_page = TestConnectionPageWidget()
        self.test_page.connection_tested.connect(self._on_connection_tested)
        self.pages.addWidget(self.test_page)

        layout.addWidget(self.pages)

        # Navigation buttons
        nav_layout = QHBoxLayout()
        nav_layout.addStretch()

        self.back_button = QPushButton("Back")
        self.back_button.clicked.connect(self._go_back)
        self.back_button.setEnabled(False)
        nav_layout.addWidget(self.back_button)

        self.next_button = QPushButton("Next")
        self.next_button.clicked.connect(self._go_next)
        nav_layout.addWidget(self.next_button)

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        nav_layout.addWidget(self.cancel_button)

        layout.addLayout(nav_layout)

    def _go_back(self) -> None:
        """Go to previous page."""
        current = self.pages.currentIndex()
        if current > 0:
            self.pages.setCurrentIndex(current - 1)
            self._update_buttons()

    def _go_next(self) -> None:
        """Go to next page."""
        current = self.pages.currentIndex()

        # Validate current page
        if current == 0:
            # Account type - just proceed
            pass
        elif current == 1:
            # Email page - validate
            if not self.email_page.get_email():
                QMessageBox.warning(self, "Error", "Please enter an email address.")
                return
            # Auto-fill IMAP settings
            self.imap_page.set_from_email(self.email_page.get_email())
        elif current == 2:
            # IMAP config - validate
            config = self.imap_page.get_config()
            if not config.host:
                QMessageBox.warning(self, "Error", "Please enter an IMAP server.")
                return
        elif current == 3:
            # Password - prepare for test
            self._prepare_account()
            self.test_page.set_account_info(self._account, self.password_page.get_password())
        elif current == 4:
            # Test complete - finish
            self._finish()
            return

        # Skip IMAP config page for Gmail
        if current == 1 and self.type_page.get_selected_type() == BackendType.GMAIL:
            # Skip to test page (Gmail uses OAuth)
            self.pages.setCurrentIndex(4)
        else:
            self.pages.setCurrentIndex(current + 1)

        self._update_buttons()

    def _update_buttons(self) -> None:
        """Update navigation button states."""
        current = self.pages.currentIndex()
        self.back_button.setEnabled(current > 0)

        if current == 4:
            self.next_button.setText("Finish")
        else:
            self.next_button.setText("Next")

    def _prepare_account(self) -> None:
        """Create account object from wizard data."""
        backend_type = self.type_page.get_selected_type()

        if backend_type == BackendType.IMAP:
            imap_config = self.imap_page.get_config()
            gmail_config = None
        else:
            imap_config = None
            gmail_config = GmailConfig()

        self._account = Account(
            name=self.email_page.get_name() or self.email_page.get_email(),
            email=self.email_page.get_email(),
            backend_type=backend_type,
            imap_config=imap_config,
            gmail_config=gmail_config,
        )

    @Slot(bool, str)
    def _on_connection_tested(self, success: bool, message: str) -> None:
        """Handle connection test result."""
        self.next_button.setEnabled(success)

    def _finish(self) -> None:
        """Complete the wizard and save the account."""
        if not self._account:
            return

        # Save account to database
        self.db.save_account(self._account)

        # Save password to keychain
        password = self.password_page.get_password()
        if password:
            creds = CredentialManager(self._account.id)
            creds.save_imap_password(password)

        # Emit signal
        self.account_created.emit(self._account)

        self.accept()

    def get_account(self) -> Account | None:
        """Get the created account."""
        return self._account
