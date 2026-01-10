"""Toast notification widget for non-blocking feedback."""

from __future__ import annotations

from enum import Enum, auto
from typing import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)


class ToastType(Enum):
    """Toast notification types."""

    INFO = auto()
    SUCCESS = auto()
    WARNING = auto()
    ERROR = auto()


class Toast(QFrame):
    """A single toast notification.

    Displays a message with optional action button.
    Auto-dismisses after a configurable duration.
    """

    closed = Signal()

    # Duration in milliseconds
    DEFAULT_DURATION = 5000
    ANIMATION_DURATION = 200

    # Colors for different toast types
    COLORS = {
        ToastType.INFO: ("#3b82f6", "#1e3a5f"),  # Blue
        ToastType.SUCCESS: ("#22c55e", "#14532d"),  # Green
        ToastType.WARNING: ("#f59e0b", "#78350f"),  # Amber
        ToastType.ERROR: ("#ef4444", "#7f1d1d"),  # Red
    }

    def __init__(
        self,
        message: str,
        toast_type: ToastType = ToastType.INFO,
        duration: int = DEFAULT_DURATION,
        action_text: str | None = None,
        action_callback: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)

        self._message = message
        self._type = toast_type
        self._duration = duration
        self._action_callback = action_callback

        self._setup_ui(action_text)
        self._setup_timer()
        self._setup_style()

    def _setup_ui(self, action_text: str | None) -> None:
        """Set up the toast UI."""
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)

        # Message label
        self._message_label = QLabel(self._message)
        self._message_label.setWordWrap(True)
        self._message_label.setMaximumWidth(300)
        font = QFont()
        font.setPointSize(13)
        self._message_label.setFont(font)
        layout.addWidget(self._message_label, 1)

        # Action button (optional)
        if action_text and self._action_callback:
            self._action_button = QPushButton(action_text)
            self._action_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._action_button.clicked.connect(self._on_action_clicked)
            layout.addWidget(self._action_button)

        # Close button
        self._close_button = QPushButton("\u00d7")  # ×
        self._close_button.setFixedSize(24, 24)
        self._close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_button.clicked.connect(self.dismiss)
        layout.addWidget(self._close_button)

        self.adjustSize()
        self.setMinimumWidth(250)

    def _setup_style(self) -> None:
        """Apply styling based on toast type."""
        accent, dark = self.COLORS[self._type]

        self.setStyleSheet(f"""
            Toast {{
                background-color: {dark};
                border: 1px solid {accent};
                border-left: 4px solid {accent};
                border-radius: 8px;
            }}
            QLabel {{
                color: #ffffff;
                background: transparent;
            }}
            QPushButton {{
                background-color: {accent};
                color: white;
                border: none;
                border-radius: 4px;
                padding: 6px 12px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: {accent}cc;
            }}
            QPushButton[text="\u00d7"] {{
                background-color: transparent;
                color: #888;
                font-size: 16px;
                padding: 0;
            }}
            QPushButton[text="\u00d7"]:hover {{
                color: #fff;
            }}
        """)

    def _setup_timer(self) -> None:
        """Set up auto-dismiss timer."""
        if self._duration > 0:
            self._timer = QTimer(self)
            self._timer.setSingleShot(True)
            self._timer.setInterval(self._duration)
            self._timer.timeout.connect(self.dismiss)
            self._timer.start()

    def _on_action_clicked(self) -> None:
        """Handle action button click."""
        if self._action_callback:
            self._action_callback()
        self.dismiss()

    def dismiss(self) -> None:
        """Dismiss the toast with animation."""
        # Stop timer if running
        if hasattr(self, "_timer") and self._timer.isActive():
            self._timer.stop()

        # Animate out
        self._animate_out()

    def _animate_out(self) -> None:
        """Animate toast sliding out."""
        animation = QPropertyAnimation(self, b"pos", self)
        animation.setDuration(self.ANIMATION_DURATION)
        animation.setStartValue(self.pos())
        animation.setEndValue(QPoint(self.pos().x() + self.width() + 20, self.pos().y()))
        animation.setEasingCurve(QEasingCurve.Type.InCubic)
        animation.finished.connect(self._on_animation_finished)
        animation.start()
        self._out_animation = animation  # Keep reference

    def _on_animation_finished(self) -> None:
        """Clean up after animation."""
        self.closed.emit()
        self.deleteLater()

    def show_animated(self, target_pos: QPoint) -> None:
        """Show toast with slide-in animation."""
        # Start off-screen to the right
        start_pos = QPoint(target_pos.x() + self.width() + 20, target_pos.y())
        self.move(start_pos)
        self.show()

        # Animate to target position
        animation = QPropertyAnimation(self, b"pos", self)
        animation.setDuration(self.ANIMATION_DURATION)
        animation.setStartValue(start_pos)
        animation.setEndValue(target_pos)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.start()
        self._in_animation = animation  # Keep reference


class ToastManager:
    """Manages toast notifications for a window.

    Handles positioning, stacking, and lifecycle of toasts.
    """

    # Spacing between stacked toasts
    TOAST_SPACING = 10
    TOAST_MARGIN = 20
    MAX_VISIBLE = 3

    def __init__(self, parent: QWidget) -> None:
        self._parent = parent
        self._toasts: list[Toast] = []

    def show_toast(
        self,
        message: str,
        toast_type: ToastType = ToastType.INFO,
        duration: int = Toast.DEFAULT_DURATION,
        action_text: str | None = None,
        action_callback: Callable[[], None] | None = None,
    ) -> Toast:
        """Show a new toast notification.

        Args:
            message: The message to display
            toast_type: Type of toast (affects styling)
            duration: Auto-dismiss duration in ms (0 = no auto-dismiss)
            action_text: Optional action button text
            action_callback: Optional callback for action button

        Returns:
            The created Toast instance
        """
        # Limit visible toasts
        while len(self._toasts) >= self.MAX_VISIBLE:
            oldest = self._toasts[0]
            oldest.dismiss()

        toast = Toast(
            message=message,
            toast_type=toast_type,
            duration=duration,
            action_text=action_text,
            action_callback=action_callback,
            parent=None,  # Top-level window
        )

        toast.closed.connect(lambda: self._on_toast_closed(toast))
        self._toasts.append(toast)

        # Position and show
        pos = self._calculate_position(toast)
        toast.show_animated(pos)

        return toast

    def show_info(self, message: str, **kwargs) -> Toast:
        """Show an info toast."""
        return self.show_toast(message, ToastType.INFO, **kwargs)

    def show_success(self, message: str, **kwargs) -> Toast:
        """Show a success toast."""
        return self.show_toast(message, ToastType.SUCCESS, **kwargs)

    def show_warning(self, message: str, **kwargs) -> Toast:
        """Show a warning toast."""
        return self.show_toast(message, ToastType.WARNING, **kwargs)

    def show_error(self, message: str, **kwargs) -> Toast:
        """Show an error toast."""
        return self.show_toast(message, ToastType.ERROR, **kwargs)

    def show_undo(
        self,
        message: str,
        undo_callback: Callable[[], None],
        duration: int = 8000,
    ) -> Toast:
        """Show a toast with an Undo action button.

        Args:
            message: The message to display
            undo_callback: Callback when Undo is clicked
            duration: Duration before auto-dismiss (longer for undo actions)

        Returns:
            The created Toast instance
        """
        return self.show_toast(
            message=message,
            toast_type=ToastType.INFO,
            duration=duration,
            action_text="Undo",
            action_callback=undo_callback,
        )

    def _calculate_position(self, toast: Toast) -> QPoint:
        """Calculate position for a new toast."""
        parent_rect = self._parent.geometry()

        # Start from bottom-right corner
        x = parent_rect.right() - toast.width() - self.TOAST_MARGIN
        y = parent_rect.bottom() - toast.height() - self.TOAST_MARGIN

        # Stack above existing toasts
        for existing_toast in self._toasts:
            if existing_toast is not toast and existing_toast.isVisible():
                y -= existing_toast.height() + self.TOAST_SPACING

        return QPoint(x, y)

    def _on_toast_closed(self, toast: Toast) -> None:
        """Handle toast closure."""
        if toast in self._toasts:
            self._toasts.remove(toast)
            # Reposition remaining toasts
            self._reposition_toasts()

    def _reposition_toasts(self) -> None:
        """Reposition all visible toasts after one closes."""
        parent_rect = self._parent.geometry()

        y = parent_rect.bottom() - self.TOAST_MARGIN

        for toast in reversed(self._toasts):
            if toast.isVisible():
                y -= toast.height()
                x = parent_rect.right() - toast.width() - self.TOAST_MARGIN

                # Animate to new position
                animation = QPropertyAnimation(toast, b"pos", toast)
                animation.setDuration(150)
                animation.setStartValue(toast.pos())
                animation.setEndValue(QPoint(x, y))
                animation.setEasingCurve(QEasingCurve.Type.OutCubic)
                animation.start()

                # Keep reference to prevent garbage collection
                toast._reposition_animation = animation

                y -= self.TOAST_SPACING

    def dismiss_all(self) -> None:
        """Dismiss all visible toasts."""
        for toast in list(self._toasts):
            toast.dismiss()
