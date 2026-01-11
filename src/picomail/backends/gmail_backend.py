"""Gmail API backend implementation with OAuth2."""

from __future__ import annotations

import asyncio
import base64
import json
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, AsyncIterator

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

# Gmail label to folder type mapping
GMAIL_LABEL_MAP = {
    "INBOX": "inbox",
    "SENT": "sent",
    "DRAFT": "drafts",
    "TRASH": "trash",
    "SPAM": "spam",
    "STARRED": "starred",
    "IMPORTANT": "important",
}

# Gmail OAuth2 scopes
GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.modify",
]


class GmailBackend(AbstractBackend):
    """Gmail API backend using OAuth2.

    Uses the Gmail API for better integration than IMAP:
    - Labels instead of folders
    - Push notifications via Pub/Sub
    - Better performance for large mailboxes
    """

    def __init__(self, account: Account) -> None:
        super().__init__(account)
        self._service = None
        self._credentials = None
        self._history_id = None

    @property
    def config(self):
        """Get Gmail configuration."""
        return self.account.gmail_config

    async def connect(self) -> None:
        """Initialize the Gmail API client."""
        if self._connected:
            return

        try:
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build

            # Get OAuth credentials from keychain
            from picomail.platform.keychain import CredentialManager
            creds = CredentialManager(self.account.id)
            access_token, refresh_token = creds.get_oauth()

            if not access_token:
                raise AuthenticationError("No OAuth credentials found. Please re-authenticate.")

            # Create credentials object
            self._credentials = Credentials(
                token=access_token,
                refresh_token=refresh_token,
                token_uri="https://oauth2.googleapis.com/token",
                client_id=self.config.client_id,
                client_secret=self.config.client_secret,
            )

            # Build Gmail service
            self._service = build("gmail", "v1", credentials=self._credentials)
            self._connected = True

            logger.info("Connected to Gmail API", email=self.account.email)

        except ImportError as e:
            raise ConnectionError(f"Google API libraries not installed: {e}")
        except Exception as e:
            logger.error("Failed to connect to Gmail API", error=str(e))
            raise ConnectionError(f"Failed to connect: {e}") from e

    async def disconnect(self) -> None:
        """Close Gmail API connection."""
        self._service = None
        self._credentials = None
        self._connected = False
        logger.info("Disconnected from Gmail API")

    async def authenticate(
        self,
        password: str | None = None,
        oauth_token: str | None = None,
    ) -> None:
        """Authenticate with Gmail (handled during connect for OAuth)."""
        if not self._connected:
            await self.connect()

        # Verify authentication by fetching profile
        try:
            profile = await self._run_api(
                self._service.users().getProfile(userId="me")
            )
            logger.info(
                "Gmail authenticated",
                email=profile.get("emailAddress"),
                messages=profile.get("messagesTotal"),
            )
        except Exception as e:
            raise AuthenticationError(f"Gmail authentication failed: {e}")

    async def _run_api(self, request):
        """Run a Gmail API request asynchronously."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, request.execute)

    # ==================== Folder/Label Operations ====================

    async def list_folders(self) -> list[FolderInfo]:
        """List all Gmail labels."""
        if not self._service:
            raise ConnectionError("Not connected")

        response = await self._run_api(
            self._service.users().labels().list(userId="me")
        )

        folders = []
        for label in response.get("labels", []):
            label_id = label["id"]
            label_name = label["name"]

            # Map system labels
            folder_type = GMAIL_LABEL_MAP.get(label_id, "custom")

            # Get label details for counts
            try:
                details = await self._run_api(
                    self._service.users().labels().get(userId="me", id=label_id)
                )
                message_count = details.get("messagesTotal", 0)
                unseen_count = details.get("messagesUnread", 0)
            except Exception:
                message_count = 0
                unseen_count = 0

            folders.append(
                FolderInfo(
                    name=label_name,
                    remote_name=label_id,
                    delimiter="/",
                    flags=[],
                    is_selectable=True,
                    message_count=message_count,
                    unseen_count=unseen_count,
                )
            )

        logger.debug("Listed Gmail labels", count=len(folders))
        return folders

    async def select_folder(self, folder_name: str) -> FolderInfo:
        """Select a Gmail label."""
        if not self._service:
            raise ConnectionError("Not connected")

        try:
            details = await self._run_api(
                self._service.users().labels().get(userId="me", id=folder_name)
            )

            return FolderInfo(
                name=details.get("name", folder_name),
                remote_name=folder_name,
                delimiter="/",
                flags=[],
                is_selectable=True,
                message_count=details.get("messagesTotal", 0),
                unseen_count=details.get("messagesUnread", 0),
            )
        except Exception as e:
            raise FolderNotFoundError(f"Label not found: {folder_name}")

    async def create_folder(self, folder_name: str) -> None:
        """Create a new Gmail label."""
        if not self._service:
            raise ConnectionError("Not connected")

        await self._run_api(
            self._service.users().labels().create(
                userId="me",
                body={"name": folder_name, "labelListVisibility": "labelShow"},
            )
        )

    async def delete_folder(self, folder_name: str) -> None:
        """Delete a Gmail label."""
        if not self._service:
            raise ConnectionError("Not connected")

        await self._run_api(
            self._service.users().labels().delete(userId="me", id=folder_name)
        )

    # ==================== Message Operations ====================

    async def fetch_message_list(
        self,
        folder_name: str,
        since_uid: str | None = None,
        limit: int | None = None,
    ) -> list[MessageEnvelope]:
        """Fetch message list from a Gmail label."""
        if not self._service:
            raise ConnectionError("Not connected")

        query = f"in:{folder_name}" if folder_name != "INBOX" else "in:inbox"
        max_results = limit or 100

        response = await self._run_api(
            self._service.users().messages().list(
                userId="me",
                q=query,
                maxResults=max_results,
            )
        )

        messages = []
        for msg in response.get("messages", []):
            # Fetch message metadata
            details = await self._run_api(
                self._service.users().messages().get(
                    userId="me",
                    id=msg["id"],
                    format="metadata",
                    metadataHeaders=["From", "To", "Cc", "Subject", "Date", "Message-ID"],
                )
            )

            envelope = self._parse_message_metadata(details)
            if envelope:
                messages.append(envelope)

        logger.debug("Fetched Gmail messages", label=folder_name, count=len(messages))
        return messages

    def _parse_message_metadata(self, msg: dict) -> MessageEnvelope | None:
        """Parse Gmail message metadata into envelope."""
        msg_id = msg.get("id")
        if not msg_id:
            return None

        headers = {h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])}

        # Parse date
        date = None
        date_str = headers.get("Date")
        if date_str:
            try:
                date = parsedate_to_datetime(date_str)
            except Exception:
                pass

        # Parse flags from Gmail labels
        labels = msg.get("labelIds", [])
        flags = []
        if "UNREAD" not in labels:
            flags.append("\\Seen")
        if "STARRED" in labels:
            flags.append("\\Flagged")

        return MessageEnvelope(
            uid=msg_id,
            message_id=headers.get("Message-ID", "").strip("<>"),
            subject=headers.get("Subject"),
            from_address=headers.get("From"),
            to_addresses=[headers.get("To", "")],
            cc_addresses=[headers.get("Cc", "")] if headers.get("Cc") else [],
            date=date,
            flags=flags,
            size=msg.get("sizeEstimate", 0),
            in_reply_to=headers.get("In-Reply-To", "").strip("<>") or None,
        )

    async def fetch_message(self, folder_name: str, uid: str) -> bytes:
        """Fetch full message content."""
        if not self._service:
            raise ConnectionError("Not connected")

        try:
            response = await self._run_api(
                self._service.users().messages().get(
                    userId="me",
                    id=uid,
                    format="raw",
                )
            )

            raw = response.get("raw", "")
            return base64.urlsafe_b64decode(raw)

        except Exception as e:
            raise MessageNotFoundError(f"Message not found: {uid}")

    async def fetch_messages_batch(
        self,
        folder_name: str,
        uids: list[str],
    ) -> dict[str, bytes]:
        """Fetch multiple messages."""
        results = {}
        for uid in uids:
            try:
                raw = await self.fetch_message(folder_name, uid)
                results[uid] = raw
            except Exception:
                continue
        return results

    async def move_message(
        self,
        uid: str,
        from_folder: str,
        to_folder: str,
    ) -> str | None:
        """Move a message to a different label."""
        if not self._service:
            raise ConnectionError("Not connected")

        await self._run_api(
            self._service.users().messages().modify(
                userId="me",
                id=uid,
                body={
                    "addLabelIds": [to_folder],
                    "removeLabelIds": [from_folder],
                },
            )
        )
        return uid

    async def archive_message(self, uid: str, from_folder: str) -> None:
        """Archive a message by removing the INBOX label.

        In Gmail, archiving just means removing from inbox.
        The message remains in All Mail automatically.
        """
        if not self._service:
            raise ConnectionError("Not connected")

        await self._run_api(
            self._service.users().messages().modify(
                userId="me",
                id=uid,
                body={
                    "removeLabelIds": [from_folder],
                },
            )
        )

    async def copy_message(
        self,
        uid: str,
        from_folder: str,
        to_folder: str,
    ) -> str | None:
        """Copy a message to a different label (add label)."""
        if not self._service:
            raise ConnectionError("Not connected")

        await self._run_api(
            self._service.users().messages().modify(
                userId="me",
                id=uid,
                body={"addLabelIds": [to_folder]},
            )
        )
        return uid

    async def delete_message(self, folder_name: str, uid: str) -> None:
        """Delete a message (move to Trash)."""
        if not self._service:
            raise ConnectionError("Not connected")

        await self._run_api(
            self._service.users().messages().trash(userId="me", id=uid)
        )

    async def set_flags(
        self,
        folder_name: str,
        uid: str,
        flags: list[str],
        add: bool = True,
    ) -> None:
        """Set or remove flags on a message."""
        if not self._service:
            raise ConnectionError("Not connected")

        add_labels = []
        remove_labels = []

        for flag in flags:
            if flag == "\\Seen":
                if add:
                    remove_labels.append("UNREAD")
                else:
                    add_labels.append("UNREAD")
            elif flag == "\\Flagged":
                if add:
                    add_labels.append("STARRED")
                else:
                    remove_labels.append("STARRED")

        body = {}
        if add_labels:
            body["addLabelIds"] = add_labels
        if remove_labels:
            body["removeLabelIds"] = remove_labels

        if body:
            await self._run_api(
                self._service.users().messages().modify(
                    userId="me",
                    id=uid,
                    body=body,
                )
            )

    async def mark_read(self, folder_name: str, uid: str) -> None:
        """Mark a message as read."""
        await self.set_flags(folder_name, uid, ["\\Seen"], add=True)

    async def mark_unread(self, folder_name: str, uid: str) -> None:
        """Mark a message as unread."""
        await self.set_flags(folder_name, uid, ["\\Seen"], add=False)

    async def mark_flagged(self, folder_name: str, uid: str, flagged: bool = True) -> None:
        """Set or remove starred status."""
        await self.set_flags(folder_name, uid, ["\\Flagged"], add=flagged)

    # ==================== Send Operations ====================

    async def send_message(self, raw_message: bytes) -> None:
        """Send a message via Gmail API."""
        if not self._service:
            raise ConnectionError("Not connected")

        try:
            encoded = base64.urlsafe_b64encode(raw_message).decode("utf-8")
            await self._run_api(
                self._service.users().messages().send(
                    userId="me",
                    body={"raw": encoded},
                )
            )
            logger.info("Message sent via Gmail API")
        except Exception as e:
            logger.error("Failed to send via Gmail", error=str(e))
            raise SendError(f"Failed to send: {e}") from e

    async def save_draft(self, raw_message: bytes) -> str:
        """Save a message as draft."""
        if not self._service:
            raise ConnectionError("Not connected")

        encoded = base64.urlsafe_b64encode(raw_message).decode("utf-8")
        response = await self._run_api(
            self._service.users().drafts().create(
                userId="me",
                body={"message": {"raw": encoded}},
            )
        )
        return response.get("id", "")

    # ==================== IDLE/Push (not supported via API) ====================

    async def idle_start(self, folder_name: str) -> None:
        """Gmail doesn't support IDLE - use watch instead."""
        logger.debug("Gmail IDLE not supported, use watch() for push")

    async def idle_stop(self) -> None:
        """Stop IDLE (no-op for Gmail)."""
        pass

    async def idle_wait(self, timeout: float = 29 * 60) -> list[SyncEvent]:
        """Wait for events (not supported, returns empty)."""
        # Gmail uses Pub/Sub for push notifications, not IDLE
        await asyncio.sleep(timeout)
        return []

    # ==================== Gmail-specific ====================

    async def watch(self, topic_name: str) -> dict:
        """Set up push notifications via Cloud Pub/Sub.

        Args:
            topic_name: Pub/Sub topic name (projects/{project}/topics/{topic})

        Returns:
            Watch response with historyId and expiration
        """
        if not self._service:
            raise ConnectionError("Not connected")

        response = await self._run_api(
            self._service.users().watch(
                userId="me",
                body={
                    "topicName": topic_name,
                    "labelIds": ["INBOX"],
                },
            )
        )

        self._history_id = response.get("historyId")
        return response

    async def stop_watch(self) -> None:
        """Stop push notifications."""
        if not self._service:
            return

        await self._run_api(
            self._service.users().stop(userId="me")
        )

    async def get_history(self, start_history_id: str) -> list[SyncEvent]:
        """Get history of changes since a history ID.

        Args:
            start_history_id: History ID to start from

        Returns:
            List of sync events
        """
        if not self._service:
            raise ConnectionError("Not connected")

        events = []

        try:
            response = await self._run_api(
                self._service.users().history().list(
                    userId="me",
                    startHistoryId=start_history_id,
                )
            )

            for history in response.get("history", []):
                # Messages added
                for msg in history.get("messagesAdded", []):
                    events.append(
                        SyncEvent(
                            event_type=SyncEventType.NEW_MESSAGE,
                            account_id=self.account.id,
                            remote_uid=msg["message"]["id"],
                        )
                    )

                # Messages deleted
                for msg in history.get("messagesDeleted", []):
                    events.append(
                        SyncEvent(
                            event_type=SyncEventType.MESSAGE_DELETED,
                            account_id=self.account.id,
                            remote_uid=msg["message"]["id"],
                        )
                    )

                # Labels changed (flags)
                for msg in history.get("labelsAdded", []) + history.get("labelsRemoved", []):
                    events.append(
                        SyncEvent(
                            event_type=SyncEventType.FLAGS_CHANGED,
                            account_id=self.account.id,
                            remote_uid=msg["message"]["id"],
                        )
                    )

        except Exception as e:
            logger.warning("Failed to get Gmail history", error=str(e))

        return events


class GmailOAuthFlow:
    """Helper class for Gmail OAuth2 authentication flow."""

    # Default OAuth settings for installed apps
    DEFAULT_CLIENT_ID = ""  # Users must provide their own
    DEFAULT_CLIENT_SECRET = ""

    def __init__(
        self,
        client_id: str | None = None,
        client_secret: str | None = None,
    ) -> None:
        self.client_id = client_id or self.DEFAULT_CLIENT_ID
        self.client_secret = client_secret or self.DEFAULT_CLIENT_SECRET

    def get_authorization_url(self, redirect_uri: str = "urn:ietf:wg:oauth:2.0:oob") -> str:
        """Get the OAuth authorization URL.

        Args:
            redirect_uri: Redirect URI (default: out-of-band for desktop apps)

        Returns:
            Authorization URL to open in browser
        """
        from urllib.parse import urlencode

        params = {
            "client_id": self.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(GMAIL_SCOPES),
            "access_type": "offline",
            "prompt": "consent",
        }

        return f"https://accounts.google.com/o/oauth2/auth?{urlencode(params)}"

    async def exchange_code(
        self,
        code: str,
        redirect_uri: str = "urn:ietf:wg:oauth:2.0:oob",
    ) -> tuple[str, str]:
        """Exchange authorization code for tokens.

        Args:
            code: Authorization code from user
            redirect_uri: Same redirect URI used in authorization

        Returns:
            Tuple of (access_token, refresh_token)
        """
        import aiohttp

        async with aiohttp.ClientSession() as session:
            async with session.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
            ) as response:
                data = await response.json()

                if "error" in data:
                    raise AuthenticationError(f"OAuth error: {data['error_description']}")

                return data["access_token"], data.get("refresh_token", "")

    async def refresh_access_token(self, refresh_token: str) -> str:
        """Refresh an access token.

        Args:
            refresh_token: Refresh token

        Returns:
            New access token
        """
        import aiohttp

        async with aiohttp.ClientSession() as session:
            async with session.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
            ) as response:
                data = await response.json()

                if "error" in data:
                    raise AuthenticationError(f"OAuth refresh error: {data['error_description']}")

                return data["access_token"]
