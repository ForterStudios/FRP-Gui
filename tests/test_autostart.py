from __future__ import annotations

import sys
from pathlib import Path

import pytest

from frp_gui.core import autostart


def test_build_command_frozen(monkeypatch, tmp_path: Path):
    exe = tmp_path / "FRPGui.exe"
    exe.write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    command = autostart.build_command(frozen=True)
    assert str(exe) in command
    assert command.endswith(autostart.STARTUP_FLAG)


def test_build_command_python_uses_pythonw_and_quotes(monkeypatch, tmp_path: Path):
    folder = tmp_path / "Program Files" / "FRP Gui"
    folder.mkdir(parents=True)
    python = folder / "python.exe"
    pythonw = folder / "pythonw.exe"
    script = folder / "FRPGui.py"
    for path in (python, pythonw, script):
        path.write_text("", encoding="utf-8")
    command = autostart.build_command(frozen=False, python_exe=python, script=script)
    assert "pythonw.exe" in command
    assert f'"{script}"' in command
    assert autostart.STARTUP_FLAG in command


def test_verify_reports_missing_files(tmp_path: Path):
    ok, message = autostart.verify(f'"{tmp_path / "nope.exe"}"')
    assert not ok
    assert "not found" in message.lower()


def test_verify_accepts_existing(tmp_path: Path):
    exe = tmp_path / "FRPGui.exe"
    exe.write_text("", encoding="utf-8")
    ok, _ = autostart.verify(f'"{exe}" --startup')
    assert ok


@pytest.mark.skipif(sys.platform != "win32", reason="registry test")
def test_registry_roundtrip(monkeypatch, tmp_path: Path):
    exe = tmp_path / "FRPGui.exe"
    exe.write_text("", encoding="utf-8")
    original = autostart.read_command()
    try:
        autostart.enable(f'"{exe}" --startup')
        assert autostart.is_enabled()
        assert str(exe) in autostart.read_command()
        autostart.disable()
        assert not autostart.is_enabled()
    finally:
        if original:
            autostart.enable(original)
        else:
            try:
                autostart.disable()
            except autostart.AutostartError:
                pass


def test_unsupported_platform(monkeypatch):
    monkeypatch.setattr(autostart.os, "name", "posix")
    status = autostart.status()
    assert status.supported is False
    with pytest.raises(autostart.AutostartError):
        autostart.enable()
