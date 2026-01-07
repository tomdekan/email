"""Storage layer for PicoMail."""

from picomail.core.storage.database import Database
from picomail.core.storage.maildir import MaildirStorage

__all__ = ["Database", "MaildirStorage"]
