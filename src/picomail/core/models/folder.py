"""Folder model for email folders/labels."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


class FolderType(str, Enum):
    """Standard folder types."""

    INBOX = "inbox"
    SENT = "sent"
    DRAFTS = "drafts"
    TRASH = "trash"
    SPAM = "spam"
    ARCHIVE = "archive"
    STARRED = "starred"
    ALL = "all"  # Gmail's All Mail
    CUSTOM = "custom"


# Mapping of common IMAP folder names to types
IMAP_FOLDER_TYPE_MAP: dict[str, FolderType] = {
    "inbox": FolderType.INBOX,
    "sent": FolderType.SENT,
    "sent mail": FolderType.SENT,
    "sent items": FolderType.SENT,
    "drafts": FolderType.DRAFTS,
    "draft": FolderType.DRAFTS,
    "trash": FolderType.TRASH,
    "deleted": FolderType.TRASH,
    "deleted items": FolderType.TRASH,
    "bin": FolderType.TRASH,
    "spam": FolderType.SPAM,
    "junk": FolderType.SPAM,
    "junk mail": FolderType.SPAM,
    "archive": FolderType.ARCHIVE,
    "archives": FolderType.ARCHIVE,
    "starred": FolderType.STARRED,
    "flagged": FolderType.STARRED,
    "all mail": FolderType.ALL,
    "[gmail]/all mail": FolderType.ALL,
    "[gmail]/sent mail": FolderType.SENT,
    "[gmail]/drafts": FolderType.DRAFTS,
    "[gmail]/trash": FolderType.TRASH,
    "[gmail]/spam": FolderType.SPAM,
    "[gmail]/starred": FolderType.STARRED,
}


class Folder(BaseModel):
    """Email folder or label.

    Represents a mail folder (IMAP) or label (Gmail). Folders can be
    hierarchical with parent-child relationships.
    """

    id: str = Field(default_factory=lambda: str(uuid4()))
    account_id: str
    name: str  # Display name
    remote_name: str  # IMAP folder name or Gmail label ID
    folder_type: FolderType = FolderType.CUSTOM

    # Hierarchy
    parent_id: str | None = None
    delimiter: str = "/"  # IMAP hierarchy delimiter

    # Counts
    unread_count: int = 0
    total_count: int = 0

    # Sync state
    uidvalidity: int | None = None
    uidnext: int | None = None
    highestmodseq: int | None = None

    # Settings
    is_subscribed: bool = True
    is_selectable: bool = True  # Can contain messages

    # Timestamps
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)

    @classmethod
    def detect_type(cls, name: str) -> FolderType:
        """Detect folder type from name."""
        name_lower = name.lower()
        return IMAP_FOLDER_TYPE_MAP.get(name_lower, FolderType.CUSTOM)

    def get_display_name(self) -> str:
        """Get a display-friendly folder name."""
        # Remove Gmail prefix
        if self.name.lower().startswith("[gmail]/"):
            return self.name[8:]
        return self.name

    def get_icon_name(self) -> str:
        """Get the icon name for this folder type."""
        icon_map = {
            FolderType.INBOX: "inbox",
            FolderType.SENT: "send",
            FolderType.DRAFTS: "edit",
            FolderType.TRASH: "trash",
            FolderType.SPAM: "alert-circle",
            FolderType.ARCHIVE: "archive",
            FolderType.STARRED: "star",
            FolderType.ALL: "mail",
            FolderType.CUSTOM: "folder",
        }
        return icon_map.get(self.folder_type, "folder")

    @property
    def is_special(self) -> bool:
        """Check if this is a special system folder."""
        return self.folder_type != FolderType.CUSTOM

    def to_db_dict(self) -> dict[str, Any]:
        """Convert to dictionary for database storage."""
        return {
            "id": self.id,
            "account_id": self.account_id,
            "name": self.name,
            "remote_name": self.remote_name,
            "folder_type": self.folder_type.value,
            "parent_id": self.parent_id,
            "delimiter": self.delimiter,
            "unread_count": self.unread_count,
            "total_count": self.total_count,
            "uidvalidity": self.uidvalidity,
            "uidnext": self.uidnext,
            "highestmodseq": self.highestmodseq,
            "is_subscribed": self.is_subscribed,
            "is_selectable": self.is_selectable,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    @classmethod
    def from_db_row(cls, row: dict[str, Any]) -> Folder:
        """Create a Folder from a database row."""
        return cls(
            id=row["id"],
            account_id=row["account_id"],
            name=row["name"],
            remote_name=row["remote_name"],
            folder_type=FolderType(row.get("folder_type", "custom")),
            parent_id=row.get("parent_id"),
            delimiter=row.get("delimiter", "/"),
            unread_count=row.get("unread_count", 0),
            total_count=row.get("total_count", 0),
            uidvalidity=row.get("uidvalidity"),
            uidnext=row.get("uidnext"),
            highestmodseq=row.get("highestmodseq"),
            is_subscribed=bool(row.get("is_subscribed", True)),
            is_selectable=bool(row.get("is_selectable", True)),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )
