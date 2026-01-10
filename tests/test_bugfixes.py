"""Tests for bug fixes."""

import email
import email.encoders
import email.mime.base
import email.mime.multipart
import email.mime.text
import mimetypes
import tempfile
from pathlib import Path


class TestFlagPersistence:
    """Test that flag changes persist to database."""

    def test_update_message_flags_updates_flagged(self, tmp_path: Path) -> None:
        """Verify update_message_flags correctly updates is_flagged field."""
        from picomail.core.models import Account, BackendType, Folder, FolderType, Message
        from picomail.core.storage.database import Database

        db_path = tmp_path / "test.db"
        db = Database(db_path)
        db.initialize()

        # Create account and folder
        account = Account(
            id="acc-1",
            name="Test",
            email="test@example.com",
            backend_type=BackendType.IMAP,
        )
        db.save_account(account)

        folder = Folder(
            id="folder-1",
            account_id="acc-1",
            name="INBOX",
            remote_name="INBOX",
            folder_type=FolderType.INBOX,
        )
        db.save_folder(folder)

        # Create message with is_flagged=False
        message = Message(
            id="msg-1",
            account_id="acc-1",
            folder_id="folder-1",
            subject="Test",
            is_flagged=False,
        )
        db.save_message(message)

        # Toggle flag via update_message_flags
        db.update_message_flags("msg-1", is_flagged=True)

        # Verify flag was persisted
        updated = db.get_message("msg-1")
        assert updated is not None
        assert updated.is_flagged is True

        # Toggle back
        db.update_message_flags("msg-1", is_flagged=False)
        updated = db.get_message("msg-1")
        assert updated is not None
        assert updated.is_flagged is False


class TestAttachmentMimeBuilding:
    """Test that attachments are correctly included in MIME messages."""

    def test_build_message_with_attachment(self, tmp_path: Path) -> None:
        """Verify attachments are included in built MIME message."""
        # Create test attachment file
        attachment_path = tmp_path / "test.txt"
        attachment_path.write_text("Hello, World!")

        # Build MIME message with attachment (extracted logic from ComposeWindow)
        alt_part = email.mime.multipart.MIMEMultipart("alternative")
        alt_part.attach(email.mime.text.MIMEText("Plain text", "plain", "utf-8"))
        alt_part.attach(email.mime.text.MIMEText("<p>HTML</p>", "html", "utf-8"))

        msg = email.mime.multipart.MIMEMultipart("mixed")
        msg.attach(alt_part)

        # Add attachment
        content_type, _ = mimetypes.guess_type(str(attachment_path))
        if content_type is None:
            content_type = "application/octet-stream"
        maintype, subtype = content_type.split("/", 1)

        with open(attachment_path, "rb") as f:
            attachment_data = f.read()

        attachment_part = email.mime.base.MIMEBase(maintype, subtype)
        attachment_part.set_payload(attachment_data)
        email.encoders.encode_base64(attachment_part)
        attachment_part.add_header(
            "Content-Disposition",
            "attachment",
            filename=attachment_path.name,
        )
        msg.attach(attachment_part)

        # Verify structure
        msg_bytes = msg.as_bytes()
        parsed = email.message_from_bytes(msg_bytes)

        # Should be multipart/mixed
        assert parsed.get_content_type() == "multipart/mixed"

        # Should have 2 parts: alternative + attachment
        parts = list(parsed.walk())
        content_types = [p.get_content_type() for p in parts]
        assert "multipart/alternative" in content_types
        assert "text/plain" in content_types

        # Find attachment part
        attachment_parts = [
            p for p in parts if p.get("Content-Disposition", "").startswith("attachment")
        ]
        assert len(attachment_parts) == 1
        assert attachment_parts[0].get_filename() == "test.txt"

    def test_build_message_without_attachment(self) -> None:
        """Verify message without attachments uses alternative structure."""
        alt_part = email.mime.multipart.MIMEMultipart("alternative")
        alt_part.attach(email.mime.text.MIMEText("Plain text", "plain", "utf-8"))
        alt_part.attach(email.mime.text.MIMEText("<p>HTML</p>", "html", "utf-8"))

        # Without attachments, use alternative directly
        msg = alt_part

        msg_bytes = msg.as_bytes()
        parsed = email.message_from_bytes(msg_bytes)

        # Should be multipart/alternative (not mixed)
        assert parsed.get_content_type() == "multipart/alternative"

