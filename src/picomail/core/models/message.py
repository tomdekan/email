"""Message model for email messages."""

from __future__ import annotations

from datetime import datetime
from enum import Flag, auto
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


class MessageFlags(Flag):
    """Email message flags."""

    NONE = 0
    READ = auto()
    FLAGGED = auto()
    ANSWERED = auto()
    DRAFT = auto()
    DELETED = auto()


class Address(BaseModel):
    """Email address with optional display name."""

    email: str
    name: str | None = None

    def __str__(self) -> str:
        if self.name:
            return f"{self.name} <{self.email}>"
        return self.email

    @classmethod
    def parse(cls, address_str: str) -> Address:
        """Parse an address string like 'Name <email>' or 'email'."""
        import re

        # Match "Name <email>" format
        match = re.match(r'^"?([^"<]*)"?\s*<([^>]+)>$', address_str.strip())
        if match:
            name = match.group(1).strip() or None
            email = match.group(2).strip()
            return cls(email=email, name=name)

        # Plain email
        return cls(email=address_str.strip())

    @classmethod
    def parse_list(cls, addresses_str: str) -> list[Address]:
        """Parse a comma-separated list of addresses."""
        if not addresses_str:
            return []
        # Simple split by comma (doesn't handle commas in quoted names)
        parts = addresses_str.split(",")
        return [cls.parse(p) for p in parts if p.strip()]


class Message(BaseModel):
    """Email message.

    Represents a single email message with its headers, content, and metadata.
    The message body is stored in Maildir; this model holds metadata and
    provides access to the content.
    """

    id: str = Field(default_factory=lambda: str(uuid4()))
    account_id: str
    folder_id: str

    # Remote identifiers
    remote_uid: str | None = None  # IMAP UID or Gmail message ID
    message_id: str | None = None  # RFC 2822 Message-ID header

    # Threading
    in_reply_to: str | None = None
    references: list[str] = Field(default_factory=list)
    thread_id: str | None = None

    # Headers
    subject: str = ""
    from_address: Address | None = None
    to_addresses: list[Address] = Field(default_factory=list)
    cc_addresses: list[Address] = Field(default_factory=list)
    bcc_addresses: list[Address] = Field(default_factory=list)
    reply_to: Address | None = None

    # Dates
    date_sent: datetime | None = None
    date_received: datetime | None = None

    # Content (loaded on demand from Maildir)
    body_text: str | None = None
    body_html: str | None = None
    snippet: str | None = None  # Preview text

    # Flags
    is_read: bool = False
    is_flagged: bool = False
    is_answered: bool = False
    is_draft: bool = False

    # Storage
    maildir_path: str | None = None  # Relative path within Maildir
    size_bytes: int = 0
    has_attachments: bool = False

    # Snooze
    snoozed_until: datetime | None = None

    # Timestamps
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)

    @property
    def flags(self) -> MessageFlags:
        """Get message flags as a Flag enum."""
        f = MessageFlags.NONE
        if self.is_read:
            f |= MessageFlags.READ
        if self.is_flagged:
            f |= MessageFlags.FLAGGED
        if self.is_answered:
            f |= MessageFlags.ANSWERED
        if self.is_draft:
            f |= MessageFlags.DRAFT
        return f

    @flags.setter
    def flags(self, value: MessageFlags) -> None:
        """Set message flags from a Flag enum."""
        self.is_read = MessageFlags.READ in value
        self.is_flagged = MessageFlags.FLAGGED in value
        self.is_answered = MessageFlags.ANSWERED in value
        self.is_draft = MessageFlags.DRAFT in value

    def get_display_from(self) -> str:
        """Get a display-friendly from string."""
        if self.from_address:
            return self.from_address.name or self.from_address.email
        return "(unknown)"

    def get_display_date(self) -> str:
        """Get a display-friendly date string."""
        date = self.date_received or self.date_sent
        if not date:
            return ""

        now = datetime.now()
        if date.date() == now.date():
            return date.strftime("%H:%M")
        elif date.year == now.year:
            return date.strftime("%b %d")
        else:
            return date.strftime("%Y-%m-%d")

    def to_db_dict(self) -> dict[str, Any]:
        """Convert to dictionary for database storage."""
        return {
            "id": self.id,
            "account_id": self.account_id,
            "folder_id": self.folder_id,
            "remote_uid": self.remote_uid,
            "message_id": self.message_id,
            "in_reply_to": self.in_reply_to,
            "references_header": ",".join(self.references) if self.references else None,
            "thread_id": self.thread_id,
            "subject": self.subject,
            "from_address": self.from_address.email if self.from_address else None,
            "from_name": self.from_address.name if self.from_address else None,
            "to_addresses": ",".join(str(a) for a in self.to_addresses),
            "cc_addresses": ",".join(str(a) for a in self.cc_addresses),
            "date_sent": self.date_sent.isoformat() if self.date_sent else None,
            "date_received": self.date_received.isoformat() if self.date_received else None,
            "snippet": self.snippet,
            "is_read": self.is_read,
            "is_flagged": self.is_flagged,
            "is_answered": self.is_answered,
            "is_draft": self.is_draft,
            "maildir_path": self.maildir_path,
            "size_bytes": self.size_bytes,
            "has_attachments": self.has_attachments,
            "snoozed_until": self.snoozed_until.isoformat() if self.snoozed_until else None,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    @classmethod
    def from_db_row(cls, row: dict[str, Any]) -> Message:
        """Create a Message from a database row."""
        from_address = None
        if row.get("from_address"):
            from_address = Address(
                email=row["from_address"], name=row.get("from_name")
            )

        references = []
        if row.get("references_header"):
            references = row["references_header"].split(",")

        return cls(
            id=row["id"],
            account_id=row["account_id"],
            folder_id=row["folder_id"],
            remote_uid=row.get("remote_uid"),
            message_id=row.get("message_id"),
            in_reply_to=row.get("in_reply_to"),
            references=references,
            thread_id=row.get("thread_id"),
            subject=row.get("subject", ""),
            from_address=from_address,
            to_addresses=Address.parse_list(row.get("to_addresses", "")),
            cc_addresses=Address.parse_list(row.get("cc_addresses", "")),
            date_sent=(
                datetime.fromisoformat(row["date_sent"]) if row.get("date_sent") else None
            ),
            date_received=(
                datetime.fromisoformat(row["date_received"])
                if row.get("date_received")
                else None
            ),
            snippet=row.get("snippet"),
            is_read=bool(row.get("is_read", False)),
            is_flagged=bool(row.get("is_flagged", False)),
            is_answered=bool(row.get("is_answered", False)),
            is_draft=bool(row.get("is_draft", False)),
            maildir_path=row.get("maildir_path"),
            size_bytes=row.get("size_bytes", 0),
            has_attachments=bool(row.get("has_attachments", False)),
            snoozed_until=(
                datetime.fromisoformat(row["snoozed_until"])
                if row.get("snoozed_until")
                else None
            ),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )
