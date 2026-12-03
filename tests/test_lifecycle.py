"""Regression tests for the 1.3 lifecycle bugs that the UI must not reintroduce."""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.ui

BASE = """\
serverAddr = "198.51.100.1"
serverPort = 7000
[[proxies]]
name = "alpha"
type = "tcp"
localPort = 1001
remotePort = 2001
[[proxies]]
name = "beta"
type = "tcp"
localPort = 1002
remotePort = 2002
"""


@pytest.fixture()
def app(tmp_path: Path, monkeypatch, tk_window):
    monkeypatch.setenv("FRP_GUI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)
    from frp_gui.core.settings import Settings
    from frp_gui.ui.app import FrpGuiApp

    config = tmp_path / "frpc.toml"
    config.write_text(BASE, encoding="utf-8")
    settings = Settings.load()
    settings.set("toml_path", str(config))
    settings.set("exe_path", str(tmp_path / "frpc.exe"))
    for flag in ("check_updates", "load_gif", "auto_detect_on_start", "config_check_on_start"):
        settings.set(flag, False)
    app_obj = FrpGuiApp(tk_window, settings)
    app_obj.check_updates = lambda: None
    tk_window.update()
    yield tk_window, app_obj, config
    app_obj.stop_background_loops()
    app_obj.dispatcher.close()


def test_external_edit_is_picked_up(app):
    root, ui, config = app
    config.write_text(BASE.replace('"alpha"', '"renamed"'), encoding="utf-8")
    ui.refresh_tree()
    assert ui.records
    assert "renamed" in {r.name for r in ui.records.values()}
    assert "alpha" not in {r.name for r in ui.records.values()}


def test_external_edit_is_not_overwritten_on_save(app):
    from frp_gui.core.models import ProxyInput

    root, ui, config = app
    # Simulate a second editor adding a proxy while FRP-Gui is open.
    config.write_text(
        BASE + '[[proxies]]\nname = "external"\ntype = "tcp"\nlocalPort = 9\nremotePort = 99\n',
        encoding="utf-8",
    )
    uid = next(iter(ui.records))
    ui.refresh_tree()  # must reload before the mutation
    uid = [r.uid for r in ui.records.values() if r.name == "alpha"][0]
    ui.config.update_proxy(
        uid, ProxyInput(name="alpha", type="tcp", local_port=1111, remote_port=2222, local_ip=None)
    )
    ui.config.save(backups_dir=None)
    text = config.read_text(encoding="utf-8")
    assert 'name = "external"' in text
    assert "localPort = 1111" in text


def test_edit_selection_is_unambiguous_with_duplicate_names(app):
    from frp_gui.core.models import ProxyInput

    root, ui, config = app
    ui.config.add_proxy(ProxyInput(name="alpha", type="tcp", local_port=5, remote_port=6))
    ui.config.save(backups_dir=None)
    ui._load_config(force=True)
    ui.settings.set("confirm_delete", False)
    target = [r for r in ui.records.values() if r.local_port == "5"][0]
    ui.config.update_proxy(
        target.uid, ProxyInput(name="alpha", type="tcp", local_port=55, remote_port=66, local_ip=None)
    )
    ui.config.save(backups_dir=None)
    ports = [r.local_port for r in ui.config.proxies() if r.name == "alpha"]
    assert sorted(ports) == ["1001", "55"]


def test_close_without_tray_quits(app, monkeypatch):
    root, ui, _config = app
    ui.tray = None
    monkeypatch.setattr(ui, "setup_tray", lambda **kw: None)
    ui.settings.set("close_to_tray", True)
    quit_called = {"n": 0}
    monkeypatch.setattr(ui, "request_quit", lambda: quit_called.update(n=quit_called["n"] + 1))
    ui.on_close_request()
    assert quit_called["n"] == 1


def test_close_with_tray_hides(app, monkeypatch):
    root, ui, _config = app
    ui.settings.set("close_to_tray", True)

    class FakeTray:
        def stop(self):
            pass

        def set_status(self, value):
            pass

    ui.tray = FakeTray()
    quit_called = {"n": 0}
    monkeypatch.setattr(ui, "request_quit", lambda: quit_called.update(n=quit_called["n"] + 1))
    ui.on_close_request()
    assert quit_called["n"] == 0
    assert root.state() == "withdrawn"


def test_quit_stops_loops_and_destroys(app, monkeypatch):
    root, ui, _config = app
    ui.request_quit()
    assert ui._closing is True
    root.update()
