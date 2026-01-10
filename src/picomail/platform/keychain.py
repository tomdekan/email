"""macOS Keychain integration for secure credential storage."""

from __future__ import annotations

import keyring
import structlog

logger = structlog.get_logger()

# Service name prefix for all PicoMail credentials
SERVICE_PREFIX = "PicoMail"


def _get_service_name(account_id: str, credential_type: str) -> str:
    """Build the keychain service name.

    Args:
        account_id: Account UUID
        credential_type: Type of credential (e.g., 'imap', 'smtp', 'oauth')

    Returns:
        Service name for keychain
    """
    return f"{SERVICE_PREFIX}.{credential_type}.{account_id}"


def save_password(account_id: str, credential_type: str, password: str) -> bool:
    """Save a password to the keychain.

    Args:
        account_id: Account UUID
        credential_type: Type of credential ('imap', 'smtp', 'oauth')
        password: Password or token to store

    Returns:
        True if successful
    """
    try:
        service = _get_service_name(account_id, credential_type)
        keyring.set_password(service, account_id, password)
        logger.debug("Saved credential to keychain", account_id=account_id, type=credential_type)
        return True
    except Exception as e:
        logger.error("Failed to save credential", account_id=account_id, error=str(e))
        return False


def get_password(account_id: str, credential_type: str) -> str | None:
    """Retrieve a password from the keychain.

    Args:
        account_id: Account UUID
        credential_type: Type of credential ('imap', 'smtp', 'oauth')

    Returns:
        Password or token, or None if not found
    """
    try:
        service = _get_service_name(account_id, credential_type)
        password = keyring.get_password(service, account_id)
        if password:
            logger.debug("Retrieved credential from keychain", account_id=account_id, type=credential_type)
        return password
    except Exception as e:
        logger.error("Failed to retrieve credential", account_id=account_id, error=str(e))
        return None


def delete_password(account_id: str, credential_type: str) -> bool:
    """Delete a password from the keychain.

    Args:
        account_id: Account UUID
        credential_type: Type of credential

    Returns:
        True if successful
    """
    try:
        service = _get_service_name(account_id, credential_type)
        keyring.delete_password(service, account_id)
        logger.debug("Deleted credential from keychain", account_id=account_id, type=credential_type)
        return True
    except keyring.errors.PasswordDeleteError:
        # Password didn't exist
        return True
    except Exception as e:
        logger.error("Failed to delete credential", account_id=account_id, error=str(e))
        return False


def delete_all_credentials(account_id: str) -> bool:
    """Delete all credentials for an account.

    Args:
        account_id: Account UUID

    Returns:
        True if all deletions successful
    """
    credential_types = ["imap", "smtp", "oauth", "oauth_refresh"]
    success = True
    for cred_type in credential_types:
        if not delete_password(account_id, cred_type):
            success = False
    return success


def save_oauth_tokens(
    account_id: str,
    access_token: str,
    refresh_token: str | None = None,
) -> bool:
    """Save OAuth2 tokens to the keychain.

    Args:
        account_id: Account UUID
        access_token: OAuth2 access token
        refresh_token: OAuth2 refresh token (optional)

    Returns:
        True if successful
    """
    success = save_password(account_id, "oauth", access_token)
    if refresh_token:
        success = success and save_password(account_id, "oauth_refresh", refresh_token)
    return success


def get_oauth_tokens(account_id: str) -> tuple[str | None, str | None]:
    """Retrieve OAuth2 tokens from the keychain.

    Args:
        account_id: Account UUID

    Returns:
        Tuple of (access_token, refresh_token)
    """
    access_token = get_password(account_id, "oauth")
    refresh_token = get_password(account_id, "oauth_refresh")
    return access_token, refresh_token


class CredentialManager:
    """High-level credential manager for accounts.

    Provides a convenient interface for managing all credentials
    associated with an email account.
    """

    def __init__(self, account_id: str) -> None:
        """Initialize credential manager for an account.

        Args:
            account_id: Account UUID
        """
        self.account_id = account_id

    def save_imap_password(self, password: str) -> bool:
        """Save IMAP password."""
        return save_password(self.account_id, "imap", password)

    def get_imap_password(self) -> str | None:
        """Get IMAP password."""
        return get_password(self.account_id, "imap")

    def save_smtp_password(self, password: str) -> bool:
        """Save SMTP password (if different from IMAP)."""
        return save_password(self.account_id, "smtp", password)

    def get_smtp_password(self) -> str | None:
        """Get SMTP password (falls back to IMAP if not set)."""
        password = get_password(self.account_id, "smtp")
        if not password:
            password = get_password(self.account_id, "imap")
        return password

    def save_oauth(self, access_token: str, refresh_token: str | None = None) -> bool:
        """Save OAuth2 tokens."""
        return save_oauth_tokens(self.account_id, access_token, refresh_token)

    def get_oauth(self) -> tuple[str | None, str | None]:
        """Get OAuth2 tokens."""
        return get_oauth_tokens(self.account_id)

    def delete_all(self) -> bool:
        """Delete all credentials for this account."""
        return delete_all_credentials(self.account_id)


# -------------------- LanguageTool Credentials --------------------

LANGUAGETOOL_SERVICE = f"{SERVICE_PREFIX}.languagetool"


def save_languagetool_credentials(email: str, api_key: str) -> bool:
    """Save LanguageTool API credentials to the keychain.

    Args:
        email: LanguageTool account email
        api_key: LanguageTool API key

    Returns:
        True if successful
    """
    try:
        keyring.set_password(LANGUAGETOOL_SERVICE, "email", email)
        keyring.set_password(LANGUAGETOOL_SERVICE, "api_key", api_key)
        logger.debug("Saved LanguageTool credentials to keychain")
        return True
    except Exception as e:
        logger.error("Failed to save LanguageTool credentials", error=str(e))
        return False


def get_languagetool_credentials() -> tuple[str | None, str | None]:
    """Retrieve LanguageTool API credentials from the keychain.

    Returns:
        Tuple of (email, api_key), or (None, None) if not found
    """
    try:
        email = keyring.get_password(LANGUAGETOOL_SERVICE, "email")
        api_key = keyring.get_password(LANGUAGETOOL_SERVICE, "api_key")
        if email and api_key:
            logger.debug("Retrieved LanguageTool credentials from keychain")
        return email, api_key
    except Exception as e:
        logger.error("Failed to retrieve LanguageTool credentials", error=str(e))
        return None, None


def delete_languagetool_credentials() -> bool:
    """Delete LanguageTool API credentials from the keychain.

    Returns:
        True if successful
    """
    try:
        try:
            keyring.delete_password(LANGUAGETOOL_SERVICE, "email")
        except keyring.errors.PasswordDeleteError:
            pass
        try:
            keyring.delete_password(LANGUAGETOOL_SERVICE, "api_key")
        except keyring.errors.PasswordDeleteError:
            pass
        logger.debug("Deleted LanguageTool credentials from keychain")
        return True
    except Exception as e:
        logger.error("Failed to delete LanguageTool credentials", error=str(e))
        return False
