"""Tests for core data models."""

from datetime import datetime

import pytest

from picomail.core.models import (
    Account,
    Address,
    Attachment,
    BackendType,
    Folder,
    FolderType,
    IMAPConfig,
    Message,
    MessageFlags,
    Thread,
)


class TestAddress:
    """Tests for Address parsing and formatting."""

    def test_parse_plain_email(self) -> None:
        addr = Address.parse("user@example.com")
        assert addr.email == "user@example.com"
        assert addr.name is None

    def test_parse_name_and_email(self) -> None:
        addr = Address.parse("John Doe <john@example.com>")
        assert addr.email == "john@example.com"
        assert addr.name == "John Doe"

    def test_parse_quoted_name(self) -> None:
        addr = Address.parse('"Doe, John" <john@example.com>')
        assert addr.email == "john@example.com"
        assert addr.name == "Doe, John"

    def test_parse_strips_whitespace(self) -> None:
        addr = Address.parse("  user@example.com  ")
        assert addr.email == "user@example.com"

    def test_parse_list_empty(self) -> None:
        assert Address.parse_list("") == []
        assert Address.parse_list("   ") == []

    def test_parse_list_single(self) -> None:
        addrs = Address.parse_list("user@example.com")
        assert len(addrs) == 1
        assert addrs[0].email == "user@example.com"

    def test_parse_list_multiple(self) -> None:
        addrs = Address.parse_list("a@example.com, b@example.com")
        assert len(addrs) == 2
        assert addrs[0].email == "a@example.com"
        assert addrs[1].email == "b@example.com"

    def test_str_plain_email(self) -> None:
        addr = Address(email="user@example.com")
        assert str(addr) == "user@example.com"

    def test_str_with_name(self) -> None:
        addr = Address(email="user@example.com", name="John")
        assert str(addr) == "John <user@example.com>"


class TestMessageFlags:
    """Tests for MessageFlags conversion."""

    def test_flags_default_none(self) -> None:
        msg = Message(account_id="a", folder_id="f")
        assert msg.flags == MessageFlags.NONE

    def test_flags_read(self) -> None:
        msg = Message(account_id="a", folder_id="f", is_read=True)
        assert MessageFlags.READ in msg.flags

    def test_flags_multiple(self) -> None:
        msg = Message(account_id="a", folder_id="f", is_read=True, is_flagged=True)
        assert MessageFlags.READ in msg.flags
        assert MessageFlags.FLAGGED in msg.flags
        assert MessageFlags.ANSWERED not in msg.flags

    def test_set_flags(self) -> None:
        msg = Message(account_id="a", folder_id="f")
        msg.flags = MessageFlags.READ | MessageFlags.ANSWERED
        assert msg.is_read is True
        assert msg.is_answered is True
        assert msg.is_flagged is False


class TestMessageDisplay:
    """Tests for Message display helpers."""

    def test_get_display_from_with_name(self) -> None:
        msg = Message(
            account_id="a",
            folder_id="f",
            from_address=Address(email="user@example.com", name="John"),
        )
        assert msg.get_display_from() == "John"

    def test_get_display_from_email_only(self) -> None:
        msg = Message(
            account_id="a",
            folder_id="f",
            from_address=Address(email="user@example.com"),
        )
        assert msg.get_display_from() == "user@example.com"

    def test_get_display_from_none(self) -> None:
        msg = Message(account_id="a", folder_id="f")
        assert msg.get_display_from() == "(unknown)"

    def test_get_display_date_today(self) -> None:
        now = datetime.now()
        msg = Message(account_id="a", folder_id="f", date_received=now)
        # Today shows time
        assert ":" in msg.get_display_date()

    def test_get_display_date_this_year(self) -> None:
        # Use a date from this year but not today
        now = datetime.now()
        other_month = 1 if now.month > 6 else 7
        date = now.replace(month=other_month, day=15)
        msg = Message(account_id="a", folder_id="f", date_received=date)
        # This year shows "Mon DD"
        result = msg.get_display_date()
        assert len(result) <= 7  # "Jan 15" format

    def test_get_display_date_none(self) -> None:
        msg = Message(account_id="a", folder_id="f")
        assert msg.get_display_date() == ""


class TestThreadSubjectNormalization:
    """Tests for Thread.normalize_subject."""

    @pytest.mark.parametrize(
        ("input_subject", "expected"),
        [
            ("Hello", "Hello"),
            ("Re: Hello", "Hello"),
            ("RE: Hello", "Hello"),
            ("re: Hello", "Hello"),
            ("Fwd: Hello", "Hello"),
            ("FWD: Hello", "Hello"),
            ("Fw: Hello", "Hello"),
            ("Re: Re: Hello", "Hello"),
            ("Re: Fwd: Hello", "Hello"),
            ("Re[2]: Hello", "Hello"),
            ("Re: Re[3]: Fwd: Hello", "Hello"),
            # International variants
            ("AW: Hello", "Hello"),  # German
            ("SV: Hello", "Hello"),  # Swedish/Norwegian
            ("VS: Hello", "Hello"),  # Danish
            ("Antw: Hello", "Hello"),  # Dutch
            # Whitespace normalization
            ("  Hello  World  ", "Hello World"),
            ("Re:  Hello", "Hello"),
            ("", ""),
        ],
    )
    def test_normalize_subject(self, input_subject: str, expected: str) -> None:
        assert Thread.normalize_subject(input_subject) == expected


class TestThreadFromMessage:
    """Tests for Thread.from_message."""

    @pytest.fixture(autouse=True)
    def rebuild_thread_model(self) -> None:
        """Rebuild Thread model to resolve forward references."""
        Thread.model_rebuild(_types_namespace={"Message": Message, "Address": Address})

    def test_creates_thread_from_unread_message(self) -> None:
        msg = Message(
            account_id="acc1",
            folder_id="f1",
            subject="Re: Test Subject",
            from_address=Address(email="sender@example.com", name="Sender"),
            date_sent=datetime(2024, 1, 15, 10, 30),
            is_read=False,
        )
        thread = Thread.from_message(msg)

        assert thread.account_id == "acc1"
        assert thread.subject_normalized == "Test Subject"
        assert thread.message_count == 1
        assert thread.unread_count == 1
        assert thread.started_by == "sender@example.com"

    def test_creates_thread_from_read_message(self) -> None:
        msg = Message(
            account_id="acc1",
            folder_id="f1",
            is_read=True,
            from_address=Address(email="sender@example.com"),
        )
        thread = Thread.from_message(msg)
        assert thread.unread_count == 0


class TestFolderTypeDetection:
    """Tests for Folder.detect_type."""

    @pytest.mark.parametrize(
        ("folder_name", "expected_type"),
        [
            ("INBOX", FolderType.INBOX),
            ("inbox", FolderType.INBOX),
            ("Sent", FolderType.SENT),
            ("Sent Mail", FolderType.SENT),
            ("Sent Items", FolderType.SENT),
            ("[Gmail]/Sent Mail", FolderType.SENT),
            ("Drafts", FolderType.DRAFTS),
            ("Draft", FolderType.DRAFTS),
            ("Trash", FolderType.TRASH),
            ("Deleted Items", FolderType.TRASH),
            ("Bin", FolderType.TRASH),
            ("Spam", FolderType.SPAM),
            ("Junk", FolderType.SPAM),
            ("Junk Mail", FolderType.SPAM),
            ("Archive", FolderType.ARCHIVE),
            ("Starred", FolderType.STARRED),
            ("Flagged", FolderType.STARRED),
            ("All Mail", FolderType.ALL),
            ("[Gmail]/All Mail", FolderType.ALL),
            ("My Custom Folder", FolderType.CUSTOM),
            ("Work", FolderType.CUSTOM),
        ],
    )
    def test_detect_type(self, folder_name: str, expected_type: FolderType) -> None:
        assert Folder.detect_type(folder_name) == expected_type


class TestFolderDisplay:
    """Tests for Folder display methods."""

    def test_get_display_name_removes_gmail_prefix(self) -> None:
        folder = Folder(
            account_id="a",
            name="[Gmail]/Sent Mail",
            remote_name="[Gmail]/Sent Mail",
        )
        assert folder.get_display_name() == "Sent Mail"

    def test_get_display_name_preserves_normal_name(self) -> None:
        folder = Folder(account_id="a", name="Work", remote_name="Work")
        assert folder.get_display_name() == "Work"

    def test_is_special_for_inbox(self) -> None:
        folder = Folder(
            account_id="a",
            name="INBOX",
            remote_name="INBOX",
            folder_type=FolderType.INBOX,
        )
        assert folder.is_special is True

    def test_is_special_for_custom(self) -> None:
        folder = Folder(
            account_id="a",
            name="Projects",
            remote_name="Projects",
            folder_type=FolderType.CUSTOM,
        )
        assert folder.is_special is False


class TestAttachmentProperties:
    """Tests for Attachment computed properties."""

    def test_extension_from_filename(self) -> None:
        att = Attachment(message_id="m", filename="document.pdf")
        assert att.extension == "pdf"

    def test_extension_uppercase_normalized(self) -> None:
        att = Attachment(message_id="m", filename="image.PNG")
        assert att.extension == "png"

    def test_extension_no_filename(self) -> None:
        att = Attachment(message_id="m")
        assert att.extension == ""

    def test_extension_no_dot(self) -> None:
        att = Attachment(message_id="m", filename="noextension")
        assert att.extension == ""

    def test_display_name_uses_filename(self) -> None:
        att = Attachment(message_id="m", filename="report.xlsx")
        assert att.display_name == "report.xlsx"

    def test_display_name_generates_from_content_type(self) -> None:
        att = Attachment(message_id="m", content_type="application/pdf")
        assert att.display_name == "attachment.pdf"

    @pytest.mark.parametrize(
        ("size_bytes", "expected"),
        [
            (0, "0 B"),
            (512, "512 B"),
            (1024, "1.0 KB"),
            (1536, "1.5 KB"),
            (1024 * 1024, "1.0 MB"),
            (1024 * 1024 * 1024, "1.0 GB"),
            (1024 * 1024 * 1024 * 2, "2.0 GB"),
        ],
    )
    def test_display_size(self, size_bytes: int, expected: str) -> None:
        att = Attachment(message_id="m", size_bytes=size_bytes)
        assert att.display_size == expected

    def test_is_image_true(self) -> None:
        att = Attachment(message_id="m", content_type="image/jpeg")
        assert att.is_image is True

    def test_is_image_false(self) -> None:
        att = Attachment(message_id="m", content_type="application/pdf")
        assert att.is_image is False

    @pytest.mark.parametrize(
        ("content_type", "expected"),
        [
            ("image/jpeg", True),
            ("image/png", True),
            ("image/gif", True),
            ("text/plain", True),
            ("text/html", True),
            ("application/pdf", True),
            ("application/zip", False),
            ("video/mp4", False),
            ("application/octet-stream", False),
        ],
    )
    def test_is_previewable(self, content_type: str, expected: bool) -> None:
        att = Attachment(message_id="m", content_type=content_type)
        assert att.is_previewable is expected


class TestAccountConfig:
    """Tests for Account.get_config."""

    def test_get_config_imap(self) -> None:
        config = IMAPConfig(host="imap.example.com", username="user")
        account = Account(
            name="Test",
            email="user@example.com",
            backend_type=BackendType.IMAP,
            imap_config=config,
        )
        assert account.get_config() == config

    def test_get_config_imap_missing_raises(self) -> None:
        account = Account(
            name="Test",
            email="user@example.com",
            backend_type=BackendType.IMAP,
        )
        with pytest.raises(ValueError, match="IMAP account missing"):
            account.get_config()

    def test_get_config_gmail_missing_raises(self) -> None:
        account = Account(
            name="Test",
            email="user@example.com",
            backend_type=BackendType.GMAIL,
        )
        with pytest.raises(ValueError, match="Gmail account missing"):
            account.get_config()


class TestMessageDbRoundTrip:
    """Tests for Message serialization to/from database."""

    def test_roundtrip_preserves_data(self) -> None:
        original = Message(
            id="msg-123",
            account_id="acc-1",
            folder_id="folder-1",
            remote_uid="12345",
            message_id="<abc@example.com>",
            subject="Test Subject",
            from_address=Address(email="sender@example.com", name="Sender"),
            to_addresses=[Address(email="recipient@example.com")],
            date_sent=datetime(2024, 1, 15, 10, 30, 0),
            is_read=True,
            is_flagged=True,
            size_bytes=1024,
        )

        db_dict = original.to_db_dict()
        restored = Message.from_db_row(db_dict)

        assert restored.id == original.id
        assert restored.account_id == original.account_id
        assert restored.subject == original.subject
        assert restored.from_address is not None
        assert restored.from_address.email == "sender@example.com"
        assert restored.from_address.name == "Sender"
        assert restored.is_read == original.is_read
        assert restored.is_flagged == original.is_flagged
        assert restored.date_sent == original.date_sent

    def test_roundtrip_handles_none_values(self) -> None:
        original = Message(account_id="acc-1", folder_id="folder-1")

        db_dict = original.to_db_dict()
        restored = Message.from_db_row(db_dict)

        assert restored.from_address is None
        assert restored.date_sent is None
        assert restored.remote_uid is None


class TestFolderDbRoundTrip:
    """Tests for Folder serialization to/from database."""

    def test_roundtrip_preserves_data(self) -> None:
        original = Folder(
            id="folder-123",
            account_id="acc-1",
            name="INBOX",
            remote_name="INBOX",
            folder_type=FolderType.INBOX,
            unread_count=5,
            total_count=100,
            uidvalidity=12345,
        )

        db_dict = original.to_db_dict()
        restored = Folder.from_db_row(db_dict)

        assert restored.id == original.id
        assert restored.name == original.name
        assert restored.folder_type == original.folder_type
        assert restored.unread_count == original.unread_count
        assert restored.uidvalidity == original.uidvalidity


class TestAccountDbRoundTrip:
    """Tests for Account serialization to/from database."""

    def test_roundtrip_imap_account(self) -> None:
        original = Account(
            id="acc-123",
            name="Work Email",
            email="user@example.com",
            backend_type=BackendType.IMAP,
            imap_config=IMAPConfig(
                host="imap.example.com",
                port=993,
                username="user",
                smtp_host="smtp.example.com",
            ),
        )

        db_dict = original.to_db_dict()
        restored = Account.from_db_row(db_dict)

        assert restored.id == original.id
        assert restored.name == original.name
        assert restored.backend_type == BackendType.IMAP
        assert restored.imap_config is not None
        assert restored.imap_config.host == "imap.example.com"
        assert restored.imap_config.smtp_host == "smtp.example.com"


class TestThreadDbRoundTrip:
    """Tests for Thread serialization to/from database."""

    def test_roundtrip_preserves_data(self) -> None:
        original = Thread(
            id="thread-123",
            account_id="acc-1",
            subject_normalized="Test Subject",
            message_count=5,
            unread_count=2,
            latest_date=datetime(2024, 1, 15, 10, 30),
            latest_snippet="This is a preview...",
            participants_json='[{"email": "a@example.com", "name": "Alice"}]',
            started_by="starter@example.com",
            started_at=datetime(2024, 1, 10, 8, 0),
        )

        db_dict = original.to_db_dict()
        restored = Thread.from_db_row(db_dict)

        assert restored.id == original.id
        assert restored.account_id == original.account_id
        assert restored.subject_normalized == original.subject_normalized
        assert restored.message_count == original.message_count
        assert restored.unread_count == original.unread_count
        assert restored.latest_date == original.latest_date
        assert restored.latest_snippet == original.latest_snippet
        assert restored.started_by == original.started_by
        assert restored.started_at == original.started_at


class TestThreadParticipants:
    """Tests for Thread participants property."""

    @pytest.fixture(autouse=True)
    def rebuild_thread_model(self) -> None:
        """Rebuild Thread model to resolve forward references."""
        Thread.model_rebuild(_types_namespace={"Message": Message, "Address": Address})

    def test_get_participants_parses_json(self) -> None:
        thread = Thread(
            account_id="acc-1",
            participants_json='[{"email": "a@example.com", "name": "Alice"}]',
        )
        assert thread.participants == [{"email": "a@example.com", "name": "Alice"}]

    def test_get_participants_handles_invalid_json(self) -> None:
        thread = Thread(account_id="acc-1", participants_json="invalid")
        assert thread.participants == []

    def test_set_participants_serializes_addresses(self) -> None:
        thread = Thread(account_id="acc-1")
        thread.participants = [
            Address(email="a@example.com", name="Alice"),
            Address(email="b@example.com"),
        ]
        assert '"email": "a@example.com"' in thread.participants_json
        assert '"name": "Alice"' in thread.participants_json
        assert '"email": "b@example.com"' in thread.participants_json


class TestAttachmentDbRoundTrip:
    """Tests for Attachment serialization to/from database."""

    def test_roundtrip_preserves_data(self) -> None:
        original = Attachment(
            id="att-123",
            message_id="msg-1",
            filename="report.pdf",
            content_type="application/pdf",
            size_bytes=1024,
            content_id="<img001@example.com>",
            is_inline=True,
            storage_path="/path/to/file",
        )

        db_dict = original.to_db_dict()
        restored = Attachment.from_db_row(db_dict)

        assert restored.id == original.id
        assert restored.message_id == original.message_id
        assert restored.filename == original.filename
        assert restored.content_type == original.content_type
        assert restored.size_bytes == original.size_bytes
        assert restored.content_id == original.content_id
        assert restored.is_inline == original.is_inline
        assert restored.storage_path == original.storage_path

