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
from picomail.core.models import Account, Attachment, BackendType, Folder, FolderType, Message
from picomail.platform.keychain import CredentialManager

if TYPE_CHECKING:
    from email.message import EmailMessage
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

    # Default batch size for message downloads.
    # 10 keeps UI responsive during initial sync.
    # Increase to 50 for faster sync after initial load.
    DEFAULT_BATCH_SIZE = 3  # Small batches for UI responsiveness

    def __init__(
        self,
        db: Database,
        maildir: MaildirStorage,
        batch_size: int | None = None,
    ) -> None:
        """Initialize sync engine.

        Args:
            db: Database instance
            maildir: Maildir storage instance
            batch_size: Number of messages to fetch in parallel (default: 20)
        """
        self.db = db
        self.maildir = maildir
        self.batch_size = batch_size or self.DEFAULT_BATCH_SIZE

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

                # Yield to keep UI responsive between folders
                await asyncio.sleep(0.1)  # 100ms yield between folders for UI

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

        # Get local message UIDs and message_ids
        local_messages = self.db.get_messages_for_folder(folder.id, limit=10000)
        local_uids = {m.remote_uid for m in local_messages if m.remote_uid}
        # Also track by message_id for messages indexed from Maildir (no remote_uid)
        local_message_ids = {m.message_id: m for m in local_messages if m.message_id}

        # Collect events from server
        new_uids: list[str] = []
        deleted_uids: list[str] = []

        async for event in backend.sync_folder(
            folder.remote_name,
            local_uids,
            folder.uidvalidity,
        ):
            if event.event_type == SyncEventType.NEW_MESSAGE:
                new_uids.append(event.remote_uid)
                if len(new_uids) <= 5:
                    logger.debug("New message UID detected", uid=event.remote_uid, folder=folder.name)

            elif event.event_type == SyncEventType.MESSAGE_DELETED:
                deleted_uids.append(event.remote_uid)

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

        # Handle deleted messages
        for uid in deleted_uids:
            for msg in local_messages:
                if msg.remote_uid == uid:
                    if msg.maildir_path:
                        self.maildir.delete_message(msg.maildir_path)
                    self.db.delete_message(msg.id)
                    break

        # Download new messages in batches
        total_new = len(new_uids)
        logger.info("Folder sync found messages", folder=folder.name, new=total_new, deleted=len(deleted_uids))

        # Skip download if we already have messages locally (indexed from Maildir)
        # and there are too many "new" messages (likely a re-sync issue)
        local_count = len(local_messages)
        if local_count > 0 and total_new > local_count * 0.5:
            logger.info(
                "Skipping bulk download - likely already have messages from Maildir",
                folder=folder.name,
                local=local_count,
                new=total_new,
            )
            total_new = 0  # Skip the download loop

        if total_new > 0:
            downloaded = 0

            for batch_start in range(0, total_new, self.batch_size):
                batch_uids = new_uids[batch_start:batch_start + self.batch_size]

                # Emit progress
                self._emit_progress(
                    SyncProgress(
                        account_id=account.id,
                        folder_name=folder.name,
                        current=downloaded,
                        total=total_new,
                        message=f"Downloading {folder.name}: {downloaded}/{total_new}",
                    )
                )

                # Fetch batch
                try:
                    raw_messages = await backend.fetch_messages_batch(
                        folder.remote_name, batch_uids
                    )
                except Exception as e:
                    import traceback
                    logger.error(
                        "Batch fetch exception",
                        folder=folder.name,
                        error=str(e),
                        traceback=traceback.format_exc(),
                    )
                    raise

                logger.debug(
                    "Batch fetch result",
                    folder=folder.name,
                    requested=len(batch_uids),
                    received=len(raw_messages),
                )

                # Process each message in the batch
                for uid in batch_uids:
                    raw_message = raw_messages.get(uid)
                    if raw_message:
                        # Check if we already have this message by Message-ID
                        # (handles messages indexed from Maildir without remote_uid)
                        msg_id = self._extract_message_id(raw_message)
                        if msg_id and msg_id in local_message_ids:
                            # Update existing message with remote_uid
                            existing = local_message_ids[msg_id]
                            if not existing.remote_uid:
                                existing.remote_uid = uid
                                self.db.save_message(existing)
                                logger.debug("Updated remote_uid for existing message", uid=uid, message_id=msg_id)
                        else:
                            await self._process_downloaded_message(
                                account, folder, uid, raw_message
                            )
                    else:
                        logger.warning("No message body for UID", uid=uid, folder=folder.name)
                    downloaded += 1

                    # Yield after each message for UI responsiveness
                    await asyncio.sleep(0.01)  # 10ms yield per message

                # Yield to event loop to keep UI responsive
                await asyncio.sleep(0.1)  # 100ms yield between batches for UI

            # Final progress update
            self._emit_progress(
                SyncProgress(
                    account_id=account.id,
                    folder_name=folder.name,
                    current=total_new,
                    total=total_new,
                    message=f"Downloaded {total_new} messages from {folder.name}",
                )
            )

        # Update folder counts
        self.db.update_folder_counts(folder.id)

        logger.debug(
            "Folder sync complete",
            account_id=account.id,
            folder=folder.name,
            new=total_new,
            deleted=len(deleted_uids),
        )

    def _save_attachments_for_message(
        self, message: Message, parsed: "EmailMessage"
    ) -> None:
        """Extract and save attachment metadata for a message.

        Args:
            message: The saved message record
            parsed: The parsed email message
        """
        attachments_info = self.maildir.extract_attachments_info(parsed)

        for info in attachments_info:
            attachment = Attachment(
                message_id=message.id,
                filename=str(info["filename"]) if info["filename"] else None,
                content_type=str(info["content_type"]) if info["content_type"] else "application/octet-stream",
                size_bytes=int(info["size_bytes"]) if info["size_bytes"] else 0,
                content_id=str(info["content_id"]) if info["content_id"] else None,
                is_inline=bool(info["is_inline"]),
            )
            self.db.save_attachment(attachment)

        logger.debug(
            "Saved attachments",
            message_id=message.id,
            count=len(attachments_info),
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
            raw_message = await backend.fetch_message(folder.remote_name, uid)
            return await self._process_downloaded_message(account, folder, uid, raw_message)
        except Exception as e:
            logger.error(
                "Failed to download message",
                account_id=account.id,
                folder=folder.name,
                uid=uid,
                error=str(e),
            )
            return None

    async def _process_downloaded_message(
        self,
        account: Account,
        folder: Folder,
        uid: str,
        raw_message: bytes,
    ) -> Message | None:
        """Process and store a downloaded message.

        Args:
            account: Account
            folder: Folder
            uid: Message UID
            raw_message: Raw message bytes

        Returns:
            Created Message or None on error
        """
        logger.debug("Processing message", uid=uid, folder=folder.name, size=len(raw_message))
        try:
            # Parse message
            from email import message_from_bytes, policy
            parsed = message_from_bytes(raw_message, policy=policy.default)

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

            # Save attachment metadata (always try - inline images may not set has_attachments)
            self._save_attachments_for_message(message, parsed)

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
                "Failed to process message",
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
            await asyncio.sleep(0.1)  # 100ms yield between accounts for UI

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

        accounts = self.db.get_all_accounts()

        # Check if we need full sync or just IDLE
        needs_full_sync = False
        for account in accounts:
            if account.is_enabled:
                msg_count = self.db.count_messages_for_account(account.id)
                if msg_count == 0:
                    # No messages - need to either index Maildir or do full sync
                    logger.info("Database empty, indexing Maildir", account=account.email)
                    indexed = await self.rebuild_index_from_maildir(account)
                    if indexed == 0:
                        # No Maildir either - need full sync
                        needs_full_sync = True
                    await asyncio.sleep(0.01)

        # Only do full sync if we have no cached messages
        # Otherwise just start IDLE and let new messages come in
        if needs_full_sync:
            logger.info("No cached messages, doing full sync")
            await self.sync_all_accounts()
        else:
            logger.info("Using cached messages, skipping full sync")
            # Just sync inbox quickly to catch new messages
            for account in accounts:
                if account.is_enabled:
                    await self._quick_inbox_sync(account)
                    # Emit IDLE status after quick sync
                    self._emit_status_change(account.id, SyncStatus.IDLE)

        # Start IDLE for all accounts
        for account in accounts:
            if account.is_enabled:
                await self.start_idle_watch(account)

    async def _quick_inbox_sync(self, account: Account) -> None:
        """Quick sync of just the inbox for new messages.

        Only fetches messages with UID > our highest known UID.
        This is much faster than comparing all UIDs.
        """
        try:
            backend = await self.get_backend(account)
            inbox = self.db.get_folder_by_type(account.id, "inbox")
            if not inbox:
                return

            # Get our highest UID
            highest_uid = self.db.get_highest_uid_for_folder(inbox.id)

            if highest_uid:
                # Fetch only messages with UID > highest_uid
                new_messages = await backend.fetch_message_list(
                    inbox.remote_name,
                    since_uid=highest_uid
                )
                if new_messages:
                    logger.info("Quick sync found new messages", count=len(new_messages))
                    # Download new messages
                    for envelope in new_messages:
                        try:
                            raw = await backend.fetch_message(inbox.remote_name, envelope.uid)
                            await self._process_downloaded_message(account, inbox, envelope.uid, raw)
                            await asyncio.sleep(0.01)
                        except Exception as e:
                            logger.warning("Failed to fetch message", uid=envelope.uid, error=str(e))
                else:
                    logger.debug("No new messages in inbox")
            else:
                # No messages yet, do regular sync
                await self._sync_folder(account, inbox, backend)

        except Exception as e:
            logger.warning("Quick inbox sync failed", account=account.email, error=str(e))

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

    def _extract_message_id(self, raw_message: bytes) -> str | None:
        """Quickly extract Message-ID header from raw message.

        This is faster than parsing the full message when we just need
        to check if we already have it.
        """
        import re
        # Look for Message-ID header in first 4KB (headers are at the start)
        header_chunk = raw_message[:4096].decode("utf-8", errors="replace")
        match = re.search(r"^Message-ID:\s*<?([^>\s]+)>?", header_chunk, re.IGNORECASE | re.MULTILINE)
        if match:
            return match.group(1).strip("<>")
        return None

    async def rebuild_index_from_maildir(self, account: Account) -> int:
        """Rebuild database index from existing Maildir files.

        Use this to index messages that are already in Maildir without
        re-downloading from the server.

        Args:
            account: Account to rebuild index for

        Returns:
            Number of messages indexed
        """
        account_id = account.id
        logger.info("Rebuilding index from Maildir", account_id=account_id)

        # Get all folders for this account
        folders = self.db.get_folders_for_account(account_id)
        if not folders:
            logger.warning("No folders found for account", account_id=account_id)
            return 0

        total_indexed = 0

        for folder in folders:
            if not folder.is_selectable:
                continue

            self._emit_progress(
                SyncProgress(
                    account_id=account_id,
                    folder_name=folder.name,
                    current=0,
                    total=0,
                    message=f"Indexing {folder.name}...",
                )
            )

            # Yield to keep UI responsive
            await asyncio.sleep(0.01)  # 10ms yield for UI responsiveness

            # Get existing message paths in DB for this folder
            existing_messages = self.db.get_messages_for_folder(folder.id, limit=100000)
            existing_paths = {m.maildir_path for m in existing_messages if m.maildir_path}

            # Get all messages from Maildir
            try:
                maildir_messages = self.maildir.get_all_messages_in_folder(
                    account_id, folder.name
                )
            except Exception as e:
                logger.warning(
                    "Failed to read Maildir folder",
                    folder=folder.name,
                    error=str(e),
                )
                continue

            folder_indexed = 0
            for i, (maildir_path, parsed) in enumerate(maildir_messages):
                # Skip if already in database
                if maildir_path in existing_paths:
                    continue

                # Index this message
                try:
                    await self._index_maildir_message(
                        account, folder, maildir_path, parsed
                    )
                    folder_indexed += 1
                    total_indexed += 1
                except Exception as e:
                    logger.warning(
                        "Failed to index message",
                        path=maildir_path,
                        error=str(e),
                    )

                # Yield after each message for UI responsiveness
                await asyncio.sleep(0.01)  # 10ms yield per message

                # Update progress every 10 messages
                if i > 0 and i % 10 == 0:
                    await asyncio.sleep(0.1)  # 100ms extra yield for UI
                    self._emit_progress(
                        SyncProgress(
                            account_id=account_id,
                            folder_name=folder.name,
                            current=i,
                            total=len(maildir_messages),
                            message=f"Indexing {folder.name}: {i}/{len(maildir_messages)}",
                        )
                    )

            logger.info(
                "Indexed folder from Maildir",
                folder=folder.name,
                indexed=folder_indexed,
            )

            # Update folder counts
            self.db.update_folder_counts(folder.id)

        logger.info(
            "Maildir index rebuild complete",
            account_id=account_id,
            total=total_indexed,
        )
        return total_indexed

    async def _index_maildir_message(
        self,
        account: Account,
        folder: Folder,
        maildir_path: str,
        parsed: "EmailMessage",
    ) -> Message:
        """Index a single message from Maildir into the database.

        Args:
            account: Account
            folder: Folder
            maildir_path: Relative path to message file
            parsed: Parsed email message

        Returns:
            Created Message
        """
        from email.utils import parsedate_to_datetime
        from picomail.core.models import Address, Message

        # Extract metadata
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
                date_sent = parsedate_to_datetime(date_header)
            except Exception:
                pass

        # Get message-id and threading headers
        message_id = parsed.get("Message-ID", "")
        in_reply_to = parsed.get("In-Reply-To", "")
        references_header = parsed.get("References", "")
        references = references_header.split() if references_header else []

        # Get snippet
        snippet = self.maildir.get_snippet(parsed)

        # Parse flags from filename
        flags = {"is_read": False, "is_flagged": False, "is_answered": False, "is_draft": False}
        if ":2," in maildir_path:
            flag_str = maildir_path.rsplit(":2,", 1)[1]
            flags = self.maildir.string_to_flags(flag_str)

        # Check for attachments
        has_attachments = False
        if parsed.is_multipart():
            for part in parsed.walk():
                if part.get_content_disposition() == "attachment":
                    has_attachments = True
                    break

        # Get file size
        full_path = self.maildir.base_path / maildir_path
        size_bytes = full_path.stat().st_size if full_path.exists() else 0

        # Create message record (no remote_uid since we're indexing from local)
        message = Message(
            account_id=account.id,
            folder_id=folder.id,
            remote_uid=None,  # Unknown - will be set on next IMAP sync
            message_id=message_id.strip("<>") if message_id else None,
            in_reply_to=in_reply_to.strip("<>") if in_reply_to else None,
            references=[r.strip("<>") for r in references],
            subject=parsed.get("Subject", ""),
            from_address=from_address,
            to_addresses=to_addresses,
            cc_addresses=cc_addresses,
            date_sent=date_sent,
            date_received=date_sent,  # Use sent date as received date
            snippet=snippet,
            maildir_path=maildir_path,
            size_bytes=size_bytes,
            has_attachments=has_attachments,
            is_read=flags["is_read"],
            is_flagged=flags["is_flagged"],
            is_answered=flags["is_answered"],
            is_draft=flags["is_draft"],
        )

        # Save to database
        self.db.save_message(message)

        # Save attachment metadata (always try - inline images may not set has_attachments)
        self._save_attachments_for_message(message, parsed)

        # Index body for search
        body_text = self.maildir.extract_body_text(parsed)
        if body_text:
            self.db.index_message_body(message.id, body_text)

        return message

