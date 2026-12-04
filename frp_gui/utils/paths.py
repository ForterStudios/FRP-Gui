"""Filesystem locations for FRP-Gui 1.4.

Settings, logs and backups must survive a change of the current working
directory, a PyInstaller one-file launch and a read-only installation folder.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "FRP-Gui"
APP_DIR_NAME = "FRP-Gui"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """Directory containing the application (not the CWD)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    # frp_gui/utils/paths.py -> frp_gui -> project root
    return Path(__file__).resolve().parents[2]


def resource_path(relative_path: str) -> str:
    """Resolve a bundled read-only resource (works with PyInstaller)."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return str(Path(base) / relative_path)
    return str(app_dir() / relative_path)


def _portable_marker() -> Path:
    return app_dir() / "portable.txt"


def is_portable() -> bool:
    if os.environ.get("FRP_GUI_PORTABLE", "").strip() in {"1", "true", "yes"}:
        return True
    return _portable_marker().is_file()


def data_dir() -> Path:
    """Persistent per-user directory for settings, logs and backups.

    Override with FRP_GUI_DATA_DIR. Portable mode keeps data next to the app.
    """
    override = os.environ.get("FRP_GUI_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if is_portable():
        return app_dir() / "data"
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / APP_DIR_NAME
        return Path.home() / "AppData" / "Roaming" / APP_DIR_NAME
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / APP_DIR_NAME.lower()
    return Path.home() / ".config" / APP_DIR_NAME.lower()


def ensure_data_dir() -> Path:
    path = data_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_dir() -> Path:
    path = ensure_data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def backups_dir() -> Path:
    path = ensure_data_dir() / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def bin_dir() -> Path:
    """Where downloaded frpc binaries are kept.

    Always under the persistent data root, which already resolves to the app
    folder in portable mode. Keeping binaries out of the (possibly read-only)
    install directory also avoids needing admin rights to update them.
    """
    path = ensure_data_dir() / "bin"
    path.mkdir(parents=True, exist_ok=True)
    return path


def bin_binary_path(name: str | None = None) -> Path:
    binary = name or ("frpc.exe" if os.name == "nt" else "frpc")
    return bin_dir() / binary


def default_settings_path() -> Path:
    return ensure_data_dir() / "settings.json"


def legacy_settings_candidates() -> list[Path]:
    """Settings written by FRP-Gui <= 1.3 (relative to the CWD or the app)."""
    candidates: list[Path] = []
    seen: set[str] = set()
    for raw in (
        Path.cwd() / "frp_gui_config.json",
        app_dir() / "frp_gui_config.json",
        Path(sys.argv[0]).resolve().parent / "frp_gui_config.json"
        if sys.argv and sys.argv[0]
        else None,
    ):
        if raw is None:
            continue
        try:
            resolved = raw.resolve()
        except OSError:
            continue
        key = str(resolved).lower()
        if key not in seen and resolved.is_file():
            seen.add(key)
            candidates.append(resolved)
    return candidates


def start_in_dir() -> Path:
    return app_dir()
