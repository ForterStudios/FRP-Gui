"""Crash-safe file writes and configuration backups."""

from __future__ import annotations

import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path


class AtomicWriteError(OSError):
    """Raised when the destination could not be replaced atomically."""


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def backup_file(path: str | Path, backups_dir: str | Path | None = None) -> Path | None:
    """Copy an existing file to the backup directory. Returns the copy path."""
    src = Path(path)
    if not src.is_file():
        return None
    target_dir = Path(backups_dir) if backups_dir else src.parent / "backups"
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / f"{src.stem}.{_timestamp()}{src.suffix}.bak"
    try:
        shutil.copy2(src, dest)
    except OSError:
        return None
    return dest


def prune_backups(backups_dir: str | Path, stem: str, suffix: str, keep: int) -> None:
    """Keep only the newest ``keep`` backups for one logical file."""
    if keep < 0:
        return
    folder = Path(backups_dir)
    if not folder.is_dir():
        return
    pattern = f"{stem}.*{suffix}.bak"
    items = sorted(folder.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in items[keep:]:
        try:
            old.unlink()
        except OSError:
            pass


def atomic_write_text(
    path: str | Path,
    text: str,
    *,
    encoding: str = "utf-8",
    create_backup: bool = False,
    backups_dir: str | Path | None = None,
    keep_backups: int = 10,
) -> Path | None:
    """Write ``text`` to ``path`` through a temp file + ``os.replace``.

    Guarantees the destination is either the old complete content or the new
    complete content, never a truncated file. An optional timestamped backup
    of the previous version is created first.
    """
    dest = Path(path)
    parent = dest.parent
    parent.mkdir(parents=True, exist_ok=True)
    backup_path = None
    if create_backup and dest.is_file():
        backup_path = backup_file(dest, backups_dir)
        if backup_path is not None and backups_dir:
            prune_backups(backups_dir, dest.stem, dest.suffix, keep_backups)

    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, dest)
    except BaseException as exc:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        if isinstance(exc, OSError):
            raise AtomicWriteError(f"Could not write {dest}: {exc}") from exc
        raise
    return backup_path


def read_text(path: str | Path, encoding: str = "utf-8") -> str:
    return Path(path).read_text(encoding=encoding)


def quarantine_corrupt(path: str | Path, backups_dir: str | Path | None = None) -> Path | None:
    """Move an unreadable file aside so it is never silently overwritten."""
    src = Path(path)
    if not src.is_file():
        return None
    target_dir = Path(backups_dir) if backups_dir else src.parent / "backups"
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / f"{src.stem}.corrupt-{_timestamp()}{src.suffix}"
    try:
        shutil.move(str(src), str(dest))
    except OSError:
        return None
    return dest
