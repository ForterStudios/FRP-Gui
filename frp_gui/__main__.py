"""FRP-Gui entry point.

Invoked by ``FRPGui.py`` and by the PyInstaller spec. Kept small so the same
bootstrap serves script runs, frozen runs and the ``--startup`` login launch.
"""

from __future__ import annotations

import argparse
import errno
import logging
import os
import sys
import tkinter as tk

from . import APP_TITLE
from .core.logging_setup import get_logger, setup_logging
from .core.settings import Settings
from .utils import paths


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--startup", action="store_true", help="launched at login")
    parser.add_argument("--minimized", action="store_true", help="start hidden in the tray")
    parser.add_argument("--config", default=None, help="override the TOML path")
    parser.add_argument("--version", action="store_true")
    known, _unknown = parser.parse_known_args(argv)
    return known


def _single_instance_guard() -> bool:
    """Best-effort single-instance lock on Windows (no extra dependencies)."""
    if os.name != "nt":
        return True
    try:
        import msvcrt
    except ImportError:
        return True
    lock_path = paths.ensure_data_dir() / "frp-gui.lock"
    try:
        handle = open(lock_path, "a+b")
    except OSError:
        return True
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EDEADLK, errno.EAGAIN, 13, 36):
            handle.close()
            return False
        handle.close()
        return True
    # Keep the handle alive for the process lifetime.
    global _LOCK_HANDLE
    _LOCK_HANDLE = handle
    return True


_LOCK_HANDLE = None


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.version:
        from . import VERSION

        print(f"FRP-Gui {VERSION}")
        return 0

    try:
        settings = Settings.load()
        setup_logging(settings.get_str("log_level"))
    except Exception:
        logging.basicConfig(level=logging.INFO)
        get_logger().exception("Startup settings failed; continuing with defaults")
        settings = Settings()

    if not _single_instance_guard() and "--allow-multi" not in sys.argv:
        get_logger().info("Another FRP-Gui instance is already running")
        try:
            root = tk.Tk()
            root.withdraw()
            from tkinter import messagebox

            messagebox.showinfo(APP_TITLE, "FRP-Gui is already running.")
            root.destroy()
        except tk.TclError:
            pass
        return 0

    if args.config:
        settings.set("toml_path", args.config)
    if args.minimized:
        settings.set("start_minimized", True)

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        get_logger().error("Cannot create the Tk window: %s", exc)
        try:
            from tkinter import messagebox

            messagebox.showerror(APP_TITLE, f"Cannot start the GUI: {exc}")
        except Exception:
            pass
        return 1

    # Import lazily so a Tk failure above does not pull in the whole UI stack.
    from .ui.app import FrpGuiApp

    app = FrpGuiApp(root, settings)
    root.report_callback_exception = app.report_callback_exception
    root.bind("<Unmap>", app.on_minimize)
    try:
        root.mainloop()
    finally:
        if app.tray is not None:
            app.tray.stop()
        try:
            root.destroy()
        except tk.TclError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
