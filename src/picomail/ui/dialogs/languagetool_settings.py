"""LanguageTool settings dialog."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from picomail.platform.keychain import (
    get_languagetool_credentials,
    save_languagetool_credentials,
    delete_languagetool_credentials,
)


class LanguageToolSettingsDialog(QDialog):
    """Dialog for configuring LanguageTool API credentials."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("LanguageTool Settings")
        self.setMinimumWidth(400)

        self._setup_ui()
        self._load_credentials()

    def _setup_ui(self) -> None:
        """Set up the dialog UI."""
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Header
        header = QLabel(
            "Configure your LanguageTool API credentials for spell and grammar checking.\n"
            "Get your API key from: languagetool.org/premium"
        )
        header.setWordWrap(True)
        header.setStyleSheet("color: #666;")
        layout.addWidget(header)

        # Form
        form = QFormLayout()
        form.setSpacing(8)

        self.email_edit = QLineEdit()
        self.email_edit.setPlaceholderText("your@email.com")
        form.addRow("Email:", self.email_edit)

        self.api_key_edit = QLineEdit()
        self.api_key_edit.setPlaceholderText("Your API key")
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("API Key:", self.api_key_edit)

        # Show/hide API key button
        self.show_key_button = QPushButton("Show")
        self.show_key_button.setCheckable(True)
        self.show_key_button.setMaximumWidth(60)
        self.show_key_button.toggled.connect(self._toggle_api_key_visibility)
        form.addRow("", self.show_key_button)

        layout.addLayout(form)

        # Status label
        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: #888;")
        layout.addWidget(self.status_label)

        # Test button
        test_layout = QVBoxLayout()
        self.test_button = QPushButton("Test Connection")
        self.test_button.clicked.connect(self._test_connection)
        test_layout.addWidget(self.test_button)
        layout.addLayout(test_layout)

        # Clear credentials button
        self.clear_button = QPushButton("Clear Credentials")
        self.clear_button.setStyleSheet("color: #ff6b6b;")
        self.clear_button.clicked.connect(self._clear_credentials)
        layout.addWidget(self.clear_button)

        layout.addStretch()

        # Dialog buttons
        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self._save)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

    def _load_credentials(self) -> None:
        """Load existing credentials from keychain."""
        email, api_key = get_languagetool_credentials()
        if email:
            self.email_edit.setText(email)
        if api_key:
            self.api_key_edit.setText(api_key)
            self.status_label.setText("Credentials configured")

    def _toggle_api_key_visibility(self, checked: bool) -> None:
        """Toggle API key visibility."""
        if checked:
            self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Normal)
            self.show_key_button.setText("Hide")
        else:
            self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
            self.show_key_button.setText("Show")

    def _test_connection(self) -> None:
        """Test the LanguageTool API connection."""
        from picomail.utils.async_helper import run_async

        email = self.email_edit.text().strip()
        api_key = self.api_key_edit.text().strip()

        if not email or not api_key:
            self.status_label.setText("Please enter email and API key")
            self.status_label.setStyleSheet("color: #ff6b6b;")
            return

        self.status_label.setText("Testing connection...")
        self.status_label.setStyleSheet("color: #888;")
        self.test_button.setEnabled(False)

        async def do_test():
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
                        timeout=aiohttp.ClientTimeout(total=10)
                    ) as resp:
                        if resp.status == 200:
                            result = await resp.json()
                            matches = len(result.get("matches", []))
                            self.status_label.setText(
                                f"Connection successful! Found {matches} issue(s) in test."
                            )
                            self.status_label.setStyleSheet("color: #2ecc71;")
                        elif resp.status == 401:
                            self.status_label.setText("Authentication failed - check credentials")
                            self.status_label.setStyleSheet("color: #ff6b6b;")
                        elif resp.status == 403:
                            self.status_label.setText("Access denied - may need premium subscription")
                            self.status_label.setStyleSheet("color: #ff6b6b;")
                        else:
                            self.status_label.setText(f"API error: {resp.status}")
                            self.status_label.setStyleSheet("color: #ff6b6b;")

            except aiohttp.ClientConnectorError:
                self.status_label.setText("Could not connect to LanguageTool API")
                self.status_label.setStyleSheet("color: #ff6b6b;")
            except Exception as e:
                self.status_label.setText(f"Error: {str(e)}")
                self.status_label.setStyleSheet("color: #ff6b6b;")
            finally:
                self.test_button.setEnabled(True)

        run_async(do_test())

    def _clear_credentials(self) -> None:
        """Clear stored credentials."""
        result = QMessageBox.question(
            self,
            "Clear Credentials",
            "Are you sure you want to remove your LanguageTool credentials?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if result == QMessageBox.StandardButton.Yes:
            delete_languagetool_credentials()
            self.email_edit.clear()
            self.api_key_edit.clear()
            self.status_label.setText("Credentials cleared")
            self.status_label.setStyleSheet("color: #888;")

    def _save(self) -> None:
        """Save credentials and close dialog."""
        email = self.email_edit.text().strip()
        api_key = self.api_key_edit.text().strip()

        if email and api_key:
            if save_languagetool_credentials(email, api_key):
                self.accept()
            else:
                QMessageBox.warning(
                    self,
                    "Error",
                    "Failed to save credentials to keychain."
                )
        elif not email and not api_key:
            # Allow saving empty to clear credentials
            delete_languagetool_credentials()
            self.accept()
        else:
            QMessageBox.warning(
                self,
                "Incomplete",
                "Please enter both email and API key, or clear both fields."
            )
