"""Thread model for conversation threading."""

from __future__ import annotations

import re
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from picomail.core.models.message import Address, Message


class Thread(BaseModel):
    """Email conversation thread.

    Groups related messages into a conversation based on Message-ID,
    In-Reply-To, and References headers using the JWZ threading algorithm.
    """

    id: str = Field(default_factory=lambda: str(uuid4()))
    account_id: str

    # Thread metadata
    subject_normalized: str = ""  # Subject with Re:/Fwd: stripped
    message_count: int = 0
    unread_count: int = 0

    # Latest message info for list display
    latest_date: datetime | None = None
    latest_snippet: str | None = None

    # Participants (all senders in thread)
    participants_json: str = "[]"  # JSON array of addresses

    # First message info
    started_by: str | None = None  # Email of thread starter
    started_at: datetime | None = None

    # Timestamps
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)

    # Non-persisted: messages loaded on demand
    messages: list[Message] = Field(default_factory=list, exclude=True)

    @staticmethod
    def normalize_subject(subject: str) -> str:
        """Normalize a subject for threading comparison.

        Strips Re:, Fwd:, Fw:, and similar prefixes, and normalizes whitespace.
        """
        if not subject:
            return ""

        # Pattern to match common reply/forward prefixes
        # Handles: Re:, RE:, Fwd:, FWD:, Fw:, and variations with []
        pattern = r"^(\s*(re|fwd?|aw|sv|vs|antw?|r)\s*(\[\d+\])?\s*:\s*)+"
        normalized = re.sub(pattern, "", subject, flags=re.IGNORECASE)

        # Normalize whitespace
        normalized = " ".join(normalized.split())

        return normalized.strip()

    @property
    def participants(self) -> list[dict[str, str | None]]:
        """Get participants as a list of address dicts."""
        import json

        try:
            return json.loads(self.participants_json)
        except (json.JSONDecodeError, TypeError):
            return []

    @participants.setter
    def participants(self, addresses: list[Address]) -> None:
        """Set participants from a list of Address objects."""
        import json

        self.participants_json = json.dumps(
            [{"email": a.email, "name": a.name} for a in addresses]
        )

    def get_participant_names(self, max_count: int = 3) -> str:
        """Get a comma-separated string of participant names for display."""
        parts = self.participants[:max_count]
        names = [p.get("name") or p.get("email", "").split("@")[0] for p in parts]

        if len(self.participants) > max_count:
            remaining = len(self.participants) - max_count
            return f"{', '.join(names)} +{remaining}"

        return ", ".join(names)

    def get_display_date(self) -> str:
        """Get a display-friendly date string for the latest message."""
        if not self.latest_date:
            return ""

        now = datetime.now()
        if self.latest_date.date() == now.date():
            return self.latest_date.strftime("%H:%M")
        elif self.latest_date.year == now.year:
            return self.latest_date.strftime("%b %d")
        else:
            return self.latest_date.strftime("%Y-%m-%d")

    @property
    def has_unread(self) -> bool:
        """Check if thread has unread messages."""
        return self.unread_count > 0

    def to_db_dict(self) -> dict[str, Any]:
        """Convert to dictionary for database storage."""
        return {
            "id": self.id,
            "account_id": self.account_id,
            "subject_normalized": self.subject_normalized,
            "message_count": self.message_count,
            "unread_count": self.unread_count,
            "latest_date": self.latest_date.isoformat() if self.latest_date else None,
            "latest_snippet": self.latest_snippet,
            "participants_json": self.participants_json,
            "started_by": self.started_by,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    @classmethod
    def from_db_row(cls, row: dict[str, Any]) -> Thread:
        """Create a Thread from a database row."""
        return cls(
            id=row["id"],
            account_id=row["account_id"],
            subject_normalized=row.get("subject_normalized", ""),
            message_count=row.get("message_count", 0),
            unread_count=row.get("unread_count", 0),
            latest_date=(
                datetime.fromisoformat(row["latest_date"])
                if row.get("latest_date")
                else None
            ),
            latest_snippet=row.get("latest_snippet"),
            participants_json=row.get("participants_json", "[]"),
            started_by=row.get("started_by"),
            started_at=(
                datetime.fromisoformat(row["started_at"])
                if row.get("started_at")
                else None
            ),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @classmethod
    def from_message(cls, message: Message) -> Thread:
        """Create a new thread from an initial message."""
        thread = cls(
            account_id=message.account_id,
            subject_normalized=cls.normalize_subject(message.subject),
            message_count=1,
            unread_count=0 if message.is_read else 1,
            latest_date=message.date_received or message.date_sent,
            latest_snippet=message.snippet,
            started_by=message.from_address.email if message.from_address else None,
            started_at=message.date_sent,
        )

        if message.from_address:
            thread.participants = [message.from_address]

        return thread
