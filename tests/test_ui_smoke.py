"""UI smoke tests: build the real window and exercise the data flows.

These need a desktop session (Tk). If Tk cannot be created the tests are
skipped rather than failing on a headless host.
"""

from __future__ import annotations

import json
import os
import tkinter as tk
from pathlib import Path

import pytest

pytestmark = pytest.mark.ui


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("FRP_GUI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)
    yield tmp_path


def build_app(tmp_path: Path, toml_text: str, tk_window):
    from frp_gui.core.settings import Settings
    from frp_gui.ui.app import FrpGuiApp

    config = tmp_path / "frpc.toml"
    config.write_text(toml_text, encoding="utf-8")
    settings = Settings.load()
    settings.set("toml_path", str(config))
    settings.set("exe_path", str(tmp_path / "frpc.exe"))
    settings.set("check_updates", False)
    settings.set("load_gif", False)
    settings.set("auto_detect_on_start", False)
    root = tk_window
    app = FrpGuiApp(root, settings)
    app.check_updates = lambda: None  # never touch the network in tests
    root.update()
    return root, app, config


def teardown(root, app) -> None:
    app.stop_background_loops()
    app.dispatcher.close()
    try:
        root.destroy()
    except tk.TclError:
        pass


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
type = "udp"
localPort = 1002
remotePort = 2002

[[proxies]]
name = "gamma"
type = "tcp"
localPort = 1003
remotePort = 2003
"""


def test_window_builds(isolated, tk_window):
    root, app, _config = build_app(isolated, BASE, tk_window)
    try:
        assert app.tree.get_children() != ()
        assert len(app.records) == 3
        assert root.title().startswith("Fast-Reverse-Proxy GUI")
        # All five Settings sections exist.
        notebook = [w for w in app.tab_settings.winfo_children() if w.winfo_class() == "TNotebook"][0]
        tabs = [notebook.tab(t, "text") for t in notebook.tabs()]
        assert tabs == ["General", "Paths", "Appearance", "Startup", "Advanced"]
    finally:
        teardown(root, app)


def test_filter_does_not_lose_hidden_proxies(isolated, tk_window):
    """Regression for the 1.3 data-loss bug (Treeview used as data source)."""
    from frp_gui.core.models import ProxyInput

    root, app, config = build_app(isolated, BASE, tk_window)
    try:
        app.search_v.set("alpha")
        root.update()
        assert len(app.tree.get_children()) == 1
        app.config.add_proxy(
            ProxyInput(name="delta", type="tcp", local_port=1004, remote_port=2004)
        )
        app.config.save(backups_dir=isolated / "backups")
        app._load_config()
        text = config.read_text(encoding="utf-8")
        for name in ("alpha", "beta", "gamma", "delta"):
            assert f'name = "{name}"' in text, f"{name} was lost"
    finally:
        teardown(root, app)


def test_delete_hidden_proxy_keeps_filtered_ones(isolated, tk_window):
    """Deleting while a filter is active must not delete visible-only rows."""
    root, app, config = build_app(isolated, BASE, tk_window)
    try:
        app.search_v.set("beta")
        root.update()
        uid = next(iter(app.tree.get_children()))
        app.settings.set("confirm_delete", False)
        app.tree.selection_set(uid)
        app.delete_selected()
        app.search_v.set("")
        app._load_config()
        text = config.read_text(encoding="utf-8")
        assert "alpha" in text and "gamma" in text
        assert 'name = "beta"' not in text
    finally:
        teardown(root, app)


def test_delete_one_of_duplicate_names(isolated, tk_window):
    content = (
        'serverAddr = "1.2.3.4"\n'
        '[[proxies]]\nname = "dup"\ntype = "tcp"\nlocalPort = 1\nremotePort = 11\n'
        '[[proxies]]\nname = "dup"\ntype = "tcp"\nlocalPort = 2\nremotePort = 12\n'
    )
    root, app, config = build_app(isolated, content, tk_window)
    try:
        assert len(app.records) == 2
        uid = [r.uid for r in app.records.values() if r.local_port == "1"][0]
        app.tree.selection_set(uid)
        app.settings.set("confirm_delete", False)
        app.delete_selected()
        root.update()
        text = config.read_text(encoding="utf-8")
        assert text.count("[[proxies]]") == 1
        assert "localPort = 2" in text
        assert "localPort = 1\n" not in text
    finally:
        teardown(root, app)


def test_unknown_toml_sections_survive_ui_edit(isolated, tk_window):
    text = (
        "# keep me\nserverAddr = \"1.2.3.4\"\nserverPort = 7000\n"
        'auth.token = "secret"\n[webServer]\naddr = "0.0.0.0"\nport = 7400\n'
        '[[proxies]]\nname = "a"\ntype = "tcp"\nlocalPort = 1\nremotePort = 2\n'
    )
    root, app, config = build_app(isolated, text, tk_window)
    try:
        uid = next(iter(app.records))
        from frp_gui.core.models import ProxyInput

        app.config.update_proxy(
            uid, ProxyInput(name="a", type="tcp", local_port=10, remote_port=20, local_ip=None)
        )
        app.config.save(backups_dir=isolated / "backups")
        saved = config.read_text(encoding="utf-8")
        assert "# keep me" in saved
        assert "[webServer]" in saved
        assert 'token = "secret"' in saved
        assert "localPort = 10" in saved
    finally:
        teardown(root, app)


def test_settings_persist_to_data_dir(isolated, tk_window):
    root, app, _config = build_app(isolated, BASE, tk_window)
    try:
        app.server_v.set("[fd00::5]:7100")
        app._save_settings_from_ui()
        data = Path(os.environ["FRP_GUI_DATA_DIR"]) / "settings.json"
        assert data.is_file()
        payload = json.loads(data.read_text(encoding="utf-8"))
        assert payload["server_addr"] == "[fd00::5]:7100"
    finally:
        teardown(root, app)


def test_ipv6_config_roundtrip(isolated, tk_window):
    text = (
        'serverAddr = "fd00::9"\nserverPort = 7000\n'
        '[[proxies]]\nname = "x"\ntype = "tcp"\nlocalPort = 1\nremotePort = 2\n'
    )
    root, app, _config = build_app(isolated, text, tk_window)
    try:
        assert app.server_v.get() == "[fd00::9]:7000"
    finally:
        teardown(root, app)


def test_duplicate_proxy_through_app(isolated, tk_window):
    root, app, config = build_app(isolated, BASE, tk_window)
    try:
        uid = next(iter(app.records))
        app.tree.selection_set(uid)
        app.duplicate_selected()
        root.update()
        saved = config.read_text(encoding="utf-8")
        assert saved.count("[[proxies]]") == 4
        assert "alpha-copy" in saved
    finally:
        teardown(root, app)
