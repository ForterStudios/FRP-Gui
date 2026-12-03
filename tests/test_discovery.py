from __future__ import annotations

from pathlib import Path

from frp_gui.core.discovery import discover, find_on_path


def test_discover_finds_local_files(tmp_path: Path):
    exe = tmp_path / "bin" / "frpc.exe"
    exe.parent.mkdir()
    exe.write_text("", encoding="utf-8")
    toml = tmp_path / "frpc.toml"
    toml.write_text("", encoding="utf-8")
    other = tmp_path / "configs" / "other.toml"
    other.parent.mkdir()
    other.write_text("", encoding="utf-8")

    result = discover(extra_roots=[tmp_path], max_depth=3, max_dirs=500, time_budget=10)
    assert exe in result.executables
    assert toml in result.configs
    assert other in result.configs
    assert result.scanned_dirs > 0


def test_discover_respects_time_budget(tmp_path: Path):
    result = discover(extra_roots=[tmp_path], max_depth=20, max_dirs=1, time_budget=10)
    assert result.truncated is True


def test_find_on_path():
    assert find_on_path("definitely-not-a-real-binary-xyz") is None
