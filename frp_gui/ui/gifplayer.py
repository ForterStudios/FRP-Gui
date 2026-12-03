"""Animated GIF widget that only touches Tk on the main thread.

1.3 created ``tk.PhotoImage`` objects inside the download thread, which is not
legal Tcl/Tk usage. Here the bytes are fetched on a worker, and every frame is
built and animated in the main thread via the dispatcher.
"""

from __future__ import annotations

import tkinter as tk

MAX_FRAMES = 200


class GifPlayer:
    def __init__(self, label: tk.Label, *, delay_ms: int = 100):
        self.label = label
        self.delay_ms = delay_ms
        self._frames: list[tk.PhotoImage] = []
        self._index = 0
        self._after_id: str | None = None
        self._stopped = False

    @property
    def has_frames(self) -> bool:
        return bool(self._frames)

    def load_bytes(self, raw: bytes) -> int:
        """Build frames. Must be called on the Tk main thread."""
        self._frames = []
        if not raw:
            return 0
        index = 0
        while index < MAX_FRAMES:
            try:
                frame = tk.PhotoImage(data=raw, format=f"gif -index {index}")
            except tk.TclError:
                break
            self._frames.append(frame)
            index += 1
        return len(self._frames)

    def start(self) -> None:
        if self._stopped or not self._frames:
            return
        self._index = 0
        self._tick()

    def _tick(self) -> None:
        if self._stopped or not self._frames:
            return
        try:
            self.label.configure(image=self._frames[self._index])
            self.label.image = self._frames[self._index]
        except tk.TclError:
            self.stop()
            return
        self._index = (self._index + 1) % len(self._frames)
        try:
            self._after_id = self.label.after(self.delay_ms, self._tick)
        except tk.TclError:
            self._after_id = None

    def stop(self) -> None:
        self._stopped = True
        if self._after_id is not None:
            try:
                self.label.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        self._frames = []

    def show_text(self, text: str) -> None:
        try:
            self.label.configure(image="", text=text)
        except tk.TclError:
            pass


def fetch_bytes(url: str, timeout: float = 10.0) -> bytes:
    """Worker-thread helper; performs no Tk calls."""
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "FRP-Gui/1.4"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()
