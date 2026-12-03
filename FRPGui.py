#!/usr/bin/env python3
"""FRP-Gui 1.4 — entry point kept for compatibility.

Running ``python FRPGui.py`` works exactly like before; the implementation now
lives in the ``frp_gui`` package.
"""

from __future__ import annotations

import os
import sys

# Allow launching from any working directory (shortcuts, Task Scheduler, Run key).
_APP_DIR = os.path.dirname(os.path.abspath(__file__))
if _APP_DIR not in sys.path:
    sys.path.insert(0, _APP_DIR)

from frp_gui.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
