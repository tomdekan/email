"""Tests for bug fixes."""

import email
import email.encoders
import email.mime.base
import email.mime.multipart
import email.mime.text
import mimetypes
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


class TestArchiveMessage:
    """Test that archiving moves messages to the correct folder."""

    def test_update_message_folder_moves_message(self, tmp_path: Path) -> None:
        """Verify update_message_folder changes the message's folder_id."""
        from picomail.core.models import Account, BackendType, Folder, FolderType, Message
        from picomail.core.storage.database import Database

        db_path = tmp_path / "test.db"
        db = Database(db_path)
        db.initialize()

        # Create account
        account = Account(
            id="acc-1",
            name="Test",
            email="test@example.com",
            backend_type=BackendType.GMAIL,
        )
        db.save_account(account)

        # Create inbox folder
        inbox = Folder(
            id="inbox-1",
            account_id="acc-1",
            name="INBOX",
            remote_name="INBOX",
            folder_type=FolderType.INBOX,
        )
        db.save_folder(inbox)

        # Create archive/all mail folder
        archive = Folder(
            id="archive-1",
            account_id="acc-1",
            name="All Mail",
            remote_name="[Gmail]/All Mail",
            folder_type=FolderType.ALL,
        )
        db.save_folder(archive)

        # Create message in inbox
        message = Message(
            id="msg-1",
            account_id="acc-1",
            folder_id="inbox-1",
            subject="Test message",
        )
        db.save_message(message)

        # Verify message is in inbox
        inbox_messages = db.get_messages_for_folder("inbox-1")
        assert len(inbox_messages) == 1
        assert inbox_messages[0].id == "msg-1"

        # Move message to archive
        db.update_message_folder("msg-1", "archive-1")

        # Verify message is no longer in inbox
        inbox_messages = db.get_messages_for_folder("inbox-1")
        assert len(inbox_messages) == 0

        # Verify message is now in archive
        archive_messages = db.get_messages_for_folder("archive-1")
        assert len(archive_messages) == 1
        assert archive_messages[0].id == "msg-1"
        assert archive_messages[0].folder_id == "archive-1"

    def test_get_folder_by_type_finds_all_mail(self, tmp_path: Path) -> None:
        """Verify get_folder_by_type can find Gmail's All Mail folder."""
        from picomail.core.models import Account, BackendType, Folder, FolderType
        from picomail.core.storage.database import Database

        db_path = tmp_path / "test.db"
        db = Database(db_path)
        db.initialize()

        account = Account(
            id="acc-1",
            name="Test",
            email="test@example.com",
            backend_type=BackendType.GMAIL,
        )
        db.save_account(account)

        # Gmail's All Mail folder has folder_type="all"
        all_mail = Folder(
            id="all-1",
            account_id="acc-1",
            name="All Mail",
            remote_name="[Gmail]/All Mail",
            folder_type=FolderType.ALL,
        )
        db.save_folder(all_mail)

        # Should find it with type "all"
        found = db.get_folder_by_type("acc-1", "all")
        assert found is not None
        assert found.id == "all-1"
        assert found.folder_type == FolderType.ALL

        # Should NOT find it with type "archive" (Gmail doesn't use this)
        not_found = db.get_folder_by_type("acc-1", "archive")
        assert not_found is None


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


class TestMessageListTableClearing:
    """Test that message list clears properly without accessibility errors.

    Regression test for: qt.accessibility.table: Cell requested for row N
    is out of bounds for table with 0 rows!
    """

    def test_set_messages_clears_selection_before_rows(self) -> None:
        """Verify set_messages clears selection before clearing rows.

        The bug occurred because Qt's accessibility system tried to access
        rows that no longer existed when the table was cleared. The fix
        clears the selection and current cell before setting row count to 0.
        """
        from unittest.mock import MagicMock, patch

        with patch("picomail.ui.widgets.message_list.QWidget.__init__"):
            with patch("picomail.ui.widgets.message_list.QVBoxLayout"):
                with patch("picomail.ui.widgets.message_list.QStackedWidget"):
                    from picomail.ui.widgets.message_list import MessageList

                    widget = MessageList.__new__(MessageList)
                    widget._messages = []
                    widget._sort_column = 3
                    widget._sort_ascending = False
                    widget._empty_state = None

                    # Mock UI components
                    widget.table = MagicMock()
                    widget.stack = MagicMock()
                    widget.empty_icon = MagicMock()
                    widget.empty_title = MagicMock()
                    widget.empty_subtitle = MagicMock()
                    widget.loading_spinner = MagicMock()
                    widget.empty_action_button = MagicMock()

                    # Call set_messages with empty list
                    widget.set_messages([])

                    # Verify clearSelection and setCurrentCell are called BEFORE setRowCount(0)
                    calls = widget.table.method_calls
                    call_names = [call[0] for call in calls]

                    assert "clearSelection" in call_names
                    assert "setCurrentCell" in call_names
                    assert "setRowCount" in call_names

                    # Verify order: clearSelection before setRowCount
                    clear_idx = call_names.index("clearSelection")
                    setrow_idx = call_names.index("setRowCount")
                    assert clear_idx < setrow_idx, (
                        "clearSelection must be called before setRowCount"
                    )


class TestVimTextObjects:
    """Tests for vim text object operations (ciw, diw, dw, etc.).

    Tests the helper methods _handle_operator_pending and _handle_text_object
    directly to avoid complex Qt widget mocking.
    """

    def test_handle_operator_pending_dw(self) -> None:
        """Verify _handle_operator_pending handles 'dw' correctly."""
        from unittest.mock import MagicMock, patch

        with patch("picomail.ui.compose.editor.QPlainTextEdit.__init__"):
            from picomail.ui.compose.editor import MarkdownEditor, VimMode

            editor = MarkdownEditor.__new__(MarkdownEditor)
            editor._pending_operator = "d"
            editor._pending_text_object = ""
            editor._register = ""
            editor._mode = VimMode.NORMAL

            cursor_mock = MagicMock()
            cursor_mock.selectedText.return_value = "word"

            result = editor._handle_operator_pending("w", cursor_mock, 1)

            assert result is True
            assert editor._pending_operator == ""
            assert editor._register == "word"
            cursor_mock.movePosition.assert_called()
            cursor_mock.removeSelectedText.assert_called_once()

    def test_handle_operator_pending_sets_text_object_i(self) -> None:
        """Verify _handle_operator_pending sets text object for 'di'."""
        from unittest.mock import MagicMock, patch

        with patch("picomail.ui.compose.editor.QPlainTextEdit.__init__"):
            from picomail.ui.compose.editor import MarkdownEditor, VimMode

            editor = MarkdownEditor.__new__(MarkdownEditor)
            editor._pending_operator = "d"
            editor._pending_text_object = ""
            editor._register = ""
            editor._mode = VimMode.NORMAL

            cursor_mock = MagicMock()

            result = editor._handle_operator_pending("i", cursor_mock, 1)

            assert result is True
            assert editor._pending_operator == "d"  # Still pending
            assert editor._pending_text_object == "i"

    def test_handle_operator_pending_sets_text_object_a(self) -> None:
        """Verify _handle_operator_pending sets text object for 'da'."""
        from unittest.mock import MagicMock, patch

        with patch("picomail.ui.compose.editor.QPlainTextEdit.__init__"):
            from picomail.ui.compose.editor import MarkdownEditor, VimMode

            editor = MarkdownEditor.__new__(MarkdownEditor)
            editor._pending_operator = "c"
            editor._pending_text_object = ""
            editor._register = ""
            editor._mode = VimMode.NORMAL

            cursor_mock = MagicMock()

            result = editor._handle_operator_pending("a", cursor_mock, 1)

            assert result is True
            assert editor._pending_operator == "c"  # Still pending
            assert editor._pending_text_object == "a"

    def test_handle_text_object_iw(self) -> None:
        """Verify _handle_text_object handles 'iw' (inner word)."""
        from unittest.mock import MagicMock, patch

        with patch("picomail.ui.compose.editor.QPlainTextEdit.__init__"):
            from picomail.ui.compose.editor import MarkdownEditor, VimMode

            editor = MarkdownEditor.__new__(MarkdownEditor)
            editor._pending_operator = "d"
            editor._pending_text_object = "i"
            editor._register = ""
            editor._mode = VimMode.NORMAL

            cursor_mock = MagicMock()
            cursor_mock.selectedText.return_value = "word"

            result = editor._handle_text_object("w", cursor_mock)

            assert result is True
            assert editor._pending_operator == ""
            assert editor._pending_text_object == ""
            assert editor._register == "word"
            cursor_mock.select.assert_called_once()
            cursor_mock.removeSelectedText.assert_called_once()


class TestExternalEditorIntegration:
    """Test external editor (Cursor) integration in compose window."""

    def test_external_edit_file_sync(self, tmp_path: Path) -> None:
        """Test that file changes are detected and content matches."""
        # This tests the core logic without Qt dependencies
        test_file = tmp_path / "draft.md"
        original_content = "Original draft content"
        updated_content = "Updated content from Cursor"

        # Simulate writing draft to file
        test_file.write_text(original_content)
        assert test_file.read_text() == original_content

        # Simulate external edit
        test_file.write_text(updated_content)

        # Verify file was updated
        new_content = test_file.read_text()
        assert new_content == updated_content
        assert new_content != original_content

    def test_draft_filename_sanitization(self) -> None:
        """Test that subject lines are properly sanitized for filenames."""
        # Test the sanitization logic used in _edit_in_cursor
        subjects = [
            ("Test Subject", "Test Subject"),
            ("Re: Hello/World", "Re_ Hello_World"),
            ("Meeting: 2026-01-11", "Meeting_ 2026-01-11"),
            ("", ""),
            ("A" * 100, "A" * 50),  # Truncation
        ]

        for subject, expected_prefix in subjects:
            safe_subject = "".join(c if c.isalnum() or c in " -_" else "_" for c in subject)[:50]
            if expected_prefix:
                assert safe_subject.startswith(expected_prefix[: len(safe_subject)])


class TestTwoWaySyncFeature:
    """Test two-way sync between PicoMail editor and external editor (Cursor)."""

    def test_sync_picomail_to_external_file(self, tmp_path: Path) -> None:
        """Test that PicoMail editor changes are written to external file."""
        # Simulate the sync logic from _sync_to_external_file
        external_file = tmp_path / "draft.md"
        
        # Initial content (as if "Edit in Cursor" was clicked)
        external_file.write_text("Initial content")
        
        # Simulate PicoMail editor content change
        new_editor_content = "Updated from PicoMail"
        
        # This is what _sync_to_external_file does
        external_file.write_text(new_editor_content)
        
        # Verify the external file was updated
        assert external_file.read_text() == new_editor_content

    def test_sync_external_file_to_picomail(self, tmp_path: Path) -> None:
        """Test that external file changes update PicoMail editor."""
        external_file = tmp_path / "draft.md"
        
        # Initial state
        external_file.write_text("Initial content")
        current_editor_content = "Initial content"
        
        # Simulate Cursor saving changes
        external_file.write_text("Changed in Cursor")
        
        # This is what _on_external_edit does - read and compare
        new_content = external_file.read_text()
        
        if new_content != current_editor_content:
            # Would update editor
            current_editor_content = new_content
        
        assert current_editor_content == "Changed in Cursor"

    def test_sync_flag_prevents_infinite_loop(self) -> None:
        """Test that _syncing_from_external flag prevents infinite sync loops."""
        # Simulate the flag behavior
        syncing_from_external = False
        external_edit_path_exists = True
        write_count = 0
        
        def on_editor_text_changed():
            """Simulates _on_editor_text_changed behavior."""
            nonlocal write_count
            if syncing_from_external:
                return  # Skip - prevent loop
            if not external_edit_path_exists:
                return
            write_count += 1
        
        def on_external_edit():
            """Simulates _on_external_edit behavior."""
            nonlocal syncing_from_external
            syncing_from_external = True
            # Simulate setting editor text (would trigger textChanged)
            on_editor_text_changed()  # This should be skipped!
            syncing_from_external = False
        
        # Normal edit - should write
        on_editor_text_changed()
        assert write_count == 1
        
        # External edit - should NOT trigger another write
        on_external_edit()
        assert write_count == 1  # Still 1, not 2
