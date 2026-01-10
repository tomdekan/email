"""Maildir storage implementation for PicoMail.

Stores email messages using the standard Maildir format, allowing
messages to be accessed by other email tools and easily backed up.
"""

from __future__ import annotations

import email
import email.policy
import mailbox
import os
import socket
import time
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import TYPE_CHECKING

import structlog

if TYPE_CHECKING:
    from picomail.core.models import Message

logger = structlog.get_logger()


class MaildirStorage:
    """Maildir-based storage for email messages.

    Provides atomic message storage using the Maildir format:
    - new/: Contains newly delivered messages
    - cur/: Contains messages that have been seen
    - tmp/: Temporary files during message delivery

    Message flags are encoded in the filename using the standard
    Maildir++ format: filename:2,FLAGS where FLAGS can include:
    - S: Seen (read)
    - R: Replied
    - F: Flagged
    - T: Trashed
    - D: Draft
    """

    # Maildir flag characters
    FLAG_SEEN = "S"
    FLAG_REPLIED = "R"
    FLAG_FLAGGED = "F"
    FLAG_TRASHED = "T"
    FLAG_DRAFT = "D"

    def __init__(self, base_path: Path) -> None:
        """Initialize Maildir storage.

        Args:
            base_path: Base directory for all mail storage
        """
        self.base_path = base_path
        self._hostname = socket.gethostname()
        self._pid = os.getpid()
        self._counter = 0

    def get_account_path(self, account_id: str) -> Path:
        """Get the Maildir path for an account."""
        return self.base_path / account_id

    def get_folder_path(self, account_id: str, folder_name: str) -> Path:
        """Get the Maildir path for a folder."""
        # Sanitize folder name for filesystem
        safe_name = folder_name.replace("/", ".").replace("\\", ".")
        return self.get_account_path(account_id) / safe_name

    def ensure_folder_exists(self, account_id: str, folder_name: str) -> Path:
        """Ensure a Maildir folder exists, creating if necessary.

        Args:
            account_id: Account identifier
            folder_name: Folder name

        Returns:
            Path to the folder
        """
        folder_path = self.get_folder_path(account_id, folder_name)

        # Create Maildir structure
        for subdir in ("cur", "new", "tmp"):
            (folder_path / subdir).mkdir(parents=True, exist_ok=True)

        return folder_path

    def generate_unique_name(self) -> str:
        """Generate a unique filename for a new message.

        Uses the standard Maildir naming convention:
        timestamp.pid_counter.hostname
        """
        self._counter += 1
        timestamp = time.time()
        return f"{timestamp:.6f}.{self._pid}_{self._counter}.{self._hostname}"

    def flags_to_string(
        self,
        is_read: bool = False,
        is_flagged: bool = False,
        is_answered: bool = False,
        is_draft: bool = False,
    ) -> str:
        """Convert message flags to Maildir flag string."""
        flags = []
        if is_draft:
            flags.append(self.FLAG_DRAFT)
        if is_flagged:
            flags.append(self.FLAG_FLAGGED)
        if is_answered:
            flags.append(self.FLAG_REPLIED)
        if is_read:
            flags.append(self.FLAG_SEEN)
        return "".join(sorted(flags))

    def string_to_flags(self, flag_str: str) -> dict[str, bool]:
        """Convert Maildir flag string to flag dict."""
        return {
            "is_read": self.FLAG_SEEN in flag_str,
            "is_flagged": self.FLAG_FLAGGED in flag_str,
            "is_answered": self.FLAG_REPLIED in flag_str,
            "is_draft": self.FLAG_DRAFT in flag_str,
        }

    def store_message(
        self,
        account_id: str,
        folder_name: str,
        raw_message: bytes,
        is_read: bool = False,
        is_flagged: bool = False,
        is_answered: bool = False,
        is_draft: bool = False,
    ) -> str:
        """Store a message in Maildir.

        Uses atomic write: write to tmp/, then move to new/ or cur/.

        Args:
            account_id: Account identifier
            folder_name: Folder name
            raw_message: Raw message bytes (RFC 2822 format)
            is_read: Whether message is read
            is_flagged: Whether message is flagged
            is_answered: Whether message has been replied to
            is_draft: Whether message is a draft

        Returns:
            Relative path to stored message (for database storage)
        """
        folder_path = self.ensure_folder_exists(account_id, folder_name)

        # Generate unique filename
        base_name = self.generate_unique_name()
        flags = self.flags_to_string(is_read, is_flagged, is_answered, is_draft)

        # Determine destination (cur/ for read messages, new/ for unread)
        if is_read:
            dest_dir = "cur"
            filename = f"{base_name}:2,{flags}"
        else:
            dest_dir = "new"
            filename = base_name

        # Write atomically: tmp -> dest
        tmp_path = folder_path / "tmp" / base_name
        dest_path = folder_path / dest_dir / filename

        try:
            # Write to tmp
            tmp_path.write_bytes(raw_message)

            # Move to destination
            tmp_path.rename(dest_path)

            # Return relative path from base
            relative_path = dest_path.relative_to(self.base_path)
            logger.debug(
                "Stored message",
                account_id=account_id,
                folder=folder_name,
                path=str(relative_path),
            )
            return str(relative_path)

        except Exception as e:
            # Clean up tmp file if it exists
            if tmp_path.exists():
                tmp_path.unlink()
            logger.error(
                "Failed to store message",
                account_id=account_id,
                folder=folder_name,
                error=str(e),
            )
            raise

    def read_message(self, relative_path: str) -> bytes | None:
        """Read a message from Maildir.

        Args:
            relative_path: Relative path as returned by store_message

        Returns:
            Raw message bytes, or None if not found
        """
        full_path = self.base_path / relative_path

        if not full_path.exists():
            # Try alternate location (new <-> cur) since file may have been moved
            alt_path = self._find_alternate_path(relative_path)
            if alt_path:
                full_path = self.base_path / alt_path
            else:
                logger.warning("Message not found", path=relative_path)
                return None

        return full_path.read_bytes()

    def _find_alternate_path(self, relative_path: str) -> str | None:
        """Try to find message in alternate location (new <-> cur).

        When messages are marked read, they move from new/ to cur/.
        This handles stale paths in the database.
        """
        path = Path(relative_path)
        parts = list(path.parts)

        # Find and swap new <-> cur
        for i, part in enumerate(parts):
            if part == "new":
                parts[i] = "cur"
                break
            elif part == "cur":
                parts[i] = "new"
                break
        else:
            return None

        # The filename might have flags appended in cur/
        alt_base = self.base_path / Path(*parts)

        # First try exact match
        if alt_base.exists():
            return str(Path(*parts))

        # Try with flag suffix pattern (filename:2,S etc)
        parent = alt_base.parent
        base_name = alt_base.name.split(":")[0]  # Remove any existing flags

        if parent.exists():
            for f in parent.iterdir():
                if f.name.startswith(base_name):
                    return str(f.relative_to(self.base_path))

        return None

    def parse_message(self, relative_path: str) -> EmailMessage | None:
        """Read and parse a message.

        Args:
            relative_path: Relative path to message

        Returns:
            Parsed EmailMessage, or None if not found
        """
        raw = self.read_message(relative_path)
        if raw is None:
            return None

        return email.message_from_bytes(raw, policy=email.policy.default)

    def delete_message(self, relative_path: str) -> bool:
        """Delete a message from Maildir.

        Args:
            relative_path: Relative path to message

        Returns:
            True if deleted, False if not found
        """
        full_path = self.base_path / relative_path

        if not full_path.exists():
            return False

        full_path.unlink()
        logger.debug("Deleted message", path=relative_path)
        return True

    def update_flags(
        self,
        relative_path: str,
        is_read: bool | None = None,
        is_flagged: bool | None = None,
        is_answered: bool | None = None,
        is_draft: bool | None = None,
    ) -> str | None:
        """Update message flags by renaming the file.

        Args:
            relative_path: Current relative path
            is_read: New read state (None to keep current)
            is_flagged: New flagged state
            is_answered: New answered state
            is_draft: New draft state

        Returns:
            New relative path, or None if message not found
        """
        full_path = self.base_path / relative_path

        if not full_path.exists():
            return None

        # Parse current flags from filename
        filename = full_path.name
        if ":2," in filename:
            base_name, current_flags = filename.rsplit(":2,", 1)
            current = self.string_to_flags(current_flags)
        else:
            base_name = filename
            current = {"is_read": False, "is_flagged": False, "is_answered": False, "is_draft": False}

        # Update flags
        if is_read is not None:
            current["is_read"] = is_read
        if is_flagged is not None:
            current["is_flagged"] = is_flagged
        if is_answered is not None:
            current["is_answered"] = is_answered
        if is_draft is not None:
            current["is_draft"] = is_draft

        # Build new filename
        new_flags = self.flags_to_string(**current)

        # Determine new directory
        if current["is_read"]:
            new_dir = full_path.parent.parent / "cur"
        else:
            new_dir = full_path.parent.parent / "new"

        new_filename = f"{base_name}:2,{new_flags}" if new_flags else base_name
        new_path = new_dir / new_filename

        # Rename
        full_path.rename(new_path)

        return str(new_path.relative_to(self.base_path))

    def move_message(
        self,
        relative_path: str,
        account_id: str,
        new_folder_name: str,
    ) -> str | None:
        """Move a message to a different folder.

        Args:
            relative_path: Current relative path
            account_id: Account identifier
            new_folder_name: Destination folder name

        Returns:
            New relative path, or None if message not found
        """
        full_path = self.base_path / relative_path

        if not full_path.exists():
            return None

        # Ensure destination folder exists
        new_folder_path = self.ensure_folder_exists(account_id, new_folder_name)

        # Determine subdir (cur or new) from current path
        subdir = full_path.parent.name
        filename = full_path.name

        new_path = new_folder_path / subdir / filename

        # Move the file
        full_path.rename(new_path)

        return str(new_path.relative_to(self.base_path))

    def get_folder_maildir(self, account_id: str, folder_name: str) -> mailbox.Maildir:
        """Get a mailbox.Maildir object for a folder.

        Useful for iterating over all messages in a folder.

        Args:
            account_id: Account identifier
            folder_name: Folder name

        Returns:
            Maildir object
        """
        folder_path = self.ensure_folder_exists(account_id, folder_name)
        return mailbox.Maildir(str(folder_path))

    def get_all_messages_in_folder(
        self,
        account_id: str,
        folder_name: str,
    ) -> list[tuple[str, EmailMessage]]:
        """Get all messages in a folder.

        Args:
            account_id: Account identifier
            folder_name: Folder name

        Returns:
            List of (relative_path, parsed_message) tuples
        """
        folder_path = self.get_folder_path(account_id, folder_name)
        results = []

        for subdir in ("cur", "new"):
            subdir_path = folder_path / subdir
            if not subdir_path.exists():
                continue

            for file_path in subdir_path.iterdir():
                if file_path.is_file():
                    try:
                        raw = file_path.read_bytes()
                        msg = email.message_from_bytes(raw, policy=email.policy.default)
                        rel_path = str(file_path.relative_to(self.base_path))
                        results.append((rel_path, msg))
                    except Exception as e:
                        logger.warning(
                            "Failed to parse message",
                            path=str(file_path),
                            error=str(e),
                        )

        return results

    def extract_body_text(self, msg: EmailMessage) -> str:
        """Extract plain text body from a message.

        Args:
            msg: Parsed email message

        Returns:
            Plain text body content
        """
        body_parts = []

        if msg.is_multipart():
            for part in msg.walk():
                content_type = part.get_content_type()
                if content_type == "text/plain":
                    try:
                        body = part.get_content()
                        if isinstance(body, str):
                            body_parts.append(body)
                    except Exception:
                        pass
        else:
            content_type = msg.get_content_type()
            if content_type == "text/plain":
                try:
                    body = msg.get_content()
                    if isinstance(body, str):
                        body_parts.append(body)
                except Exception:
                    pass

        return "\n".join(body_parts)

    def extract_body_html(self, msg: EmailMessage) -> str | None:
        """Extract HTML body from a message.

        Args:
            msg: Parsed email message

        Returns:
            HTML body content, or None if not available
        """
        if msg.is_multipart():
            for part in msg.walk():
                content_type = part.get_content_type()
                if content_type == "text/html":
                    try:
                        body = part.get_content()
                        if isinstance(body, str):
                            return body
                    except Exception:
                        pass
        else:
            if msg.get_content_type() == "text/html":
                try:
                    body = msg.get_content()
                    if isinstance(body, str):
                        return body
                except Exception:
                    pass

        return None

    def get_snippet(self, msg: EmailMessage, max_length: int = 200) -> str:
        """Extract a preview snippet from a message.

        Args:
            msg: Parsed email message
            max_length: Maximum snippet length

        Returns:
            Preview text
        """
        body = self.extract_body_text(msg)
        if not body:
            # Try to extract from HTML if no plain text
            html = self.extract_body_html(msg)
            if html:
                # Very basic HTML stripping
                import re
                body = re.sub(r'<[^>]+>', ' ', html)
                body = re.sub(r'\s+', ' ', body)

        if not body:
            return ""

        # Clean up and truncate
        body = " ".join(body.split())
        if len(body) > max_length:
            body = body[:max_length].rsplit(" ", 1)[0] + "..."

        return body
