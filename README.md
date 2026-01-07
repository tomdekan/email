# PicoMail

A macOS email client built with Python and PySide6.

## Features

- Blocking spell check before send
- Markdown compose with HTML preview
- Vim keybindings throughout (compose + navigation)
- External editor support
- Messages stored as files (Maildir format)
- IMAP + Gmail API support with setup wizard
- Unified inbox across accounts
- Conversation threading
- Full-text search
- Command palette (Cmd+K)
- Undo send (30-second delay)
- Native macOS notifications

## Installation

```bash
# Create virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install in development mode
pip install -e .
```

## Usage

```bash
# Run the application
picomail
```

## Development

```bash
# Install with development dependencies
pip install -e ".[dev]"

# Run tests
pytest

# Type check
mypy src/picomail

# Lint
ruff check src/picomail
```

## License

MIT
