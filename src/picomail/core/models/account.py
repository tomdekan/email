"""Account model for email account configuration."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


class BackendType(str, Enum):
    """Email backend types."""

    IMAP = "imap"
    GMAIL = "gmail"


class IMAPConfig(BaseModel):
    """IMAP-specific configuration."""

    host: str
    port: int = 993
    use_ssl: bool = True
    username: str
    # Password stored in keychain, referenced by account_id

    # SMTP settings for sending
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_use_tls: bool = True


class GmailConfig(BaseModel):
    """Gmail API-specific configuration."""

    # OAuth tokens stored in keychain, referenced by account_id
    # Client ID and secret for OAuth flow
    client_id: str | None = None
    client_secret: str | None = None
    # Scopes requested
    scopes: list[str] = Field(
        default_factory=lambda: [
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/gmail.send",
            "https://www.googleapis.com/auth/gmail.modify",
        ]
    )


class Account(BaseModel):
    """Email account configuration.

    Represents a configured email account with its connection settings
    and sync state.
    """

    id: str = Field(default_factory=lambda: str(uuid4()))
    name: str  # Display name
    email: str  # Primary email address
    backend_type: BackendType

    # Backend-specific configuration
    imap_config: IMAPConfig | None = None
    gmail_config: GmailConfig | None = None

    # Account state
    is_enabled: bool = True
    last_sync: datetime | None = None
    sync_error: str | None = None

    # Timestamps
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)

    def get_config(self) -> IMAPConfig | GmailConfig:
        """Get the appropriate backend configuration."""
        if self.backend_type == BackendType.IMAP:
            if self.imap_config is None:
                raise ValueError("IMAP account missing IMAP configuration")
            return self.imap_config
        elif self.backend_type == BackendType.GMAIL:
            if self.gmail_config is None:
                raise ValueError("Gmail account missing Gmail configuration")
            return self.gmail_config
        else:
            raise ValueError(f"Unknown backend type: {self.backend_type}")

    def to_db_dict(self) -> dict[str, Any]:
        """Convert to dictionary for database storage."""
        config = self.imap_config or self.gmail_config
        return {
            "id": self.id,
            "name": self.name,
            "email": self.email,
            "backend_type": self.backend_type.value,
            "config_json": config.model_dump_json() if config else "{}",
            "is_enabled": self.is_enabled,
            "last_sync": self.last_sync.isoformat() if self.last_sync else None,
            "sync_error": self.sync_error,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    @classmethod
    def from_db_row(cls, row: dict[str, Any]) -> Account:
        """Create an Account from a database row."""
        backend_type = BackendType(row["backend_type"])

        imap_config = None
        gmail_config = None

        if row.get("config_json"):
            import json

            config_data = json.loads(row["config_json"])
            if backend_type == BackendType.IMAP:
                imap_config = IMAPConfig(**config_data)
            elif backend_type == BackendType.GMAIL:
                gmail_config = GmailConfig(**config_data)

        return cls(
            id=row["id"],
            name=row["name"],
            email=row["email"],
            backend_type=backend_type,
            imap_config=imap_config,
            gmail_config=gmail_config,
            is_enabled=bool(row.get("is_enabled", True)),
            last_sync=datetime.fromisoformat(row["last_sync"]) if row.get("last_sync") else None,
            sync_error=row.get("sync_error"),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )
