"""Behaviour of creating a fresh configuration from the GUI."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path

import pytest

pytestmark = pytest.mark.ui


@pytest.fixture()
def fresh(tmp_path: Path, monkeypatch, tk_window):
    monkeypatch.setenv("FRP_GUI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)
    root = tk_window
    from frp_gui.core.settings import Settings
    from frp_gui.ui.app import FrpGuiApp

    settings = Settings.load()
    settings.set("toml_path", str(tmp_path / "new.toml"))
    settings.set("exe_path", str(tmp_path / "frpc.exe"))
    settings.set("server_addr", "198.51.100.7:7000")
    for flag in ("check_updates", "load_gif", "auto_detect_on_start", "config_check_on_start"):
        settings.set(flag, False)
    app = FrpGuiApp(root, settings)
    app.check_updates = lambda: None
    root.update()
    yield root, app, tmp_path / "new.toml"
    app.stop_background_loops()
    app.dispatcher.close()
    try:
        root.destroy()
    except tk.TclError:
        pass


def test_adding_first_proxy_creates_config(fresh, tmp_path):
    from frp_gui.core.models import ProxyInput

    root, app, path = fresh
    assert not path.exists()
    app._ensure_server_in_config()
    app.config.add_proxy(ProxyInput(name="first", type="tcp", local_port=8080, remote_port=18080))
    app.config.save(backups_dir=tmp_path / "backups")
    text = path.read_text(encoding="utf-8")
    assert 'serverAddr = "198.51.100.7"' in text
    assert "serverPort = 7000" in text
    assert 'name = "first"' in text


def test_existing_server_is_not_overwritten(fresh):
    root, app, path = fresh
    path.write_text(
        'serverAddr = "10.0.0.1"\nserverPort = 7000\n'
        '[[proxies]]\nname = "a"\ntype = "tcp"\nlocalPort = 1\nremotePort = 2\n',
        encoding="utf-8",
    )
    app._load_config(force=True)
    app.server_v.set("192.0.2.99:7000")
    app._ensure_server_in_config()
    app.config.save(backups_dir=None)
    text = path.read_text(encoding="utf-8")
    assert 'serverAddr = "10.0.0.1"' in text
    assert "192.0.2.99" not in text


def test_explicit_write_server_action(fresh):
    root, app, path = fresh
    path.write_text('serverAddr = "10.0.0.1"\nserverPort = 7000\n', encoding="utf-8")
    app._load_config(force=True)
    app.server_v.set("[fd00::2]:7001")
    app.write_server_to_config()
    text = path.read_text(encoding="utf-8")
    assert 'serverAddr = "fd00::2"' in text
    assert "serverPort = 7001" in text


def test_invalid_port_blocks_write(fresh, monkeypatch):
    root, app, path = fresh
    path.write_text('serverAddr = "10.0.0.1"\n', encoding="utf-8")
    app._load_config(force=True)
    app.server_v.set("host:99999")
    shown = {}
    import frp_gui.ui.app as ui_app

    monkeypatch.setattr(
        ui_app.messagebox, "showerror", lambda title, message, **kw: shown.update(m=message)
    )
    app.write_server_to_config()
    assert "99999" in shown.get("m", "") or "between" in shown.get("m", "")
    assert "99999" not in path.read_text(encoding="utf-8")
