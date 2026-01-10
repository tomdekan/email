# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Install
pip install -e ".[dev]"

# Run application
picomail

# Tests
pytest                                    # all tests with coverage
pytest tests/test_file.py::test_name      # single test

# Type check
mypy src/picomail

# Lint and format
ruff check src/picomail
black src/picomail
```

## Architecture

PicoMail is a macOS email client with Python/PySide6. Key layers:

```
UI (PySide6)
├── MainWindow: 3-pane layout (folders, message list, message view)
├── ComposeWindow: Markdown editor with vim keybindings, HTML preview
└── Dialogs: Account setup wizard, spell check

Core
├── SyncEngine (src/picomail/core/sync/engine.py): Orchestrates sync, manages backends, emits events
├── Models (src/picomail/core/models/): Pydantic models (Message, Account, Folder, Thread)
└── Storage (src/picomail/core/storage/):
    ├── Database: SQLite with FTS5 for metadata and search
    └── Maildir: RFC 2822 message files

Backends (src/picomail/backends/)
├── AbstractBackend: Common interface for all providers
├── IMAPBackend: aioimaplib + SMTP, supports IDLE
└── GmailBackend: Google API with OAuth2
```

## Key Design Patterns

- **Metadata/content separation**: SQLite stores indexed metadata; Maildir stores full message content
- **Backend abstraction**: All providers implement `AbstractBackend`, enabling pluggable email sources
- **Async/Qt bridge**: `run_async()` and `@async_slot` in `src/picomail/utils/async_helper.py` integrate asyncio with Qt event loop
- **Credential isolation**: All credentials stored in macOS Keychain via `keyring`, per-account service names

## Important Paths

- Data: `~/Library/Application Support/PicoMail/`
- Database: `~/Library/Application Support/PicoMail/index.db`
- Mail storage: `~/Library/Application Support/PicoMail/mail/`

## Tech Stack

- **GUI**: PySide6, qasync (Qt/asyncio bridge)
- **Email**: aioimaplib (IMAP), google-api-python-client (Gmail)
- **Data**: SQLite (FTS5), Pydantic, Maildir format
- **macOS**: keyring, pyobjc, macos-notifications
