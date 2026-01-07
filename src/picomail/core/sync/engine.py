"""Sync engine for orchestrating email synchronization."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, auto
from typing import TYPE_CHECKING, Callable

import structlog

from picomail.backends.base import (
    AbstractBackend,
    SyncEvent,
    SyncEventType,
)
from picomail.core.models import Account, BackendType, Folder, FolderType, Message
from picomail.platform.keychain import CredentialManager

if TYPE_CHECKING:
    from picomail.core.storage import Database, MaildirStorage

logger = structlog.get_logger()


class SyncStatus(Enum):
    """Sync status for an account."""

    IDLE = auto()
    SYNCING = auto()
    ERROR = auto()
    OFFLINE = auto()


@dataclass
class AccountSyncState:
    """State tracking for a single account's sync."""

    account_id: str
    status: SyncStatus = SyncStatus.IDLE
    last_sync: datetime | None = None
    last_error: str | None = None
    syncing_folder: str | None = None
    progress: float = 0.0  # 0.0 to 1.0


@dataclass
class SyncProgress:
    """Progress update during sync."""

    account_id: str
    folder_name: str | None
    current: int
    total: int
    message: str


class SyncEngine:
    """Orchestrates email synchronization across all accounts.

    Responsibilities:
    - Managing backend connections
    - Coordinating sync operations
    - Handling offline queue
    - Emitting progress and status updates
    """

    def __init__(
        self,
        db: Database,
        maildir: MaildirStorage,
    ) -> None:
        """Initialize sync engine.

        Args:
            db: Database instance
            maildir: Maildir storage instance
        """
        self.db = db
        self.maildir = maildir

        # Backend instances per account
        self._backends: dict[str, AbstractBackend] = {}

        # Sync state per account
        self._states: dict[str, AccountSyncState] = {}

        # Event callbacks
        self._on_progress: list[Callable[[SyncProgress], None]] = []
        self._on_status_change: list[Callable[[str, SyncStatus], None]] = []
        self._on_new_message: list[Callable[[Message], None]] = []

        # Sync tasks
        self._sync_tasks: dict[str, asyncio.Task] = {}
        self._idle_tasks: dict[str, asyncio.Task] = {}

        # Control
        self._running = False

    def on_progress(self, callback: Callable[[SyncProgress], None]) -> None:
        """Register a progress callback."""
        self._on_progress.append(callback)

    def on_status_change(self, callback: Callable[[str, SyncStatus], None]) -> None:
        """Register a status change callback."""
        self._on_status_change.append(callback)

    def on_new_message(self, callback: Callable[[Message], None]) -> None:
        """Register a new message callback."""
        self._on_new_message.append(callback)

    def _emit_progress(self, progress: SyncProgress) -> None:
        """Emit progress update."""
        for callback in self._on_progress:
            try:
                callback(progress)
            except Exception as e:
                logger.warning("Progress callback error", error=str(e))

    def _emit_status_change(self, account_id: str, status: SyncStatus) -> None:
        """Emit status change."""
        for callback in self._on_status_change:
            try:
                callback(account_id, status)
            except Exception as e:
                logger.warning("Status callback error", error=str(e))

    def _emit_new_message(self, message: Message) -> None:
        """Emit new message notification."""
        for callback in self._on_new_message:
            try:
                callback(message)
            except Exception as e:
                logger.warning("New message callback error", error=str(e))

    async def get_backend(self, account: Account) -> AbstractBackend:
        """Get or create a backend for an account.

        Args:
            account: Account to get backend for

        Returns:
            Connected and authenticated backend
        """
        if account.id in self._backends:
            backend = self._backends[account.id]
            if backend.is_connected:
                return backend

        # Create new backend
        if account.backend_type == BackendType.IMAP:
            from picomail.backends.imap_backend import IMAPBackend
            backend = IMAPBackend(account)
        elif account.backend_type == BackendType.GMAIL:
            from picomail.backends.gmail_backend import GmailBackend
            backend = GmailBackend(account)
        else:
            raise ValueError(f"Unknown backend type: {account.backend_type}")

        # Connect and authenticate
        await backend.connect()

        # Get credentials
        creds = CredentialManager(account.id)
        if account.backend_type == BackendType.GMAIL:
            access_token, _ = creds.get_oauth()
            await backend.authenticate(oauth_token=access_token)
        else:
            password = creds.get_imap_password()
            await backend.authenticate(password=password)

        self._backends[account.id] = backend
        return backend

    async def sync_account(self, account: Account) -> None:
        """Sync a single account.

        Args:
            account: Account to sync
        """
        account_id = account.id

        # Update state
        if account_id not in self._states:
            self._states[account_id] = AccountSyncState(account_id=account_id)

        state = self._states[account_id]
        state.status = SyncStatus.SYNCING
        state.last_error = None
        self._emit_status_change(account_id, SyncStatus.SYNCING)

        try:
            backend = await self.get_backend(account)

            # Sync folders first
            await self._sync_folders(account, backend)

            # Get folders to sync (prioritize inbox)
            folders = self.db.get_folders_for_account(account_id)
            folders.sort(key=lambda f: (0 if f.folder_type == FolderType.INBOX else 1, f.name))

            # Sync each folder
            total_folders = len(folders)
            for i, folder in enumerate(folders):
                if not folder.is_selectable:
                    continue

                state.syncing_folder = folder.name
                state.progress = i / total_folders

                self._emit_progress(
                    SyncProgress(
                        account_id=account_id,
                        folder_name=folder.name,
                        current=i,
                        total=total_folders,
                        message=f"Syncing {folder.name}...",
                    )
                )

                await self._sync_folder(account, folder, backend)

            # Update account
            account.last_sync = datetime.now()
            account.sync_error = None
            self.db.save_account(account)

            state.status = SyncStatus.IDLE
            state.last_sync = datetime.now()
            state.progress = 1.0
            self._emit_status_change(account_id, SyncStatus.IDLE)

            logger.info("Account sync complete", account_id=account_id)

        except Exception as e:
            logger.error("Account sync failed", account_id=account_id, error=str(e))
            state.status = SyncStatus.ERROR
            state.last_error = str(e)
            self._emit_status_change(account_id, SyncStatus.ERROR)

            # Update account with error
            account.sync_error = str(e)
            self.db.save_account(account)

    async def _sync_folders(self, account: Account, backend: AbstractBackend) -> None:
        """Sync folder list from server.

        Args:
            account: Account being synced
            backend: Connected backend
        """
        logger.debug("Syncing folder list", account_id=account.id)

        # Get remote folders
        remote_folders = await backend.list_folders()

        # Get local folders
        local_folders = {f.remote_name: f for f in self.db.get_folders_for_account(account.id)}

        # Update or create folders
        for remote in remote_folders:
            if remote.remote_name in local_folders:
                # Update existing
                folder = local_folders[remote.remote_name]
                folder.uidvalidity = remote.uidvalidity
                folder.uidnext = remote.uidnext
                folder.updated_at = datetime.now()
            else:
                # Create new
                folder = Folder(
                    account_id=account.id,
                    name=remote.name,
                    remote_name=remote.remote_name,
                    folder_type=Folder.detect_type(remote.name),
                    delimiter=remote.delimiter,
                    is_selectable=remote.is_selectable,
                    uidvalidity=remote.uidvalidity,
                    uidnext=remote.uidnext,
                )

                # Create Maildir structure
                self.maildir.ensure_folder_exists(account.id, remote.name)

            self.db.save_folder(folder)

        logger.debug("Folder sync complete", account_id=account.id, count=len(remote_folders))

    async def _sync_folder(
        self,
        account: Account,
        folder: Folder,
        backend: AbstractBackend,
    ) -> None:
        """Sync a single folder.

        Args:
            account: Account being synced
            folder: Folder to sync
            backend: Connected backend
        """
        logger.debug("Syncing folder", account_id=account.id, folder=folder.name)

        # Get local message UIDs
        local_messages = self.db.get_messages_for_folder(folder.id, limit=10000)
        local_uids = {m.remote_uid for m in local_messages if m.remote_uid}

        # Sync with server
        new_count = 0
        deleted_count = 0

        async for event in backend.sync_folder(
            folder.remote_name,
            local_uids,
            folder.uidvalidity,
        ):
            if event.event_type == SyncEventType.NEW_MESSAGE:
                # Download new message
                await self._download_message(account, folder, backend, event.remote_uid)
                new_count += 1

            elif event.event_type == SyncEventType.MESSAGE_DELETED:
                # Delete local message
                for msg in local_messages:
                    if msg.remote_uid == event.remote_uid:
                        if msg.maildir_path:
                            self.maildir.delete_message(msg.maildir_path)
                        self.db.delete_message(msg.id)
                        deleted_count += 1
                        break

            elif event.event_type == SyncEventType.SYNC_COMPLETE:
                # Update folder metadata
                if event.data and "uidvalidity" in event.data:
                    folder.uidvalidity = event.data["uidvalidity"]
                    self.db.save_folder(folder)

            elif event.event_type == SyncEventType.SYNC_ERROR:
                logger.warning(
                    "Folder sync error",
                    account_id=account.id,
                    folder=folder.name,
                    error=event.error,
                )

        # Update folder counts
        self.db.update_folder_counts(folder.id)

        logger.debug(
            "Folder sync complete",
            account_id=account.id,
            folder=folder.name,
            new=new_count,
            deleted=deleted_count,
        )

    async def _download_message(
        self,
        account: Account,
        folder: Folder,
        backend: AbstractBackend,
        uid: str,
    ) -> Message | None:
        """Download and store a single message.

        Args:
            account: Account
            folder: Folder
            backend: Backend
            uid: Message UID

        Returns:
            Created Message or None on error
        """
        try:
            # Fetch message
            raw_message = await backend.fetch_message(folder.remote_name, uid)

            # Parse message
            import email
            parsed = email.message_from_bytes(raw_message, policy=email.policy.default)

            # Extract metadata
            from picomail.core.models import Address

            from_header = parsed.get("From", "")
            from_address = Address.parse(from_header) if from_header else None

            to_header = parsed.get("To", "")
            to_addresses = Address.parse_list(to_header) if to_header else []

            cc_header = parsed.get("Cc", "")
            cc_addresses = Address.parse_list(cc_header) if cc_header else []

            # Parse date
            date_header = parsed.get("Date", "")
            date_sent = None
            if date_header:
                try:
                    from email.utils import parsedate_to_datetime
                    date_sent = parsedate_to_datetime(date_header)
                except Exception:
                    pass

            # Get message-id and threading headers
            message_id = parsed.get("Message-ID", "")
            in_reply_to = parsed.get("In-Reply-To", "")
            references_header = parsed.get("References", "")
            references = references_header.split() if references_header else []

            # Store in Maildir
            maildir_path = self.maildir.store_message(
                account.id,
                folder.name,
                raw_message,
                is_read=False,  # Will be updated from flags
            )

            # Get snippet
            snippet = self.maildir.get_snippet(parsed)

            # Check for attachments
            has_attachments = False
            if parsed.is_multipart():
                for part in parsed.walk():
                    if part.get_content_disposition() == "attachment":
                        has_attachments = True
                        break

            # Create message record
            message = Message(
                account_id=account.id,
                folder_id=folder.id,
                remote_uid=uid,
                message_id=message_id.strip("<>") if message_id else None,
                in_reply_to=in_reply_to.strip("<>") if in_reply_to else None,
                references=[r.strip("<>") for r in references],
                subject=parsed.get("Subject", ""),
                from_address=from_address,
                to_addresses=to_addresses,
                cc_addresses=cc_addresses,
                date_sent=date_sent,
                date_received=datetime.now(),
                snippet=snippet,
                maildir_path=maildir_path,
                size_bytes=len(raw_message),
                has_attachments=has_attachments,
            )

            # Save to database
            self.db.save_message(message)

            # Index body for search
            body_text = self.maildir.extract_body_text(parsed)
            if body_text:
                self.db.index_message_body(message.id, body_text)

            # Emit new message event
            self._emit_new_message(message)

            logger.debug(
                "Downloaded message",
                account_id=account.id,
                folder=folder.name,
                uid=uid,
                subject=message.subject[:50] if message.subject else "(no subject)",
            )

            return message

        except Exception as e:
            logger.error(
                "Failed to download message",
                account_id=account.id,
                folder=folder.name,
                uid=uid,
                error=str(e),
            )
            return None

    async def sync_all_accounts(self) -> None:
        """Sync all enabled accounts."""
        accounts = self.db.get_all_accounts()
        enabled = [a for a in accounts if a.is_enabled]

        logger.info("Starting sync for all accounts", count=len(enabled))

        for account in enabled:
            await self.sync_account(account)

    async def start_idle_watch(self, account: Account) -> None:
        """Start IDLE watching for an account's inbox.

        Args:
            account: Account to watch
        """
        if account.id in self._idle_tasks:
            return

        async def idle_loop():
            try:
                backend = await self.get_backend(account)

                # Find inbox
                inbox = self.db.get_folder_by_type(account.id, "inbox")
                if not inbox:
                    return

                while self._running:
                    await backend.idle_start(inbox.remote_name)

                    events = await backend.idle_wait()

                    await backend.idle_stop()

                    for event in events:
                        if event.event_type == SyncEventType.NEW_MESSAGE:
                            # Sync the inbox
                            await self._sync_folder(account, inbox, backend)

            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.error("IDLE watch error", account_id=account.id, error=str(e))

        self._idle_tasks[account.id] = asyncio.create_task(idle_loop())

    async def stop_idle_watch(self, account_id: str) -> None:
        """Stop IDLE watching for an account."""
        if account_id in self._idle_tasks:
            self._idle_tasks[account_id].cancel()
            try:
                await self._idle_tasks[account_id]
            except asyncio.CancelledError:
                pass
            del self._idle_tasks[account_id]

    async def start(self) -> None:
        """Start the sync engine."""
        self._running = True
        logger.info("Sync engine started")

        # Initial sync
        await self.sync_all_accounts()

        # Start IDLE for all accounts
        accounts = self.db.get_all_accounts()
        for account in accounts:
            if account.is_enabled:
                await self.start_idle_watch(account)

    async def stop(self) -> None:
        """Stop the sync engine."""
        self._running = False

        # Stop all IDLE watches
        for account_id in list(self._idle_tasks.keys()):
            await self.stop_idle_watch(account_id)

        # Disconnect all backends
        for backend in self._backends.values():
            try:
                await backend.disconnect()
            except Exception:
                pass
        self._backends.clear()

        logger.info("Sync engine stopped")

    def get_status(self, account_id: str) -> AccountSyncState | None:
        """Get sync status for an account."""
        return self._states.get(account_id)
