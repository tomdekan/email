"""IMAP backend implementation using aioimaplib."""

from __future__ import annotations

import asyncio
import re
import smtplib
import ssl
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING

import aioimaplib
import structlog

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

if TYPE_CHECKING:
    from picomail.core.models import Account

logger = structlog.get_logger()

# IMAP flag mappings
IMAP_FLAGS = {
    "\\Seen": "read",
    "\\Answered": "answered",
    "\\Flagged": "flagged",
    "\\Deleted": "deleted",
    "\\Draft": "draft",
}


class IMAPBackend(AbstractBackend):
    """IMAP backend using aioimaplib for async operations.

    Supports:
    - IMAP4rev1 with IDLE for push notifications
    - OAuth2 and plain authentication
    - CONDSTORE/QRESYNC for efficient sync (if server supports)
    """

    def __init__(self, account: Account) -> None:
        super().__init__(account)
        self._client: aioimaplib.IMAP4_SSL | aioimaplib.IMAP4 | None = None
        self._idle_task: asyncio.Task | None = None
        self._idle_event: asyncio.Event = asyncio.Event()
        self._current_folder: str | None = None
        self._capabilities: set[str] = set()
        # Lock to serialize all IMAP operations (aioimaplib doesn't support concurrent commands)
        self._lock: asyncio.Lock = asyncio.Lock()

    @property
    def config(self):
        """Get IMAP configuration."""
        return self.account.imap_config

    async def connect(self) -> None:
        """Establish connection to IMAP server."""
        if self._connected:
            return

        try:
            host = self.config.host
            port = self.config.port

            logger.info("Connecting to IMAP server", host=host, port=port)

            if self.config.use_ssl:
                self._client = aioimaplib.IMAP4_SSL(host=host, port=port)
            else:
                self._client = aioimaplib.IMAP4(host=host, port=port)

            await self._client.wait_hello_from_server()

            # Get capabilities - aioimaplib stores them after hello
            # Access via protocol.capabilities or send CAPABILITY command
            try:
                if hasattr(self._client, 'protocol') and hasattr(self._client.protocol, 'capabilities'):
                    self._capabilities = set(self._client.protocol.capabilities)
                else:
                    # Send CAPABILITY command manually
                    response = await self._client.protocol.execute(
                        aioimaplib.Command('CAPABILITY', self._client.protocol.new_tag())
                    )
                    if response.result == "OK":
                        for line in response.lines:
                            if isinstance(line, bytes):
                                line = line.decode("utf-8", errors="replace")
                            if "CAPABILITY" in line.upper():
                                caps = line.upper().replace("CAPABILITY", "").split()
                                self._capabilities.update(caps)
            except Exception as cap_err:
                # Capabilities are optional, continue without them
                logger.debug("Could not get capabilities", error=str(cap_err))

            self._connected = True
            logger.info(
                "Connected to IMAP server",
                host=host,
                capabilities=list(self._capabilities)[:10] if self._capabilities else [],
            )

        except Exception as e:
            logger.error("Failed to connect to IMAP server", error=str(e))
            raise ConnectionError(f"Failed to connect: {e}") from e

    async def disconnect(self) -> None:
        """Close IMAP connection."""
        if self._idle_task:
            await self.idle_stop()

        if self._client:
            try:
                await self._client.logout()
            except Exception:
                pass
            self._client = None

        self._connected = False
        self._current_folder = None
        logger.info("Disconnected from IMAP server")

    async def authenticate(
        self,
        password: str | None = None,
        oauth_token: str | None = None,
    ) -> None:
        """Authenticate with IMAP server."""
        if not self._client:
            raise ConnectionError("Not connected")

        username = self.config.username

        async with self._lock:
            try:
                if oauth_token and "AUTH=XOAUTH2" in self._capabilities:
                    # OAuth2 authentication
                    logger.info("Authenticating with OAuth2", username=username)
                    auth_string = f"user={username}\x01auth=Bearer {oauth_token}\x01\x01"
                    response = await self._client.authenticate("XOAUTH2", lambda x: auth_string)
                else:
                    # Plain password authentication
                    logger.info("Authenticating with password", username=username)
                    response = await self._client.login(username, password)

                if response.result != "OK":
                    raise AuthenticationError(f"Authentication failed: {response.lines}")

                logger.info("Authentication successful", username=username)

            except aioimaplib.Abort as e:
                raise AuthenticationError(f"Authentication aborted: {e}") from e
            except Exception as e:
                if "Authentication" in str(type(e).__name__):
                    raise
                raise AuthenticationError(f"Authentication failed: {e}") from e

    # ==================== Folder Operations ====================

    async def list_folders(self) -> list[FolderInfo]:
        """List all folders on the server."""
        if not self._client:
            raise ConnectionError("Not connected")

        async with self._lock:
            response = await self._client.list('""', "*")
        if response.result != "OK":
            logger.error("Failed to list folders", response=response.lines)
            return []

        folders = []
        # Parse LIST response - aioimaplib strips "* LIST " prefix
        # Format: (\flags) "delimiter" name OR (\flags) "delimiter" "quoted name"
        list_pattern = re.compile(
            r'\(([^)]*)\)\s+"([^"]*)"\s+(?:"([^"]+)"|(\S+))',
        )

        for line in response.lines:
            if isinstance(line, bytes):
                line = line.decode("utf-8", errors="replace")

            match = list_pattern.match(line)
            if match:
                flags_str, delimiter, quoted_name, unquoted_name = match.groups()
                name = quoted_name or unquoted_name or ""
                flags = [f.strip() for f in flags_str.split() if f.strip()]

                # Check if folder is selectable
                is_selectable = "\\Noselect" not in flags

                if name:
                    folders.append(
                        FolderInfo(
                            name=name,
                            remote_name=name,
                            delimiter=delimiter or "/",
                            flags=flags,
                            is_selectable=is_selectable,
                        )
                    )
            elif line.strip():
                # Debug: log unparseable LIST lines
                logger.debug("Unparsed LIST response", line=line)

        logger.debug("Listed folders", count=len(folders))
        return folders

    async def select_folder(self, folder_name: str) -> FolderInfo:
        """Select a folder (acquires lock)."""
        async with self._lock:
            return await self._select_folder_unlocked(folder_name)

    async def _select_folder_unlocked(self, folder_name: str) -> FolderInfo:
        """Select a folder (internal, caller must hold lock)."""
        if not self._client:
            raise ConnectionError("Not connected")

        # Quote folder names with spaces or special characters
        quoted_name = f'"{folder_name}"' if " " in folder_name else folder_name
        response = await self._client.select(quoted_name)
        if response.result != "OK":
            raise FolderNotFoundError(f"Folder not found: {folder_name}")

        self._current_folder = folder_name

        # Parse SELECT response for folder info
        uidvalidity = None
        uidnext = None
        message_count = 0
        unseen_count = 0

        for line in response.lines:
            if isinstance(line, bytes):
                line = line.decode("utf-8", errors="replace")

            line_upper = line.upper()
            if "UIDVALIDITY" in line_upper:
                match = re.search(r"UIDVALIDITY\s+(\d+)", line_upper)
                if match:
                    uidvalidity = int(match.group(1))
            elif "UIDNEXT" in line_upper:
                match = re.search(r"UIDNEXT\s+(\d+)", line_upper)
                if match:
                    uidnext = int(match.group(1))
            elif "EXISTS" in line_upper:
                match = re.search(r"(\d+)\s+EXISTS", line_upper)
                if match:
                    message_count = int(match.group(1))
            elif "UNSEEN" in line_upper:
                match = re.search(r"UNSEEN\s+(\d+)", line_upper)
                if match:
                    unseen_count = int(match.group(1))

        return FolderInfo(
            name=folder_name,
            remote_name=folder_name,
            delimiter="/",
            flags=[],
            is_selectable=True,
            uidvalidity=uidvalidity,
            uidnext=uidnext,
            message_count=message_count,
            unseen_count=unseen_count,
        )

    async def create_folder(self, folder_name: str) -> None:
        """Create a new folder."""
        if not self._client:
            raise ConnectionError("Not connected")

        async with self._lock:
            response = await self._client.create(folder_name)
            if response.result != "OK":
                raise Exception(f"Failed to create folder: {response.lines}")

    async def delete_folder(self, folder_name: str) -> None:
        """Delete a folder."""
        if not self._client:
            raise ConnectionError("Not connected")

        async with self._lock:
            response = await self._client.delete(folder_name)
            if response.result != "OK":
                raise Exception(f"Failed to delete folder: {response.lines}")

    # ==================== Message Operations ====================

    async def fetch_message_list(
        self,
        folder_name: str,
        since_uid: str | None = None,
        limit: int | None = None,
    ) -> list[MessageEnvelope]:
        """Fetch message envelopes from a folder."""
        if not self._client:
            raise ConnectionError("Not connected")

        async with self._lock:
            # Select folder if needed
            if self._current_folder != folder_name:
                await self._select_folder_unlocked(folder_name)

            # Get UIDs using UID SEARCH
            if since_uid:
                search_criteria = f"UID {int(since_uid) + 1}:*"
            else:
                search_criteria = "ALL"

            search_response = await self._client.uid_search(search_criteria)

        if search_response.result != "OK":
            logger.warning("UID SEARCH failed", response=search_response.lines)
            return []

        # Parse UIDs from search result
        uids = []
        for line in search_response.lines:
            if isinstance(line, bytes):
                line = line.decode("utf-8", errors="replace")
            # UID SEARCH response contains UIDs directly
            parts = line.replace("SEARCH", "").strip().split()
            for part in parts:
                if part.isdigit():
                    uids.append(part)

        if not uids:
            logger.info("No messages found in folder", folder=folder_name)
            return []

        # Apply limit (get most recent)
        if limit and len(uids) > limit:
            uids = uids[-limit:]

        logger.info("Found UIDs in folder", folder=folder_name, count=len(uids), sample=uids[:5])

        # Create basic envelopes with just UIDs - full data fetched during sync
        messages = []
        for uid in uids:
            messages.append(MessageEnvelope(
                uid=uid,
                message_id=None,
                subject=None,
                from_address=None,
                to_addresses=[],
                cc_addresses=[],
                date=None,
                flags=[],
                size=0,
            ))

        return messages

    def _parse_envelope(self, data: dict) -> MessageEnvelope | None:
        """Parse a FETCH response into a MessageEnvelope."""
        raw = data.get("raw", "")

        # Extract UID
        uid_match = re.search(r"UID\s+(\d+)", raw)
        if not uid_match:
            return None
        uid = uid_match.group(1)

        # Extract FLAGS
        flags = []
        flags_match = re.search(r"FLAGS\s+\(([^)]*)\)", raw)
        if flags_match:
            flags = flags_match.group(1).split()

        # Extract SIZE
        size = 0
        size_match = re.search(r"RFC822\.SIZE\s+(\d+)", raw)
        if size_match:
            size = int(size_match.group(1))

        # Extract ENVELOPE (simplified parsing)
        subject = None
        from_address = None
        to_addresses = []
        cc_addresses = []
        date = None
        message_id = None
        in_reply_to = None

        # Try to extract subject from envelope
        subject_match = re.search(r'ENVELOPE\s+\([^"]*"([^"]*)"', raw)
        if subject_match:
            subject = subject_match.group(1)
            # Decode if needed (basic MIME decoding)
            if subject and "=?" in subject:
                try:
                    from email.header import decode_header
                    decoded = decode_header(subject)
                    subject = "".join(
                        part.decode(enc or "utf-8") if isinstance(part, bytes) else part
                        for part, enc in decoded
                    )
                except Exception:
                    pass

        return MessageEnvelope(
            uid=uid,
            message_id=message_id,
            subject=subject,
            from_address=from_address,
            to_addresses=to_addresses,
            cc_addresses=cc_addresses,
            date=date,
            flags=flags,
            size=size,
            in_reply_to=in_reply_to,
        )

    async def fetch_message(self, folder_name: str, uid: str) -> bytes:
        """Fetch full message content."""
        if not self._client:
            raise ConnectionError("Not connected")

        async with self._lock:
            if self._current_folder != folder_name:
                await self._select_folder_unlocked(folder_name)

            # Use UID FETCH to get the message by UID
            response = await self._client.uid("FETCH", uid, "(RFC822)")

        if response.result != "OK":
            raise MessageNotFoundError(f"Message not found: {uid}")

        # Extract message body from response
        # aioimaplib returns message bodies as bytes or bytearray in the lines array
        for line in response.lines:
            if isinstance(line, (bytes, bytearray)):
                # Convert bytearray to bytes for consistent return type
                line_bytes = bytes(line) if isinstance(line, bytearray) else line
                # Check if this is the message body (contains RFC822 headers)
                if b"From:" in line_bytes or b"Date:" in line_bytes or b"Subject:" in line_bytes:
                    return line_bytes
                # Or if it's a large chunk that's not a status line
                if len(line_bytes) > 200:
                    return line_bytes

        raise MessageNotFoundError(f"Message body not found: {uid}")

    async def fetch_messages_batch(
        self,
        folder_name: str,
        uids: list[str],
    ) -> dict[str, bytes]:
        """Fetch multiple messages."""
        if not self._client:
            raise ConnectionError("Not connected")

        async with self._lock:
            if self._current_folder != folder_name:
                await self._select_folder_unlocked(folder_name)

            uid_set = ",".join(uids)
            try:
                response = await self._client.uid("FETCH", uid_set, "(RFC822)")
            except TypeError as e:
                logger.error("FETCH failed", error=str(e), uid_set=uid_set, folder=folder_name)
                raise

        results = {}
        current_uid = None

        for line in response.lines:
            # Convert bytes-like to str for metadata parsing
            if isinstance(line, (bytes, bytearray, memoryview)):
                line_str = bytes(line).decode("utf-8", errors="replace")
                is_binary = True
            else:
                line_str = str(line)
                is_binary = False

            if "FETCH" in line_str and "UID" in line_str:
                uid_match = re.search(r"UID\s+(\d+)", line_str)
                if uid_match:
                    current_uid = uid_match.group(1)
            elif is_binary and current_uid:
                # This is the message body
                results[current_uid] = bytes(line) if not isinstance(line, bytes) else line
                current_uid = None

        logger.debug("Fetched messages batch", requested=len(uids), received=len(results))
        return results

    async def move_message(
        self,
        uid: str,
        from_folder: str,
        to_folder: str,
    ) -> str | None:
        """Move a message to another folder."""
        if not self._client:
            raise ConnectionError("Not connected")

        async with self._lock:
            if self._current_folder != from_folder:
                await self._select_folder_unlocked(from_folder)

            # Check for MOVE capability
            if "MOVE" in self._capabilities:
                response = await self._client.uid("MOVE", uid, to_folder)
            else:
                # Fallback: COPY + DELETE
                response = await self._client.uid("COPY", uid, to_folder)
                if response.result == "OK":
                    await self._client.uid("STORE", uid, "+FLAGS", "(\\Deleted)")
                    await self._client.expunge()

            if response.result != "OK":
                raise Exception(f"Move failed: {response.lines}")

        # Try to get new UID from COPYUID response
        for line in response.lines:
            if isinstance(line, str) and "COPYUID" in line.upper():
                match = re.search(r"COPYUID\s+\d+\s+\d+\s+(\d+)", line)
                if match:
                    return match.group(1)

        return None

    async def copy_message(
        self,
        uid: str,
        from_folder: str,
        to_folder: str,
    ) -> str | None:
        """Copy a message to another folder."""
        if not self._client:
            raise ConnectionError("Not connected")

        async with self._lock:
            if self._current_folder != from_folder:
                await self._select_folder_unlocked(from_folder)

            response = await self._client.uid("COPY", uid, to_folder)
            if response.result != "OK":
                raise Exception(f"Copy failed: {response.lines}")

        # Try to get new UID
        for line in response.lines:
            if isinstance(line, str) and "COPYUID" in line.upper():
                match = re.search(r"COPYUID\s+\d+\s+\d+\s+(\d+)", line)
                if match:
                    return match.group(1)

        return None

    async def delete_message(self, folder_name: str, uid: str) -> None:
        """Delete a message."""
        if not self._client:
            raise ConnectionError("Not connected")

        async with self._lock:
            if self._current_folder != folder_name:
                await self._select_folder_unlocked(folder_name)

            # Mark as deleted
            await self._client.uid("STORE", uid, "+FLAGS", "(\\Deleted)")
            # Expunge
            await self._client.expunge()

    async def set_flags(
        self,
        folder_name: str,
        uid: str,
        flags: list[str],
        add: bool = True,
    ) -> None:
        """Set or remove flags on a message."""
        if not self._client:
            raise ConnectionError("Not connected")

        async with self._lock:
            if self._current_folder != folder_name:
                await self._select_folder_unlocked(folder_name)

            flag_str = "(" + " ".join(flags) + ")"
            mode = "+FLAGS" if add else "-FLAGS"

            await self._client.uid("STORE", uid, mode, flag_str)

    async def mark_read(self, folder_name: str, uid: str) -> None:
        """Mark a message as read."""
        await self.set_flags(folder_name, uid, ["\\Seen"], add=True)

    async def mark_unread(self, folder_name: str, uid: str) -> None:
        """Mark a message as unread."""
        await self.set_flags(folder_name, uid, ["\\Seen"], add=False)

    async def mark_flagged(self, folder_name: str, uid: str, flagged: bool = True) -> None:
        """Set or remove flagged status."""
        await self.set_flags(folder_name, uid, ["\\Flagged"], add=flagged)

    # ==================== Send Operations ====================

    async def send_message(self, raw_message: bytes) -> None:
        """Send a message via SMTP."""
        smtp_host = self.config.smtp_host or self.config.host
        smtp_port = self.config.smtp_port

        try:
            # Get credentials from keychain
            from picomail.platform.keychain import get_password
            password = get_password(self.account.id, "smtp")
            if not password:
                password = get_password(self.account.id, "imap")

            # Create SMTP connection
            context = ssl.create_default_context()

            if self.config.smtp_use_tls:
                server = smtplib.SMTP(smtp_host, smtp_port)
                server.starttls(context=context)
            else:
                server = smtplib.SMTP_SSL(smtp_host, smtp_port, context=context)

            server.login(self.config.username, password)

            # Parse message to get sender and recipients
            import email
            msg = email.message_from_bytes(raw_message)
            sender = msg["From"]
            recipients = []
            for header in ["To", "Cc", "Bcc"]:
                if msg[header]:
                    recipients.extend(msg[header].split(","))

            server.sendmail(sender, recipients, raw_message)
            server.quit()

            logger.info("Message sent successfully")

        except Exception as e:
            logger.error("Failed to send message", error=str(e))
            raise SendError(f"Failed to send: {e}") from e

    async def save_draft(self, raw_message: bytes) -> str:
        """Save a message as draft."""
        if not self._client:
            raise ConnectionError("Not connected")

        # Find drafts folder (list_folders acquires its own lock)
        folders = await self.list_folders()
        draft_folder = None
        for f in folders:
            name_lower = f.name.lower()
            if "draft" in name_lower or "\\drafts" in [fl.lower() for fl in f.flags]:
                draft_folder = f.name
                break

        if not draft_folder:
            draft_folder = "Drafts"

        # Append to drafts
        async with self._lock:
            response = await self._client.append(
                draft_folder,
                raw_message,
                flags="(\\Draft)",
            )

            if response.result != "OK":
                raise Exception(f"Failed to save draft: {response.lines}")

        # Try to get UID
        for line in response.lines:
            if isinstance(line, str) and "APPENDUID" in line.upper():
                match = re.search(r"APPENDUID\s+\d+\s+(\d+)", line)
                if match:
                    return match.group(1)

        return "0"

    # ==================== IDLE ====================

    async def idle_start(self, folder_name: str) -> None:
        """Start IDLE mode."""
        if not self._client:
            raise ConnectionError("Not connected")

        if "IDLE" not in self._capabilities:
            logger.warning("Server does not support IDLE")
            return

        async with self._lock:
            if self._current_folder != folder_name:
                await self._select_folder_unlocked(folder_name)

            await self._client.idle_start()
            self._idle_event.clear()
            logger.debug("IDLE started", folder=folder_name)

    async def idle_stop(self) -> None:
        """Stop IDLE mode."""
        if self._client and hasattr(self._client, "idle_done"):
            async with self._lock:
                try:
                    await self._client.idle_done()
                except Exception:
                    pass
        self._idle_event.set()
        logger.debug("IDLE stopped")

    async def idle_wait(self, timeout: float = 29 * 60) -> list[SyncEvent]:
        """Wait for IDLE events."""
        if not self._client:
            raise ConnectionError("Not connected")

        events = []

        try:
            # Wait for server response or timeout
            response = await asyncio.wait_for(
                self._client.wait_server_push(),
                timeout=timeout,
            )

            for line in response:
                if isinstance(line, bytes):
                    line = line.decode("utf-8", errors="replace")

                line_upper = line.upper()

                if "EXISTS" in line_upper:
                    # New message
                    events.append(
                        SyncEvent(
                            event_type=SyncEventType.NEW_MESSAGE,
                            account_id=self.account.id,
                            folder_id=self._current_folder,
                        )
                    )
                elif "EXPUNGE" in line_upper:
                    # Message deleted
                    events.append(
                        SyncEvent(
                            event_type=SyncEventType.MESSAGE_DELETED,
                            account_id=self.account.id,
                            folder_id=self._current_folder,
                        )
                    )
                elif "FETCH" in line_upper and "FLAGS" in line_upper:
                    # Flags changed
                    events.append(
                        SyncEvent(
                            event_type=SyncEventType.FLAGS_CHANGED,
                            account_id=self.account.id,
                            folder_id=self._current_folder,
                        )
                    )

        except asyncio.TimeoutError:
            # Normal timeout, no events
            pass
        except Exception as e:
            events.append(
                SyncEvent(
                    event_type=SyncEventType.SYNC_ERROR,
                    account_id=self.account.id,
                    error=str(e),
                )
            )

        return events
