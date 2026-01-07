"""Attachment model for email attachments."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


# MIME types that can be previewed inline
PREVIEWABLE_IMAGE_TYPES = frozenset({
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
    "image/svg+xml",
})

PREVIEWABLE_TEXT_TYPES = frozenset({
    "text/plain",
    "text/html",
    "text/markdown",
    "text/csv",
})

PREVIEWABLE_DOCUMENT_TYPES = frozenset({
    "application/pdf",
})


class Attachment(BaseModel):
    """Email attachment.

    Represents an attachment in an email message. The actual content
    is stored either inline in the Maildir message file or extracted
    to a cache directory for preview.
    """

    id: str = Field(default_factory=lambda: str(uuid4()))
    message_id: str

    # Metadata
    filename: str | None = None
    content_type: str = "application/octet-stream"
    size_bytes: int = 0

    # Inline attachments (images embedded in HTML)
    content_id: str | None = None  # For cid: references
    is_inline: bool = False

    # Storage
    storage_path: str | None = None  # Path to extracted file (for preview)

    # Timestamps
    created_at: datetime = Field(default_factory=datetime.now)

    @property
    def extension(self) -> str:
        """Get the file extension."""
        if self.filename:
            parts = self.filename.rsplit(".", 1)
            if len(parts) > 1:
                return parts[1].lower()
        return ""

    @property
    def display_name(self) -> str:
        """Get a display-friendly filename."""
        if self.filename:
            return self.filename
        # Generate name from content type
        ext = self.content_type.split("/")[-1]
        return f"attachment.{ext}"

    @property
    def display_size(self) -> str:
        """Get a human-readable size string."""
        if self.size_bytes < 1024:
            return f"{self.size_bytes} B"
        elif self.size_bytes < 1024 * 1024:
            return f"{self.size_bytes / 1024:.1f} KB"
        elif self.size_bytes < 1024 * 1024 * 1024:
            return f"{self.size_bytes / (1024 * 1024):.1f} MB"
        else:
            return f"{self.size_bytes / (1024 * 1024 * 1024):.1f} GB"

    @property
    def is_image(self) -> bool:
        """Check if this is an image attachment."""
        return self.content_type.startswith("image/")

    @property
    def is_previewable(self) -> bool:
        """Check if this attachment can be previewed inline."""
        return (
            self.content_type in PREVIEWABLE_IMAGE_TYPES
            or self.content_type in PREVIEWABLE_TEXT_TYPES
            or self.content_type in PREVIEWABLE_DOCUMENT_TYPES
        )

    def get_icon_name(self) -> str:
        """Get an icon name for this attachment type."""
        if self.is_image:
            return "image"
        elif self.content_type.startswith("video/"):
            return "video"
        elif self.content_type.startswith("audio/"):
            return "music"
        elif self.content_type == "application/pdf":
            return "file-text"
        elif self.content_type in (
            "application/zip",
            "application/x-zip-compressed",
            "application/x-tar",
            "application/gzip",
        ):
            return "archive"
        elif self.content_type.startswith("text/"):
            return "file-text"
        else:
            return "file"

    def to_db_dict(self) -> dict[str, Any]:
        """Convert to dictionary for database storage."""
        return {
            "id": self.id,
            "message_id": self.message_id,
            "filename": self.filename,
            "content_type": self.content_type,
            "size_bytes": self.size_bytes,
            "content_id": self.content_id,
            "is_inline": self.is_inline,
            "storage_path": self.storage_path,
            "created_at": self.created_at.isoformat(),
        }

    @classmethod
    def from_db_row(cls, row: dict[str, Any]) -> Attachment:
        """Create an Attachment from a database row."""
        return cls(
            id=row["id"],
            message_id=row["message_id"],
            filename=row.get("filename"),
            content_type=row.get("content_type", "application/octet-stream"),
            size_bytes=row.get("size_bytes", 0),
            content_id=row.get("content_id"),
            is_inline=bool(row.get("is_inline", False)),
            storage_path=row.get("storage_path"),
            created_at=datetime.fromisoformat(row["created_at"]),
        )
