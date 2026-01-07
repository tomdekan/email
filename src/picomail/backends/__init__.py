"""Email backend implementations."""

from picomail.backends.base import (
    AbstractBackend,
    AuthenticationError,
    ConnectionError,
    FolderInfo,
    FolderNotFoundError,
    MessageEnvelope,
    MessageNotFoundError,
    SendError,
    SyncEvent,
    SyncEventType,
)
from picomail.backends.imap_backend import IMAPBackend

__all__ = [
    "AbstractBackend",
    "AuthenticationError",
    "ConnectionError",
    "FolderInfo",
    "FolderNotFoundError",
    "IMAPBackend",
    "MessageEnvelope",
    "MessageNotFoundError",
    "SendError",
    "SyncEvent",
    "SyncEventType",
]
