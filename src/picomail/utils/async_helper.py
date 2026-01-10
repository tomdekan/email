"""Async helpers for Qt/asyncio integration."""

from __future__ import annotations

import asyncio
import functools
from typing import Any, Callable, Coroutine, TypeVar

import structlog
from PySide6.QtCore import QObject, QTimer, Signal

logger = structlog.get_logger()

T = TypeVar("T")


def run_async(coro: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
    """Run a coroutine in the Qt event loop.

    This ensures the coroutine runs properly with qasync integration.

    Args:
        coro: Coroutine to run

    Returns:
        Task object
    """
    loop = asyncio.get_event_loop()
    task = loop.create_task(coro)

    # Add error logging
    def log_exception(t: asyncio.Task) -> None:
        if t.cancelled():
            return
        exc = t.exception()
        if exc:
            logger.error("Async task failed", error=str(exc), exc_info=exc)

    task.add_done_callback(log_exception)
    return task


class AsyncRunner(QObject):
    """Helper class for running async operations from Qt.

    Provides signals for completion and error handling.
    """

    finished = Signal(object)  # Result
    error = Signal(str)  # Error message

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._task: asyncio.Task | None = None

    def run(self, coro: Coroutine[Any, Any, T]) -> None:
        """Run a coroutine and emit signals on completion.

        Args:
            coro: Coroutine to run
        """
        self._task = run_async(self._run_and_emit(coro))

    async def _run_and_emit(self, coro: Coroutine[Any, Any, T]) -> None:
        """Run coroutine and emit appropriate signal."""
        try:
            result = await coro
            self.finished.emit(result)
        except Exception as e:
            logger.error("AsyncRunner task failed", error=str(e))
            self.error.emit(str(e))

    def cancel(self) -> None:
        """Cancel the running task."""
        if self._task and not self._task.done():
            self._task.cancel()


def async_slot(func: Callable[..., Coroutine]) -> Callable[..., None]:
    """Decorator to make an async method work as a Qt slot.

    Usage:
        @async_slot
        async def my_slot(self):
            await some_async_operation()

    Args:
        func: Async function to wrap

    Returns:
        Wrapper function that can be used as a Qt slot
    """

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return run_async(func(*args, **kwargs))

    return wrapper


def run_in_thread(func: Callable[..., T]) -> Callable[..., "asyncio.Future[T]"]:
    """Run a blocking function in a thread pool.

    Use this to run CPU-bound or blocking I/O operations without
    blocking the Qt event loop.

    Usage:
        result = await run_in_thread(blocking_function)(arg1, arg2)
    """
    @functools.wraps(func)
    def wrapper(*args, **kwargs) -> asyncio.Future[T]:
        loop = asyncio.get_event_loop()
        return loop.run_in_executor(None, functools.partial(func, *args, **kwargs))
    return wrapper


class PeriodicTask:
    """Run an async function periodically.

    Uses QTimer to trigger periodic execution.
    """

    def __init__(
        self,
        interval_ms: int,
        callback: Callable[[], Coroutine],
        parent: QObject | None = None,
    ) -> None:
        """Initialize periodic task.

        Args:
            interval_ms: Interval in milliseconds
            callback: Async callback to run
            parent: Parent QObject for timer
        """
        self._callback = callback
        self._timer = QTimer(parent)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self._on_timeout)
        self._running = False

    def start(self) -> None:
        """Start periodic execution."""
        if not self._running:
            self._running = True
            self._timer.start()
            # Run immediately
            self._on_timeout()

    def stop(self) -> None:
        """Stop periodic execution."""
        self._running = False
        self._timer.stop()

    def _on_timeout(self) -> None:
        """Handle timer timeout."""
        if self._running:
            run_async(self._callback())
