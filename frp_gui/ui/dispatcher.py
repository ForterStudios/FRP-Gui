"""Main-thread marshalling for worker threads.

Tkinter must only be touched from the thread that created the interpreter.
Worker threads (frpc reader, tray, HTTP, discovery) call ``post`` which only
enqueues a callable; the Tk event loop drains the queue on the main thread.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from typing import Any, Callable


class UiDispatcher:
    def __init__(self, root: tk.Misc, interval_ms: int = 50):
        self._root = root
        self._queue: "queue.Queue[tuple[Callable[..., Any], tuple, dict]]" = queue.Queue()
        self._interval = max(10, int(interval_ms))
        self._after_id: str | None = None
        self._closed = False
        self._thread_id = threading.get_ident()

    @property
    def is_main_thread(self) -> bool:
        return threading.get_ident() == self._thread_id

    def post(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        """Thread-safe: run ``func`` on the Tk main thread."""
        if self._closed:
            return
        self._queue.put((func, args, kwargs))

    def start(self) -> None:
        self._schedule()

    def _schedule(self) -> None:
        if self._closed:
            return
        try:
            self._after_id = self._root.after(self._interval, self._drain)
        except tk.TclError:
            self._closed = True

    def _drain(self) -> None:
        self._after_id = None
        if self._closed:
            return
        while True:
            try:
                func, args, kwargs = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                func(*args, **kwargs)
            except Exception:
                # A failed UI callback must not kill the pump; log and continue.
                from ..core.logging_setup import get_logger

                get_logger().exception("UI callback failed")
        self._schedule()

    def close(self) -> None:
        self._closed = True
        if self._after_id is not None:
            try:
                self._root.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        # Drop anything still queued so destroyed widgets are never touched.
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
