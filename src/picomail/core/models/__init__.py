"""Core data models for PicoMail."""

from picomail.core.models.account import (
    Account,
    BackendType,
    GmailConfig,
    IMAPConfig,
)
from picomail.core.models.attachment import Attachment
from picomail.core.models.folder import Folder, FolderType
from picomail.core.models.message import Address, Message, MessageFlags
from picomail.core.models.thread import Thread

__all__ = [
    "Account",
    "Address",
    "Attachment",
    "BackendType",
    "Folder",
    "FolderType",
    "GmailConfig",
    "IMAPConfig",
    "Message",
    "MessageFlags",
    "Thread",
]
