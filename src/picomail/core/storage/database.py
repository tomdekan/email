"""SQLite database for PicoMail metadata and full-text search."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog

if TYPE_CHECKING:
    from picomail.core.models import Account, Attachment, Folder, Message, Thread

logger = structlog.get_logger()

# Database schema version - increment when schema changes
SCHEMA_VERSION = 2

SCHEMA_SQL = """
-- Schema version tracking
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY
);

-- Email accounts
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    backend_type TEXT NOT NULL,
    config_json TEXT NOT NULL,
    is_enabled INTEGER DEFAULT 1,
    last_sync TEXT,
    sync_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Folders/Labels
CREATE TABLE IF NOT EXISTS folders (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    remote_name TEXT NOT NULL,
    folder_type TEXT DEFAULT 'custom',
    parent_id TEXT REFERENCES folders(id),
    delimiter TEXT DEFAULT '/',
    unread_count INTEGER DEFAULT 0,
    total_count INTEGER DEFAULT 0,
    uidvalidity INTEGER,
    uidnext INTEGER,
    highestmodseq INTEGER,
    is_subscribed INTEGER DEFAULT 1,
    is_selectable INTEGER DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(account_id, remote_name)
);

-- Messages (metadata only, body in Maildir)
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    folder_id TEXT NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
    remote_uid TEXT,
    message_id TEXT,
    in_reply_to TEXT,
    references_header TEXT,
    thread_id TEXT REFERENCES threads(id),
    subject TEXT,
    from_address TEXT,
    from_name TEXT,
    to_addresses TEXT,
    cc_addresses TEXT,
    date_sent TEXT,
    date_received TEXT,
    snippet TEXT,
    is_read INTEGER DEFAULT 0,
    is_flagged INTEGER DEFAULT 0,
    is_answered INTEGER DEFAULT 0,
    is_draft INTEGER DEFAULT 0,
    maildir_path TEXT,
    size_bytes INTEGER DEFAULT 0,
    has_attachments INTEGER DEFAULT 0,
    snoozed_until TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(account_id, folder_id, remote_uid)
);

-- Conversation threads
CREATE TABLE IF NOT EXISTS threads (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    subject_normalized TEXT,
    message_count INTEGER DEFAULT 0,
    unread_count INTEGER DEFAULT 0,
    latest_date TEXT,
    latest_snippet TEXT,
    participants_json TEXT DEFAULT '[]',
    started_by TEXT,
    started_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Attachments
CREATE TABLE IF NOT EXISTS attachments (
    id TEXT PRIMARY KEY,
    message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    filename TEXT,
    content_type TEXT DEFAULT 'application/octet-stream',
    size_bytes INTEGER DEFAULT 0,
    content_id TEXT,
    is_inline INTEGER DEFAULT 0,
    storage_path TEXT,
    created_at TEXT NOT NULL
);

-- Full-text search using FTS5
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    subject,
    from_address,
    from_name,
    to_addresses,
    body_text,
    content=messages,
    content_rowid=rowid,
    tokenize='porter unicode61'
);

-- Triggers to keep FTS in sync with messages table
CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, subject, from_address, from_name, to_addresses, body_text)
    VALUES (new.rowid, new.subject, new.from_address, new.from_name, new.to_addresses, '');
END;

CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, subject, from_address, from_name, to_addresses, body_text)
    VALUES ('delete', old.rowid, old.subject, old.from_address, old.from_name, old.to_addresses, '');
END;

CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, subject, from_address, from_name, to_addresses, body_text)
    VALUES ('delete', old.rowid, old.subject, old.from_address, old.from_name, old.to_addresses, '');
    INSERT INTO messages_fts(rowid, subject, from_address, from_name, to_addresses, body_text)
    VALUES (new.rowid, new.subject, new.from_address, new.from_name, new.to_addresses, '');
END;

-- Indexes for common queries
CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages(thread_id);
CREATE INDEX IF NOT EXISTS idx_messages_folder ON messages(folder_id);
CREATE INDEX IF NOT EXISTS idx_messages_date ON messages(date_received DESC);
CREATE INDEX IF NOT EXISTS idx_messages_message_id ON messages(message_id);
CREATE INDEX IF NOT EXISTS idx_messages_account_folder ON messages(account_id, folder_id);
CREATE INDEX IF NOT EXISTS idx_folders_account ON folders(account_id);
CREATE INDEX IF NOT EXISTS idx_threads_account ON threads(account_id);
CREATE INDEX IF NOT EXISTS idx_threads_date ON threads(latest_date DESC);
CREATE INDEX IF NOT EXISTS idx_attachments_message ON attachments(message_id);
"""


class Database:
    """SQLite database manager for PicoMail.

    Handles all database operations including schema creation,
    CRUD operations, and full-text search.
    """

    def __init__(self, db_path: Path) -> None:
        """Initialize database connection.

        Args:
            db_path: Path to the SQLite database file
        """
        self.db_path = db_path
        self._connection: sqlite3.Connection | None = None

    @property
    def connection(self) -> sqlite3.Connection:
        """Get or create database connection."""
        if self._connection is None:
            self._connection = sqlite3.connect(
                self.db_path,
                check_same_thread=False,
                isolation_level=None,  # Autocommit mode
            )
            self._connection.row_factory = sqlite3.Row
            # Enable foreign keys
            self._connection.execute("PRAGMA foreign_keys = ON")
            # Enable WAL mode for better concurrency
            self._connection.execute("PRAGMA journal_mode = WAL")
        return self._connection

    def initialize(self) -> None:
        """Initialize database schema."""
        logger.info("Initializing database", path=str(self.db_path))

        # Check if schema needs to be created or migrated
        cursor = self.connection.cursor()

        # Create schema
        cursor.executescript(SCHEMA_SQL)

        # Set schema version
        cursor.execute(
            "INSERT OR REPLACE INTO schema_version (version) VALUES (?)",
            (SCHEMA_VERSION,),
        )

        logger.info("Database initialized", version=SCHEMA_VERSION)

    def close(self) -> None:
        """Close database connection."""
        if self._connection:
            self._connection.close()
            self._connection = None

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Cursor]:
        """Context manager for database transactions."""
        cursor = self.connection.cursor()
        cursor.execute("BEGIN")
        try:
            yield cursor
            cursor.execute("COMMIT")
        except Exception:
            cursor.execute("ROLLBACK")
            raise

    # ==================== Account Operations ====================

    def save_account(self, account: Account) -> None:
        """Save or update an account."""

        data = account.to_db_dict()
        self.connection.execute(
            """
            INSERT OR REPLACE INTO accounts
            (id, name, email, backend_type, config_json, is_enabled,
             last_sync, sync_error, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["id"],
                data["name"],
                data["email"],
                data["backend_type"],
                data["config_json"],
                data["is_enabled"],
                data["last_sync"],
                data["sync_error"],
                data["created_at"],
                data["updated_at"],
            ),
        )

    def get_account(self, account_id: str) -> Account | None:
        """Get an account by ID."""
        from picomail.core.models import Account

        cursor = self.connection.execute("SELECT * FROM accounts WHERE id = ?", (account_id,))
        row = cursor.fetchone()
        if row:
            return Account.from_db_row(dict(row))
        return None

    def get_all_accounts(self) -> list[Account]:
        """Get all accounts."""
        from picomail.core.models import Account

        cursor = self.connection.execute("SELECT * FROM accounts ORDER BY name")
        return [Account.from_db_row(dict(row)) for row in cursor.fetchall()]

    def delete_account(self, account_id: str) -> None:
        """Delete an account and all its data."""
        self.connection.execute("DELETE FROM accounts WHERE id = ?", (account_id,))

    # ==================== Folder Operations ====================

    def save_folder(self, folder: Folder) -> None:
        """Save or update a folder.

        Uses ON CONFLICT to preserve existing folder ID when updating,
        preventing cascade deletion of messages.
        """
        data = folder.to_db_dict()
        self.connection.execute(
            """
            INSERT INTO folders
            (id, account_id, name, remote_name, folder_type, parent_id,
             delimiter, unread_count, total_count, uidvalidity, uidnext,
             highestmodseq, is_subscribed, is_selectable, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(account_id, remote_name) DO UPDATE SET
                name = excluded.name,
                folder_type = excluded.folder_type,
                parent_id = excluded.parent_id,
                delimiter = excluded.delimiter,
                unread_count = excluded.unread_count,
                total_count = excluded.total_count,
                uidvalidity = excluded.uidvalidity,
                uidnext = excluded.uidnext,
                highestmodseq = excluded.highestmodseq,
                is_subscribed = excluded.is_subscribed,
                is_selectable = excluded.is_selectable,
                updated_at = excluded.updated_at
            """,
            (
                data["id"],
                data["account_id"],
                data["name"],
                data["remote_name"],
                data["folder_type"],
                data["parent_id"],
                data["delimiter"],
                data["unread_count"],
                data["total_count"],
                data["uidvalidity"],
                data["uidnext"],
                data["highestmodseq"],
                data["is_subscribed"],
                data["is_selectable"],
                data["created_at"],
                data["updated_at"],
            ),
        )

    def get_folder(self, folder_id: str) -> Folder | None:
        """Get a folder by ID."""
        from picomail.core.models import Folder

        cursor = self.connection.execute("SELECT * FROM folders WHERE id = ?", (folder_id,))
        row = cursor.fetchone()
        if row:
            return Folder.from_db_row(dict(row))
        return None

    def get_folders_for_account(self, account_id: str) -> list[Folder]:
        """Get all folders for an account."""
        from picomail.core.models import Folder

        cursor = self.connection.execute(
            "SELECT * FROM folders WHERE account_id = ? ORDER BY name",
            (account_id,),
        )
        return [Folder.from_db_row(dict(row)) for row in cursor.fetchall()]

    def get_folder_by_type(self, account_id: str, folder_type: str) -> Folder | None:
        """Get a folder by type for an account."""
        from picomail.core.models import Folder

        cursor = self.connection.execute(
            "SELECT * FROM folders WHERE account_id = ? AND folder_type = ?",
            (account_id, folder_type),
        )
        row = cursor.fetchone()
        if row:
            return Folder.from_db_row(dict(row))
        return None

    def update_folder_counts(self, folder_id: str) -> None:
        """Update unread and total counts for a folder."""
        self.connection.execute(
            """
            UPDATE folders SET
                total_count = (SELECT COUNT(*) FROM messages WHERE folder_id = ?),
                unread_count = (SELECT COUNT(*) FROM messages WHERE folder_id = ? AND is_read = 0),
                updated_at = ?
            WHERE id = ?
            """,
            (folder_id, folder_id, datetime.now().isoformat(), folder_id),
        )

    # ==================== Message Operations ====================

    def save_message(self, message: Message) -> str:
        """Save or update a message.

        Uses ON CONFLICT to handle duplicate messages by remote_uid,
        preserving the existing message ID and updating metadata.

        Returns:
            The actual message ID in the database (may differ from message.id
            if there was a conflict and an existing row was updated).
        """
        data = message.to_db_dict()
        self.connection.execute(
            """
            INSERT INTO messages
            (id, account_id, folder_id, remote_uid, message_id, in_reply_to,
             references_header, thread_id, subject, from_address, from_name,
             to_addresses, cc_addresses, date_sent, date_received, snippet,
             is_read, is_flagged, is_answered, is_draft, maildir_path,
             size_bytes, has_attachments, snoozed_until, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(account_id, folder_id, remote_uid) DO UPDATE SET
                message_id = excluded.message_id,
                in_reply_to = excluded.in_reply_to,
                references_header = excluded.references_header,
                thread_id = excluded.thread_id,
                subject = excluded.subject,
                from_address = excluded.from_address,
                from_name = excluded.from_name,
                to_addresses = excluded.to_addresses,
                cc_addresses = excluded.cc_addresses,
                date_sent = excluded.date_sent,
                date_received = excluded.date_received,
                snippet = excluded.snippet,
                maildir_path = excluded.maildir_path,
                size_bytes = excluded.size_bytes,
                has_attachments = excluded.has_attachments,
                updated_at = excluded.updated_at
            """,
            (
                data["id"],
                data["account_id"],
                data["folder_id"],
                data["remote_uid"],
                data["message_id"],
                data["in_reply_to"],
                data["references_header"],
                data["thread_id"],
                data["subject"],
                data["from_address"],
                data["from_name"],
                data["to_addresses"],
                data["cc_addresses"],
                data["date_sent"],
                data["date_received"],
                data["snippet"],
                data["is_read"],
                data["is_flagged"],
                data["is_answered"],
                data["is_draft"],
                data["maildir_path"],
                data["size_bytes"],
                data["has_attachments"],
                data["snoozed_until"],
                data["created_at"],
                data["updated_at"],
            ),
        )

        # Get the actual ID stored (may differ if ON CONFLICT updated existing row)
        cursor = self.connection.execute(
            "SELECT id FROM messages WHERE account_id = ? AND folder_id = ? AND remote_uid = ?",
            (data["account_id"], data["folder_id"], data["remote_uid"]),
        )
        row = cursor.fetchone()
        actual_id: str = row["id"] if row else data["id"]
        message.id = actual_id  # Update the message object with the actual ID
        return actual_id

    def get_message(self, message_id: str) -> Message | None:
        """Get a message by ID."""
        from picomail.core.models import Message

        cursor = self.connection.execute("SELECT * FROM messages WHERE id = ?", (message_id,))
        row = cursor.fetchone()
        if row:
            return Message.from_db_row(dict(row))
        return None

    def get_messages_for_folder(
        self,
        folder_id: str,
        offset: int = 0,
        limit: int = 100,
    ) -> list[Message]:
        """Get messages for a folder, paginated."""
        from picomail.core.models import Message

        cursor = self.connection.execute(
            """
            SELECT * FROM messages
            WHERE folder_id = ?
            ORDER BY date_received DESC
            LIMIT ? OFFSET ?
            """,
            (folder_id, limit, offset),
        )
        return [Message.from_db_row(dict(row)) for row in cursor.fetchall()]

    def get_messages_for_thread(self, thread_id: str) -> list[Message]:
        """Get all messages in a thread."""
        from picomail.core.models import Message

        cursor = self.connection.execute(
            """
            SELECT * FROM messages
            WHERE thread_id = ?
            ORDER BY date_sent ASC
            """,
            (thread_id,),
        )
        return [Message.from_db_row(dict(row)) for row in cursor.fetchall()]

    def count_messages(self, folder_id: str) -> int:
        """Count messages in a folder."""
        cursor = self.connection.execute(
            "SELECT COUNT(*) FROM messages WHERE folder_id = ?",
            (folder_id,),
        )
        return cursor.fetchone()[0]

    def count_messages_for_account(self, account_id: str) -> int:
        """Count all messages for an account."""
        cursor = self.connection.execute(
            "SELECT COUNT(*) FROM messages WHERE account_id = ?",
            (account_id,),
        )
        return cursor.fetchone()[0]

    def get_highest_uid_for_folder(self, folder_id: str) -> str | None:
        """Get the highest remote UID for a folder.

        Used for quick sync to only fetch messages with UID > this value.
        """
        cursor = self.connection.execute(
            """
            SELECT MAX(CAST(remote_uid AS INTEGER))
            FROM messages
            WHERE folder_id = ? AND remote_uid IS NOT NULL
            """,
            (folder_id,),
        )
        result = cursor.fetchone()[0]
        return str(result) if result else None

    def update_message_flags(
        self,
        message_id: str,
        is_read: bool | None = None,
        is_flagged: bool | None = None,
        is_answered: bool | None = None,
    ) -> None:
        """Update message flags."""
        updates = []
        params = []

        if is_read is not None:
            updates.append("is_read = ?")
            params.append(is_read)
        if is_flagged is not None:
            updates.append("is_flagged = ?")
            params.append(is_flagged)
        if is_answered is not None:
            updates.append("is_answered = ?")
            params.append(is_answered)

        if updates:
            updates.append("updated_at = ?")
            params.append(datetime.now().isoformat())
            params.append(message_id)

            self.connection.execute(
                f"UPDATE messages SET {', '.join(updates)} WHERE id = ?",
                params,
            )

    def update_message_path(self, message_id: str, maildir_path: str) -> None:
        """Update message maildir path (after file is moved)."""
        self.connection.execute(
            "UPDATE messages SET maildir_path = ?, updated_at = ? WHERE id = ?",
            (maildir_path, datetime.now().isoformat(), message_id),
        )

    def update_message_folder(self, message_id: str, folder_id: str) -> None:
        """Move a message to a different folder."""
        self.connection.execute(
            "UPDATE messages SET folder_id = ?, updated_at = ? WHERE id = ?",
            (folder_id, datetime.now().isoformat(), message_id),
        )

    def delete_message(self, message_id: str) -> None:
        """Delete a message."""
        self.connection.execute("DELETE FROM messages WHERE id = ?", (message_id,))

    def snooze_message(self, message_id: str, until: datetime) -> None:
        """Snooze a message until a specified time."""
        self.connection.execute(
            "UPDATE messages SET snoozed_until = ?, updated_at = ? WHERE id = ?",
            (until.isoformat(), datetime.now().isoformat(), message_id),
        )

    def unsnooze_message(self, message_id: str) -> None:
        """Remove snooze from a message."""
        self.connection.execute(
            "UPDATE messages SET snoozed_until = NULL, updated_at = ? WHERE id = ?",
            (datetime.now().isoformat(), message_id),
        )

    def get_snoozed_messages_due(self) -> list[Message]:
        """Get all snoozed messages that are now due."""
        from picomail.core.models import Message

        now = datetime.now().isoformat()
        cursor = self.connection.execute(
            """
            SELECT * FROM messages
            WHERE snoozed_until IS NOT NULL AND snoozed_until <= ?
            ORDER BY snoozed_until ASC
            """,
            (now,),
        )
        return [Message.from_db_row(dict(row)) for row in cursor.fetchall()]

    # ==================== Thread Operations ====================

    def save_thread(self, thread: Thread) -> None:
        """Save or update a thread."""
        data = thread.to_db_dict()
        self.connection.execute(
            """
            INSERT OR REPLACE INTO threads
            (id, account_id, subject_normalized, message_count, unread_count,
             latest_date, latest_snippet, participants_json, started_by,
             started_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["id"],
                data["account_id"],
                data["subject_normalized"],
                data["message_count"],
                data["unread_count"],
                data["latest_date"],
                data["latest_snippet"],
                data["participants_json"],
                data["started_by"],
                data["started_at"],
                data["created_at"],
                data["updated_at"],
            ),
        )

    def get_thread(self, thread_id: str) -> Thread | None:
        """Get a thread by ID."""
        from picomail.core.models import Thread

        cursor = self.connection.execute("SELECT * FROM threads WHERE id = ?", (thread_id,))
        row = cursor.fetchone()
        if row:
            return Thread.from_db_row(dict(row))
        return None

    def get_threads_for_account(
        self,
        account_id: str,
        offset: int = 0,
        limit: int = 50,
    ) -> list[Thread]:
        """Get threads for an account, paginated by latest date."""
        from picomail.core.models import Thread

        cursor = self.connection.execute(
            """
            SELECT * FROM threads
            WHERE account_id = ?
            ORDER BY latest_date DESC
            LIMIT ? OFFSET ?
            """,
            (account_id, limit, offset),
        )
        return [Thread.from_db_row(dict(row)) for row in cursor.fetchall()]

    def update_thread_counts(self, thread_id: str) -> None:
        """Update message and unread counts for a thread."""
        self.connection.execute(
            """
            UPDATE threads SET
                message_count = (SELECT COUNT(*) FROM messages WHERE thread_id = ?),
                unread_count = (SELECT COUNT(*) FROM messages WHERE thread_id = ? AND is_read = 0),
                updated_at = ?
            WHERE id = ?
            """,
            (thread_id, thread_id, datetime.now().isoformat(), thread_id),
        )

    # ==================== Attachment Operations ====================

    def save_attachment(self, attachment: Attachment) -> None:
        """Save an attachment."""
        data = attachment.to_db_dict()
        self.connection.execute(
            """
            INSERT OR REPLACE INTO attachments
            (id, message_id, filename, content_type, size_bytes,
             content_id, is_inline, storage_path, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["id"],
                data["message_id"],
                data["filename"],
                data["content_type"],
                data["size_bytes"],
                data["content_id"],
                data["is_inline"],
                data["storage_path"],
                data["created_at"],
            ),
        )

    def get_attachments_for_message(self, message_id: str) -> list[Attachment]:
        """Get all attachments for a message."""
        from picomail.core.models import Attachment

        cursor = self.connection.execute(
            "SELECT * FROM attachments WHERE message_id = ?",
            (message_id,),
        )
        return [Attachment.from_db_row(dict(row)) for row in cursor.fetchall()]

    # ==================== Search Operations ====================

    def search_messages(
        self,
        query: str,
        account_id: str | None = None,
        folder_id: str | None = None,
        limit: int = 50,
    ) -> list[Message]:
        """Full-text search for messages.

        Args:
            query: Search query (supports FTS5 syntax)
            account_id: Optional account filter
            folder_id: Optional folder filter
            limit: Maximum results

        Returns:
            List of matching messages
        """
        from picomail.core.models import Message

        # Build query with optional filters
        conditions = ["messages_fts MATCH ?"]
        params: list[Any] = [query]

        if account_id:
            conditions.append("m.account_id = ?")
            params.append(account_id)

        if folder_id:
            conditions.append("m.folder_id = ?")
            params.append(folder_id)

        params.append(limit)

        sql = f"""
            SELECT m.* FROM messages m
            JOIN messages_fts ON messages_fts.rowid = m.rowid
            WHERE {" AND ".join(conditions)}
            ORDER BY rank
            LIMIT ?
        """

        cursor = self.connection.execute(sql, params)
        return [Message.from_db_row(dict(row)) for row in cursor.fetchall()]

    def index_message_body(self, message_id: str, body_text: str) -> None:
        """Update the FTS index with message body text.

        Called after parsing a message body to enable full-text search.
        """
        # Get the rowid for this message
        cursor = self.connection.execute("SELECT rowid FROM messages WHERE id = ?", (message_id,))
        row = cursor.fetchone()
        if not row:
            return

        rowid = row[0]

        # Update FTS index with body text
        # First delete the existing entry, then insert with body
        cursor = self.connection.execute(
            "SELECT subject, from_address, from_name, to_addresses FROM messages WHERE id = ?",
            (message_id,),
        )
        msg_row = cursor.fetchone()
        if msg_row:
            self.connection.execute(
                """
                INSERT INTO messages_fts(messages_fts, rowid, subject, from_address, from_name, to_addresses, body_text)
                VALUES ('delete', ?, ?, ?, ?, ?, '')
                """,
                (rowid, msg_row[0], msg_row[1], msg_row[2], msg_row[3]),
            )
            self.connection.execute(
                """
                INSERT INTO messages_fts(rowid, subject, from_address, from_name, to_addresses, body_text)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (rowid, msg_row[0], msg_row[1], msg_row[2], msg_row[3], body_text),
            )

    # ==================== Unified Inbox ====================

    def get_unified_messages(
        self,
        folder_type: str = "inbox",
        offset: int = 0,
        limit: int = 100,
    ) -> list[Message]:
        """Get messages from all accounts for a folder type (unified inbox)."""
        from picomail.core.models import Message

        cursor = self.connection.execute(
            """
            SELECT m.* FROM messages m
            JOIN folders f ON m.folder_id = f.id
            WHERE f.folder_type = ?
            ORDER BY m.date_received DESC
            LIMIT ? OFFSET ?
            """,
            (folder_type, limit, offset),
        )
        return [Message.from_db_row(dict(row)) for row in cursor.fetchall()]

    def get_unified_unread_count(self, folder_type: str = "inbox") -> int:
        """Get total unread count across all accounts for a folder type."""
        cursor = self.connection.execute(
            """
            SELECT COUNT(*) FROM messages m
            JOIN folders f ON m.folder_id = f.id
            WHERE f.folder_type = ? AND m.is_read = 0
            """,
            (folder_type,),
        )
        return cursor.fetchone()[0]

    def get_known_addresses(self, limit: int = 500) -> list[str]:
        """Get list of known email addresses for autocomplete.

        Combines addresses from:
        - Sent messages (To, Cc)
        - Received messages (From)

        Returns:
            List of unique email addresses
        """
        addresses = set()

        # Get From addresses from received messages
        cursor = self.connection.execute(
            """
            SELECT DISTINCT from_address FROM messages
            WHERE from_address IS NOT NULL AND from_address != ''
            LIMIT ?
            """,
            (limit,),
        )
        for row in cursor.fetchall():
            if row[0]:
                addresses.add(row[0])

        # Get To addresses from sent messages
        cursor = self.connection.execute(
            """
            SELECT DISTINCT to_addresses FROM messages m
            JOIN folders f ON m.folder_id = f.id
            WHERE f.folder_type = 'sent' AND to_addresses IS NOT NULL
            LIMIT ?
            """,
            (limit,),
        )
        for row in cursor.fetchall():
            if row[0]:
                # to_addresses is stored as JSON array
                try:
                    import json

                    to_list = json.loads(row[0])
                    for addr in to_list:
                        if isinstance(addr, str):
                            addresses.add(addr)
                        elif isinstance(addr, dict) and "email" in addr:
                            addresses.add(addr["email"])
                except (json.JSONDecodeError, TypeError):
                    pass

        return sorted(addresses)[:limit]
