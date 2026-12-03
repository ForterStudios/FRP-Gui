from __future__ import annotations

from pathlib import Path

import pytest

from frp_gui.utils.atomic import atomic_write_text, backup_file, prune_backups


def test_atomic_write_creates_and_replaces(tmp_path: Path):
    target = tmp_path / "frpc.toml"
    atomic_write_text(target, "a = 1\n")
    assert target.read_text(encoding="utf-8") == "a = 1\n"
    atomic_write_text(target, "a = 2\n")
    assert target.read_text(encoding="utf-8") == "a = 2\n"
    assert list(tmp_path.glob(".*.tmp")) == []


def test_atomic_write_with_backup(tmp_path: Path):
    target = tmp_path / "frpc.toml"
    target.write_text("old\n", encoding="utf-8")
    backups = tmp_path / "backups"
    backup = atomic_write_text(target, "new\n", create_backup=True, backups_dir=backups)
    assert backup is not None and backup.is_file()
    assert backup.read_text(encoding="utf-8") == "old\n"
    assert target.read_text(encoding="utf-8") == "new\n"


def test_atomic_write_keeps_original_on_failure(tmp_path: Path, monkeypatch):
    target = tmp_path / "frpc.toml"
    target.write_text("keep me\n", encoding="utf-8")

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("frp_gui.utils.atomic.os.replace", boom)
    with pytest.raises(OSError):
        atomic_write_text(target, "new\n")
    assert target.read_text(encoding="utf-8") == "keep me\n"
    assert list(tmp_path.glob(".*.tmp")) == []


def test_prune_backups(tmp_path: Path):
    folder = tmp_path / "backups"
    folder.mkdir()
    for i in range(5):
        (folder / f"frpc.2024010{i}-000000-000000.toml.bak").write_text(str(i), encoding="utf-8")
    prune_backups(folder, "frpc", ".toml", keep=2)
    assert len(list(folder.glob("frpc.*.toml.bak"))) == 2


def test_backup_missing_file_returns_none(tmp_path: Path):
    assert backup_file(tmp_path / "missing.toml", tmp_path / "b") is None
