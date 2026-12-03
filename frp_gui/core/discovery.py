"""Auto-discovery of frpc binaries and TOML configuration files.

Scanning is bounded (depth + entry count + time budget) so it stays fast on
big drives and never blocks the UI thread for long; callers run it in a worker.
"""

from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

EXE_NAMES = ("frpc.exe", "frpc")
CONFIG_NAMES = ("frpc.toml", "frpc.ini", "frps.toml")
SKIP_DIRS = {
    "$recycle.bin", "system volume information", "windows", "winsxs",
    "node_modules", ".git", ".venv", "venv", "__pycache__", "appdata",
    "programdata", "temp", "tmp",
}


@dataclass
class DiscoveryResult:
    executables: list[Path] = field(default_factory=list)
    configs: list[Path] = field(default_factory=list)
    scanned_dirs: int = 0
    elapsed: float = 0.0
    truncated: bool = False


def find_on_path(name: str) -> Path | None:
    found = shutil.which(name)
    return Path(found) if found else None


def _candidate_roots(extra: list[Path] | None = None) -> list[Path]:
    roots: list[Path] = []
    if extra:
        roots.extend(extra)
    roots.append(Path.cwd())
    app_root = Path(__file__).resolve().parents[2]
    roots.append(app_root)
    roots.append(app_root.parent)
    if os.name == "nt":
        for env_name in ("USERPROFILE", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)"):
            value = os.environ.get(env_name)
            if value:
                roots.append(Path(value))
        roots.append(Path.home() / "Downloads")
        roots.append(Path.home() / "Desktop")
    else:
        roots.append(Path.home())
        roots.append(Path("/usr/local/bin"))
        roots.append(Path("/opt"))
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        try:
            resolved = root.resolve()
        except OSError:
            continue
        key = str(resolved).lower()
        if key not in seen and resolved.is_dir():
            seen.add(key)
            unique.append(resolved)
    return unique


def discover(
    *,
    extra_roots: list[str | Path] | None = None,
    max_depth: int = 3,
    max_dirs: int = 4000,
    time_budget: float = 4.0,
) -> DiscoveryResult:
    started = time.monotonic()
    result = DiscoveryResult()
    seen_exe: set[str] = set()
    seen_cfg: set[str] = set()

    for name in EXE_NAMES:
        found = find_on_path(name)
        if found and str(found).lower() not in seen_exe:
            seen_exe.add(str(found).lower())
            result.executables.append(found)

    extras = [Path(p) for p in (extra_roots or [])]
    roots = _candidate_roots(extras)
    queue: list[tuple[Path, int]] = [(root, 0) for root in roots]
    visited: set[str] = set()

    while queue:
        if time.monotonic() - started > time_budget or result.scanned_dirs >= max_dirs:
            result.truncated = True
            break
        directory, depth = queue.pop(0)
        key = str(directory).lower()
        if key in visited:
            continue
        visited.add(key)
        result.scanned_dirs += 1
        try:
            entries = list(os.scandir(directory))
        except (PermissionError, OSError):
            continue
        for entry in entries:
            try:
                if entry.is_file(follow_symlinks=False):
                    lowered = entry.name.lower()
                    if lowered in EXE_NAMES:
                        path = Path(entry.path)
                        if str(path).lower() not in seen_exe:
                            seen_exe.add(str(path).lower())
                            result.executables.append(path)
                    elif lowered.endswith(".toml"):
                        path = Path(entry.path)
                        if str(path).lower() not in seen_cfg:
                            seen_cfg.add(str(path).lower())
                            result.configs.append(path)
                elif entry.is_dir(follow_symlinks=False) and depth < max_depth:
                    if entry.name.lower() in SKIP_DIRS or entry.name.startswith("."):
                        continue
                    queue.append((Path(entry.path), depth + 1))
            except OSError:
                continue

    def sort_key(path: Path) -> tuple[int, str]:
        # Prefer shallow, short paths (typically the portable app folder).
        return (len(path.parts), str(path).lower())

    result.executables.sort(key=sort_key)
    result.configs.sort(key=lambda p: (p.name.lower() != "frpc.toml", sort_key(p)))
    result.elapsed = time.monotonic() - started
    return result
