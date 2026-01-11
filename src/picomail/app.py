"""PicoMail application initialization and main window setup."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

# Suppress Qt/Skia graphics backend warnings
os.environ["QT_LOGGING_RULES"] = "*.debug=false;qt.qpa.*=false"

if TYPE_CHECKING:
    from collections.abc import Sequence

# Application metadata
APP_NAME = "PicoMail"
APP_VERSION = "0.1.0"
APP_ORG = "PicoMail"

# Data directory
def get_data_dir() -> Path:
    """Get the application data directory."""
    data_dir = Path.home() / "Library" / "Application Support" / APP_NAME
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_mail_dir() -> Path:
    """Get the Maildir storage directory."""
    mail_dir = get_data_dir() / "mail"
    mail_dir.mkdir(parents=True, exist_ok=True)
    return mail_dir


def run_app(argv: Sequence[str]) -> int:
    """Initialize and run the PicoMail application.

    Args:
        argv: Command line arguments

    Returns:
        Exit code
    """
    # Enable high DPI scaling
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(list(argv))
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName(APP_ORG)

    # Set up asyncio integration with Qt
    try:
        import qasync
        loop = qasync.QEventLoop(app)
        asyncio.set_event_loop(loop)
    except ImportError:
        # Fall back to standard event loop if qasync not available
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    # Import and create main window
    from picomail.ui.main_window import MainWindow

    window = MainWindow()
    window.show()

    # Run the event loop
    with loop:
        return loop.run_forever()
