"""System tray integration with thread-safe callbacks.

pystray runs its own loop on a background thread. Its menu handlers only push
callables onto :class:`UiDispatcher`; they never call Tk directly.
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable

from ..core.logging_setup import get_logger
from ..utils.paths import resource_path

ICON_FILE = "frp_gui_icon.ico"


def load_icon_image():
    """Return a PIL image for the tray, or None if Pillow is unavailable."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    try:
        path = resource_path(ICON_FILE)
        with Image.open(path) as img:
            return img.convert("RGBA").copy()
    except (OSError, ValueError) as exc:
        get_logger().warning("Tray icon load failed: %s", exc)
    image = Image.new("RGBA", (64, 64), (33, 150, 243, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle((14, 10, 50, 22), fill="white")
    draw.rectangle((14, 22, 26, 54), fill="white")
    draw.rectangle((14, 38, 46, 50), fill="white")
    return image


class TrayIcon:
    def __init__(
        self,
        root: tk.Misc,
        post: Callable[..., None],
        *,
        on_restore: Callable[[], None],
        on_start: Callable[[], None],
        on_stop: Callable[[], None],
        on_quit: Callable[[], None],
    ):
        self.root = root
        self._post = post
        self._on_restore = on_restore
        self._on_start = on_start
        self._on_stop = on_stop
        self._on_quit = on_quit
        self._icon = None
        self._available = False
        self._started = False
        self._title = "FRP-Gui"
        self._status = "Stopped"

    @property
    def available(self) -> bool:
        return self._available

    def start(self) -> bool:
        try:
            import pystray
        except ImportError:
            get_logger().info("pystray is not installed; tray disabled")
            return False
        image = load_icon_image()
        if image is None:
            get_logger().warning("Pillow is not installed; tray disabled")
            return False

        def restore(_icon=None, _item=None):
            self._post(self._on_restore)

        def start_frpc(_icon=None, _item=None):
            self._post(self._on_start)

        def stop_frpc(_icon=None, _item=None):
            self._post(self._on_stop)

        def quit_app(_icon=None, _item=None):
            self._post(self._on_quit)

        menu = pystray.Menu(
            pystray.MenuItem("Restore", restore, default=True),
            pystray.MenuItem("Start FRPC", start_frpc),
            pystray.MenuItem("Stop FRPC", stop_frpc),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Exit", quit_app),
        )
        self._icon = pystray.Icon("frp_gui", image, self._title, menu)
        self._available = True
        try:
            # run_detached is thread-safe and does not swallow the Tk loop.
            self._icon.run_detached()
            self._started = True
        except Exception as exc:  # pystray backends raise platform-specific errors
            get_logger().warning("Tray icon failed to start: %s", exc)
            self._available = False
            return False
        return True

    def set_status(self, status: str) -> None:
        self._status = status
        if self._icon is not None:
            try:
                self._icon.title = f"{self._title} — {status}"
            except Exception as exc:
                get_logger().debug("Cannot update tray title: %s", exc)

    def notify(self, message: str, title: str | None = None) -> None:
        if self._icon is None:
            return
        try:
            self._icon.notify(message, title or self._title)
        except Exception as exc:
            get_logger().debug("Tray notification failed: %s", exc)

    def stop(self) -> None:
        if self._icon is None:
            return
        try:
            self._icon.stop()
        except Exception as exc:
            get_logger().debug("Tray stop failed: %s", exc)
        finally:
            self._icon = None
            self._started = False
