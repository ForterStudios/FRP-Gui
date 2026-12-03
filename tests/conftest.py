from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Keep tests away from the real user profile settings directory.
os.environ.setdefault("FRP_GUI_DATA_DIR", str(ROOT / ".pytest-data"))


@pytest.fixture(scope="session")
def tk_session():
    """One Tcl/Tk interpreter for all UI tests.

    Creating and destroying many ``tk.Tk()`` instances inside one process
    intermittently corrupts Tcl's library initialization
    (``invalid command name tcl_findLibrary``). A single long-lived root with
    short-lived ``Toplevel`` windows avoids that entirely and is also faster.
    """
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"No display available: {exc}")
    root.withdraw()
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


@pytest.fixture()
def tk_window(tk_session):
    """A fresh top-level window that the application can treat as its root."""
    import tkinter as tk

    window = tk.Toplevel(tk_session)
    window.withdraw()
    window.report_callback_exception = lambda *exc_info: None
    yield window
    try:
        window.destroy()
    except tk.TclError:
        pass
