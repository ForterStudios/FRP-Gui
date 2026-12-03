"""Windows "Run at startup" support for script and frozen builds.

The 1.3 code registered ``sys.executable`` only, which starts a bare Python
interpreter. Here the full command line is built and stored quoted:

* frozen:        ``"C:\\path\\FRPGui.exe" --startup``
* pythonw:       ``"C:\\...\\pythonw.exe" "C:\\...\\FRPGui.py" --startup``
* python:        ``"C:\\...\\python.exe" "C:\\...\\FRPGui.py" --startup``
"""

from __future__ import annotations

import os
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_VALUE_NAME = "FRP_GUI"
STARTUP_FLAG = "--startup"


class AutostartError(Exception):
    pass


@dataclass
class AutostartStatus:
    supported: bool
    enabled: bool
    command: str = ""
    error: str = ""


def is_supported() -> bool:
    return os.name == "nt"


def _load_winreg():
    if os.name != "nt":
        return None
    import winreg  # local import keeps non-Windows imports clean

    return winreg


def entry_point_script() -> Path:
    """The FRPGui.py that should be launched at login."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    argv0 = Path(sys.argv[0]) if sys.argv and sys.argv[0] else Path("FRPGui.py")
    try:
        return argv0.resolve()
    except OSError:
        return Path(os.path.abspath(str(argv0)))


def _pythonw_for(executable: Path) -> Path:
    if executable.name.lower().startswith("pythonw"):
        return executable
    candidate = executable.with_name("pythonw.exe")
    return candidate if candidate.is_file() else executable


def build_command(frozen: bool | None = None, *, python_exe: Path | None = None,
                  script: Path | None = None, extra: str = STARTUP_FLAG) -> str:
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        target = Path(sys.executable).resolve()
        parts = [str(target)]
    else:
        exe = Path(python_exe) if python_exe else Path(sys.executable)
        exe = _pythonw_for(exe.resolve())
        script_path = Path(script) if script else entry_point_script()
        parts = [str(exe), str(script_path)]
    if extra:
        parts.append(extra)
    return subprocess_list_to_string(parts)


def subprocess_list_to_string(parts: list[str]) -> str:
    if os.name == "nt":
        return " ".join(f'"{part}"' if " " in part or "\t" in part else part for part in parts)
    return " ".join(shlex.quote(part) for part in parts)


def read_command() -> str:
    winreg = _load_winreg()
    if winreg is None:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, APP_VALUE_NAME)
            return str(value)
    except FileNotFoundError:
        return ""
    except OSError as exc:
        raise AutostartError(f"Cannot read startup entry: {exc}") from exc


def is_enabled() -> bool:
    try:
        return bool(read_command())
    except AutostartError:
        return False


def status() -> AutostartStatus:
    if not is_supported():
        return AutostartStatus(supported=False, enabled=False)
    try:
        command = read_command()
    except AutostartError as exc:
        return AutostartStatus(supported=True, enabled=False, error=str(exc))
    return AutostartStatus(supported=True, enabled=bool(command), command=command)


def enable(command: str | None = None) -> str:
    winreg = _load_winreg()
    if winreg is None:
        raise AutostartError("Startup entries are only supported on Windows")
    value = command or build_command()
    if not value.strip():
        raise AutostartError("Startup command is empty")
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, APP_VALUE_NAME, 0, winreg.REG_SZ, value)
    except OSError as exc:
        raise AutostartError(f"Cannot write startup entry: {exc}") from exc
    return value


def disable() -> None:
    winreg = _load_winreg()
    if winreg is None:
        raise AutostartError("Startup entries are only supported on Windows")
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, APP_VALUE_NAME)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise AutostartError(f"Cannot remove startup entry: {exc}") from exc


def set_enabled(enabled: bool, command: str | None = None) -> None:
    if enabled:
        enable(command)
    else:
        disable()


def verify(command: str) -> tuple[bool, str]:
    """Check that the command points at existing files."""
    parts = _split_windows(command)
    if not parts:
        return False, "Startup command is empty"
    exe = Path(parts[0].strip('"'))
    if not exe.is_file():
        return False, f"Executable not found: {exe}"
    if len(parts) > 1:
        second = parts[1].strip('"')
        if second.lower().endswith(".py") and not Path(second).is_file():
            return False, f"Script not found: {second}"
    return True, ""


def _split_windows(command: str) -> list[str]:
    import re

    return [m.group(0) for m in re.finditer(r'"[^"]*"|\S+', command)]
