"""UI widgets for PicoMail."""

from picomail.ui.widgets.folder_tree import FolderTree
from picomail.ui.widgets.message_list import MessageList
from picomail.ui.widgets.message_view import MessageView
from picomail.ui.widgets.toast import Toast, ToastManager, ToastType

__all__ = [
    "FolderTree",
    "MessageList",
    "MessageView",
    "Toast",
    "ToastManager",
    "ToastType",
]
