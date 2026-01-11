"""Abstract backend interface for email providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto
from typing import TYPE_CHECKING, AsyncIterator

if TYPE_CHECKING:
    from picomail.core.models import Account, Folder, Message


class SyncEventType(Enum):
    """Types of sync events."""

    NEW_MESSAGE = auto()
    MESSAGE_DELETED = auto()
    FLAGS_CHANGED = auto()
    FOLDER_CREATED = auto()
    FOLDER_DELETED = auto()
    SYNC_ERROR = auto()
    SYNC_COMPLETE = auto()


@dataclass
class SyncEvent:
    """Event emitted during sync operations."""

    event_type: SyncEventType
    account_id: str
    folder_id: str | None = None
    message_id: str | None = None
    remote_uid: str | None = None
    data: dict | None = None
    error: str | None = None
    timestamp: datetime | None = None

    def __post_init__(self):
        if self.timestamp is None:
            self.timestamp = datetime.now()


@dataclass
class FolderInfo:
    """Information about a remote folder."""

    name: str
    remote_name: str
    delimiter: str
    flags: list[str]
    is_selectable: bool = True
    uidvalidity: int | None = None
    uidnext: int | None = None
    message_count: int = 0
    unseen_count: int = 0


@dataclass
class MessageEnvelope:
    """Basic message metadata from server."""

    uid: str
    message_id: str | None
    subject: str | None
    from_address: str | None
    to_addresses: list[str]
    cc_addresses: list[str]
    date: datetime | None
    flags: list[str]
    size: int = 0
    in_reply_to: str | None = None
    references: list[str] | None = None


class AbstractBackend(ABC):
    """Abstract base class for email backends.

    Defines the interface that all email backends (IMAP, Gmail, etc.)
    must implement. All operations are async.
    """

    def __init__(self, account: Account) -> None:
        """Initialize backend with account configuration.

        Args:
            account: Account configuration
        """
        self.account = account
        self._connected = False

    @property
    def is_connected(self) -> bool:
        """Check if backend is connected."""
        return self._connected

    @abstractmethod
    async def connect(self) -> None:
        """Establish connection to the mail server.

        Raises:
            ConnectionError: If connection fails
            AuthenticationError: If authentication fails
        """
        pass

    @abstractmethod
    async def disconnect(self) -> None:
        """Close connection to the mail server."""
        pass

    @abstractmethod
    async def authenticate(self, password: str | None = None, oauth_token: str | None = None) -> None:
        """Authenticate with the mail server.

        Args:
            password: Password for basic auth
            oauth_token: OAuth2 token for OAuth auth

        Raises:
            AuthenticationError: If authentication fails
        """
        pass

    # ==================== Folder Operations ====================

    @abstractmethod
    async def list_folders(self) -> list[FolderInfo]:
        """List all folders/mailboxes on the server.

        Returns:
            List of folder information
        """
        pass

    @abstractmethod
    async def select_folder(self, folder_name: str) -> FolderInfo:
        """Select a folder for subsequent operations.

        Args:
            folder_name: Name of folder to select

        Returns:
            Folder information including message counts

        Raises:
            FolderNotFoundError: If folder doesn't exist
        """
        pass

    @abstractmethod
    async def create_folder(self, folder_name: str) -> None:
        """Create a new folder.

        Args:
            folder_name: Name of folder to create
        """
        pass

    @abstractmethod
    async def delete_folder(self, folder_name: str) -> None:
        """Delete a folder.

        Args:
            folder_name: Name of folder to delete
        """
        pass

    # ==================== Message Operations ====================

    @abstractmethod
    async def fetch_message_list(
        self,
        folder_name: str,
        since_uid: str | None = None,
        limit: int | None = None,
    ) -> list[MessageEnvelope]:
        """Fetch list of message envelopes from a folder.

        Args:
            folder_name: Folder to fetch from
            since_uid: Only fetch messages with UID greater than this
            limit: Maximum number of messages to fetch

        Returns:
            List of message envelopes
        """
        pass

    @abstractmethod
    async def fetch_message(self, folder_name: str, uid: str) -> bytes:
        """Fetch full message content.

        Args:
            folder_name: Folder containing the message
            uid: Message UID

        Returns:
            Raw message bytes (RFC 2822 format)

        Raises:
            MessageNotFoundError: If message doesn't exist
        """
        pass

    @abstractmethod
    async def fetch_messages_batch(
        self,
        folder_name: str,
        uids: list[str],
    ) -> dict[str, bytes]:
        """Fetch multiple messages in a batch.

        Args:
            folder_name: Folder containing the messages
            uids: List of message UIDs

        Returns:
            Dict mapping UID to raw message bytes
        """
        pass

    @abstractmethod
    async def move_message(
        self,
        uid: str,
        from_folder: str,
        to_folder: str,
    ) -> str | None:
        """Move a message to a different folder.

        Args:
            uid: Message UID
            from_folder: Source folder
            to_folder: Destination folder

        Returns:
            New UID in destination folder, or None if server doesn't support UIDPLUS
        """
        pass

    async def archive_message(self, uid: str, from_folder: str) -> None:
        """Archive a message (remove from inbox).

        Default implementation moves to Archive folder. Gmail overrides
        to just remove the inbox label.

        Args:
            uid: Message UID
            from_folder: Source folder (typically INBOX)
        """
        # Default: move to Archive folder (IMAP servers)
        await self.move_message(uid, from_folder, "Archive")

    @abstractmethod
    async def copy_message(
        self,
        uid: str,
        from_folder: str,
        to_folder: str,
    ) -> str | None:
        """Copy a message to a different folder.

        Args:
            uid: Message UID
            from_folder: Source folder
            to_folder: Destination folder

        Returns:
            New UID in destination folder, or None if server doesn't support UIDPLUS
        """
        pass

    @abstractmethod
    async def delete_message(self, folder_name: str, uid: str) -> None:
        """Delete a message (mark as deleted and expunge).

        Args:
            folder_name: Folder containing the message
            uid: Message UID
        """
        pass

    @abstractmethod
    async def set_flags(
        self,
        folder_name: str,
        uid: str,
        flags: list[str],
        add: bool = True,
    ) -> None:
        """Set or remove flags on a message.

        Args:
            folder_name: Folder containing the message
            uid: Message UID
            flags: List of flags (e.g., ['\\Seen', '\\Flagged'])
            add: If True, add flags; if False, remove flags
        """
        pass

    @abstractmethod
    async def mark_read(self, folder_name: str, uid: str) -> None:
        """Mark a message as read.

        Args:
            folder_name: Folder containing the message
            uid: Message UID
        """
        pass

    @abstractmethod
    async def mark_unread(self, folder_name: str, uid: str) -> None:
        """Mark a message as unread.

        Args:
            folder_name: Folder containing the message
            uid: Message UID
        """
        pass

    @abstractmethod
    async def mark_flagged(self, folder_name: str, uid: str, flagged: bool = True) -> None:
        """Set or remove the flagged/starred status.

        Args:
            folder_name: Folder containing the message
            uid: Message UID
            flagged: True to flag, False to unflag
        """
        pass

    # ==================== Send Operations ====================

    @abstractmethod
    async def send_message(self, raw_message: bytes) -> None:
        """Send an email message.

        Args:
            raw_message: Raw message bytes (RFC 2822 format)

        Raises:
            SendError: If sending fails
        """
        pass

    @abstractmethod
    async def save_draft(self, raw_message: bytes) -> str:
        """Save a message as draft.

        Args:
            raw_message: Raw message bytes

        Returns:
            UID of saved draft
        """
        pass

    # ==================== IDLE/Push ====================

    @abstractmethod
    async def idle_start(self, folder_name: str) -> None:
        """Start IDLE mode for real-time notifications.

        Args:
            folder_name: Folder to watch
        """
        pass

    @abstractmethod
    async def idle_stop(self) -> None:
        """Stop IDLE mode."""
        pass

    @abstractmethod
    async def idle_wait(self, timeout: float = 29 * 60) -> list[SyncEvent]:
        """Wait for IDLE events.

        Args:
            timeout: Maximum time to wait in seconds (default: 29 minutes)

        Returns:
            List of sync events that occurred
        """
        pass

    # ==================== Sync Operations ====================

    async def sync_folder(
        self,
        folder_name: str,
        local_uids: set[str],
        last_uidvalidity: int | None = None,
    ) -> AsyncIterator[SyncEvent]:
        """Sync a folder with the server.

        This is a higher-level operation that compares local and remote
        state and yields events for changes.

        Args:
            folder_name: Folder to sync
            local_uids: Set of UIDs we have locally
            last_uidvalidity: Last known UIDVALIDITY (triggers full resync if changed)

        Yields:
            SyncEvent for each change detected
        """
        # Default implementation - can be overridden for provider-specific optimizations
        folder_info = await self.select_folder(folder_name)

        # Check UIDVALIDITY
        if last_uidvalidity is not None and folder_info.uidvalidity != last_uidvalidity:
            # UIDVALIDITY changed - need full resync
            yield SyncEvent(
                event_type=SyncEventType.SYNC_ERROR,
                account_id=self.account.id,
                folder_id=folder_name,
                error="UIDVALIDITY changed - full resync required",
            )
            return

        # Fetch remote message list
        remote_messages = await self.fetch_message_list(folder_name)
        remote_uids = {m.uid for m in remote_messages}

        # Find new messages
        new_uids = remote_uids - local_uids
        for envelope in remote_messages:
            if envelope.uid in new_uids:
                yield SyncEvent(
                    event_type=SyncEventType.NEW_MESSAGE,
                    account_id=self.account.id,
                    folder_id=folder_name,
                    remote_uid=envelope.uid,
                    data={"envelope": envelope},
                )

        # Find deleted messages
        deleted_uids = local_uids - remote_uids
        for uid in deleted_uids:
            yield SyncEvent(
                event_type=SyncEventType.MESSAGE_DELETED,
                account_id=self.account.id,
                folder_id=folder_name,
                remote_uid=uid,
            )

        yield SyncEvent(
            event_type=SyncEventType.SYNC_COMPLETE,
            account_id=self.account.id,
            folder_id=folder_name,
            data={"uidvalidity": folder_info.uidvalidity},
        )


class AuthenticationError(Exception):
    """Raised when authentication fails."""

    pass


class ConnectionError(Exception):
    """Raised when connection fails."""

    pass


class FolderNotFoundError(Exception):
    """Raised when a folder doesn't exist."""

    pass


class MessageNotFoundError(Exception):
    """Raised when a message doesn't exist."""

    pass


class SendError(Exception):
    """Raised when sending a message fails."""

    pass
