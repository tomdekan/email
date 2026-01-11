"""Account setup wizard for adding email accounts."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import structlog
from PySide6.QtCore import QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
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
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from picomail.core.models import Account, BackendType, GmailConfig, IMAPConfig
from picomail.platform.keychain import CredentialManager

if TYPE_CHECKING:
    from picomail.core.storage import Database

logger = structlog.get_logger()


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
            imap_host = str(provider.get("imap_host", ""))
            imap_port = provider.get("imap_port", 993)
            smtp_host = str(provider.get("smtp_host", ""))
            smtp_port = provider.get("smtp_port", 587)
            self.imap_host_edit.setText(imap_host)
            self.imap_port_spin.setValue(imap_port if isinstance(imap_port, int) else 993)
            self.smtp_host_edit.setText(smtp_host)
            self.smtp_port_spin.setValue(smtp_port if isinstance(smtp_port, int) else 587)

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


class GmailOAuthPageWidget(QWidget):
    """Page for Gmail OAuth setup."""

    oauth_complete = Signal(str, str)  # access_token, refresh_token
    oauth_failed = Signal(str)  # error message

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._oauth_thread: threading.Thread | None = None
        self._oauth_credentials: tuple[str, str] | None = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(20)

        # Title
        title = QLabel("Gmail OAuth Setup")
        title.setStyleSheet("font-size: 18px; font-weight: bold;")
        layout.addWidget(title)

        # Instructions
        instructions = QTextEdit()
        instructions.setReadOnly(True)
        instructions.setMaximumHeight(180)
        instructions.setHtml(
            """
            <p>To connect your Gmail account, you need Google OAuth credentials:</p>
            <ol>
                <li>Go to <a href="https://console.cloud.google.com/">Google Cloud Console</a></li>
                <li>Create a new project (or select existing)</li>
                <li>Enable the <b>Gmail API</b></li>
                <li>Go to <b>Credentials</b> → <b>Create Credentials</b> → <b>OAuth client ID</b></li>
                <li>Select <b>Desktop app</b> as the application type</li>
                <li>Copy the Client ID and Client Secret below</li>
            </ol>
            <p style="color: #888;">Your credentials are stored securely in the macOS Keychain.</p>
            """
        )
        instructions.setStyleSheet("background: transparent; border: none;")
        layout.addWidget(instructions)

        # Form
        form = QFormLayout()
        form.setSpacing(12)

        self.client_id_edit = QLineEdit()
        self.client_id_edit.setPlaceholderText("xxxxxxxx.apps.googleusercontent.com")
        form.addRow("Client ID:", self.client_id_edit)

        self.client_secret_edit = QLineEdit()
        self.client_secret_edit.setPlaceholderText("Your client secret")
        self.client_secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Client Secret:", self.client_secret_edit)

        layout.addLayout(form)

        # Status
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        # Progress bar
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)  # Indeterminate
        self.progress.hide()
        layout.addWidget(self.progress)

        # Authorize button
        self.auth_button = QPushButton("Authorize with Google")
        self.auth_button.clicked.connect(self._start_oauth)
        layout.addWidget(self.auth_button)

        layout.addStretch()

    def get_client_id(self) -> str:
        return self.client_id_edit.text().strip()

    def get_client_secret(self) -> str:
        return self.client_secret_edit.text().strip()

    def get_credentials(self) -> tuple[str, str] | None:
        """Get the OAuth credentials after successful auth."""
        return self._oauth_credentials

    @Slot()
    def _start_oauth(self) -> None:
        """Start the OAuth flow."""
        client_id = self.get_client_id()
        client_secret = self.get_client_secret()

        if not client_id or not client_secret:
            self.status_label.setText("Please enter Client ID and Client Secret")
            self.status_label.setStyleSheet("color: #ff6b6b;")
            return

        self.auth_button.setEnabled(False)
        self.progress.show()
        self.status_label.setText("Opening browser for authentication...")
        self.status_label.setStyleSheet("color: #888;")

        # Run OAuth in background thread
        self._oauth_thread = threading.Thread(
            target=self._run_oauth,
            args=(client_id, client_secret),
            daemon=True,
        )
        self._oauth_thread.start()

        # Check for completion
        QTimer.singleShot(500, self._check_oauth_complete)

    def _run_oauth(self, client_id: str, client_secret: str) -> None:
        """Run OAuth flow in background thread."""
        try:
            from picomail.platform.oauth import GmailOAuth, OAuthConfig

            config = OAuthConfig(
                client_id=client_id,
                client_secret=client_secret,
            )
            oauth = GmailOAuth(config)
            credentials = oauth.authenticate()

            self._oauth_credentials = (
                credentials.access_token,
                credentials.refresh_token or "",
            )
            self._oauth_error = None

        except Exception as e:
            logger.error("OAuth failed", error=str(e))
            self._oauth_credentials = None
            self._oauth_error = str(e)

    def _check_oauth_complete(self) -> None:
        """Check if OAuth flow is complete."""
        if self._oauth_thread and self._oauth_thread.is_alive():
            # Still running, check again later
            QTimer.singleShot(500, self._check_oauth_complete)
            return

        self.progress.hide()
        self.auth_button.setEnabled(True)

        if self._oauth_credentials:
            self.status_label.setText("✓ Authorization successful!")
            self.status_label.setStyleSheet("color: #2ecc71;")
            self.oauth_complete.emit(*self._oauth_credentials)
        else:
            error = getattr(self, "_oauth_error", "Unknown error")
            self.status_label.setText(f"Authorization failed: {error}")
            self.status_label.setStyleSheet("color: #ff6b6b;")
            self.oauth_failed.emit(error)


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
        self._oauth_tokens: tuple[str, str] | None = None

    def set_account_info(
        self,
        account: Account,
        password: str | None = None,
        oauth_tokens: tuple[str, str] | None = None,
    ) -> None:
        """Set account info for connection test."""
        self._account = account
        self._password = password
        self._oauth_tokens = oauth_tokens

        # For Gmail with OAuth already done, show success immediately
        if account.backend_type == BackendType.GMAIL and oauth_tokens:
            self.status_label.setText("✓ Gmail connected successfully!")
            self.status_label.setStyleSheet("color: #2ecc71;")
            self.test_button.setText("Verify Connection")

    @Slot()
    def _on_test_clicked(self) -> None:
        """Start connection test."""
        if not self._account:
            return

        self.test_button.setEnabled(False)
        self.progress.show()
        self.status_label.setText("Connecting...")
        self.status_label.setStyleSheet("")

        # Run test in background
        from picomail.utils.async_helper import run_async
        run_async(self._test_connection())

    async def _test_connection(self) -> None:
        """Test the connection asynchronously."""
        if not self._account:
            self.status_label.setText("No account configured")
            self.status_label.setStyleSheet("color: #ff6b6b;")
            return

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

                self.status_label.setText(f"✓ Success! Found {len(folders)} folders.")
                self.status_label.setStyleSheet("color: #2ecc71;")
                self.connection_tested.emit(True, "Connection successful")

            elif self._account.backend_type == BackendType.GMAIL:
                # Test Gmail connection
                if not self._oauth_tokens:
                    self.status_label.setText("No OAuth tokens available")
                    self.status_label.setStyleSheet("color: #ff6b6b;")
                    self.connection_tested.emit(False, "No OAuth tokens")
                    return

                # Verify access token works by fetching user profile
                from picomail.platform.oauth import get_user_email

                try:
                    email = get_user_email(self._oauth_tokens[0])
                    self.status_label.setText(f"✓ Connected as {email}")
                    self.status_label.setStyleSheet("color: #2ecc71;")
                    self.connection_tested.emit(True, f"Connected as {email}")
                except Exception as e:
                    self.status_label.setText(f"Gmail verification failed: {e}")
                    self.status_label.setStyleSheet("color: #ff6b6b;")
                    self.connection_tested.emit(False, str(e))

        except Exception as e:
            self.status_label.setText(f"Connection failed: {e}")
            self.status_label.setStyleSheet("color: #ff6b6b;")
            self.connection_tested.emit(False, str(e))

        finally:
            self.progress.hide()
            self.test_button.setEnabled(True)


class AccountWizard(QDialog):
    """Wizard dialog for adding a new email account."""

    account_created = Signal(object)  # Account

    # Page indices
    PAGE_TYPE = 0
    PAGE_EMAIL = 1
    PAGE_IMAP = 2
    PAGE_PASSWORD = 3
    PAGE_GMAIL_OAUTH = 4
    PAGE_TEST = 5

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._account: Account | None = None
        self._oauth_tokens: tuple[str, str] | None = None

        self.setWindowTitle("Add Account")
        self.setMinimumSize(550, 480)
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

        # Page 3: Password (for IMAP)
        self.password_page = PasswordPageWidget()
        self.pages.addWidget(self.password_page)

        # Page 4: Gmail OAuth
        self.gmail_oauth_page = GmailOAuthPageWidget()
        self.gmail_oauth_page.oauth_complete.connect(self._on_oauth_complete)
        self.gmail_oauth_page.oauth_failed.connect(self._on_oauth_failed)
        self.pages.addWidget(self.gmail_oauth_page)

        # Page 5: Test connection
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

        if current == self.PAGE_TEST:
            # Go back depends on account type
            if self.type_page.get_selected_type() == BackendType.GMAIL:
                self.pages.setCurrentIndex(self.PAGE_GMAIL_OAUTH)
            else:
                self.pages.setCurrentIndex(self.PAGE_PASSWORD)
        elif current == self.PAGE_GMAIL_OAUTH:
            self.pages.setCurrentIndex(self.PAGE_EMAIL)
        elif current > 0:
            self.pages.setCurrentIndex(current - 1)

        self._update_buttons()

    def _go_next(self) -> None:
        """Go to next page."""
        current = self.pages.currentIndex()

        # Validate current page
        if current == self.PAGE_TYPE:
            # Account type - just proceed
            pass

        elif current == self.PAGE_EMAIL:
            # Email page - validate
            email = self.email_page.get_email()
            if not email:
                self._show_inline_error(self.email_page, "Please enter an email address.")
                return
            if "@" not in email:
                self._show_inline_error(self.email_page, "Please enter a valid email address.")
                return

            # Route based on account type
            if self.type_page.get_selected_type() == BackendType.GMAIL:
                self.pages.setCurrentIndex(self.PAGE_GMAIL_OAUTH)
                self._update_buttons()
                return
            else:
                # Auto-fill IMAP settings
                self.imap_page.set_from_email(email)

        elif current == self.PAGE_IMAP:
            # IMAP config - validate
            config = self.imap_page.get_config()
            if not config.host:
                self._show_inline_error(self.imap_page, "Please enter an IMAP server.")
                return

        elif current == self.PAGE_PASSWORD:
            # Password - prepare for test
            if not self.password_page.get_password():
                self._show_inline_error(self.password_page, "Please enter your password.")
                return
            self._prepare_account()
            if self._account:  # Type guard
                self.test_page.set_account_info(
                    self._account,
                    password=self.password_page.get_password(),
                )

        elif current == self.PAGE_GMAIL_OAUTH:
            # Gmail OAuth - check if we have tokens
            if not self._oauth_tokens:
                self._show_inline_error(
                    self.gmail_oauth_page,
                    "Please complete authorization first.",
                )
                return
            self._prepare_account()
            if self._account:  # Type guard
                self.test_page.set_account_info(
                    self._account,
                    oauth_tokens=self._oauth_tokens,
                )

        elif current == self.PAGE_TEST:
            # Test complete - finish
            self._finish()
            return

        self.pages.setCurrentIndex(current + 1)
        self._update_buttons()

    def _show_inline_error(self, page: QWidget, message: str) -> None:
        """Show inline error on a page (non-blocking)."""
        # For now, use status bar style messaging
        # TODO: Add inline error labels to pages
        QMessageBox.warning(self, "Validation Error", message)

    def _update_buttons(self) -> None:
        """Update navigation button states."""
        current = self.pages.currentIndex()
        self.back_button.setEnabled(current > 0)

        if current == self.PAGE_TEST:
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
            gmail_config = GmailConfig(
                client_id=self.gmail_oauth_page.get_client_id(),
                client_secret=self.gmail_oauth_page.get_client_secret(),
            )

        self._account = Account(
            name=self.email_page.get_name() or self.email_page.get_email(),
            email=self.email_page.get_email(),
            backend_type=backend_type,
            imap_config=imap_config,
            gmail_config=gmail_config,
        )

    @Slot(str, str)
    def _on_oauth_complete(self, access_token: str, refresh_token: str) -> None:
        """Handle successful OAuth."""
        self._oauth_tokens = (access_token, refresh_token)
        self.next_button.setEnabled(True)
        logger.info("Gmail OAuth completed")

    @Slot(str)
    def _on_oauth_failed(self, error: str) -> None:
        """Handle OAuth failure."""
        self._oauth_tokens = None
        logger.error("Gmail OAuth failed", error=error)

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

        # Save credentials to keychain
        creds = CredentialManager(self._account.id)

        if self._account.backend_type == BackendType.IMAP:
            password = self.password_page.get_password()
            if password:
                creds.save_imap_password(password)
        elif self._account.backend_type == BackendType.GMAIL and self._oauth_tokens:
            creds.save_oauth(self._oauth_tokens[0], self._oauth_tokens[1])

        # Emit signal
        self.account_created.emit(self._account)
        logger.info("Account created", email=self._account.email, type=self._account.backend_type)

        self.accept()

    def get_account(self) -> Account | None:
        """Get the created account."""
        return self._account
