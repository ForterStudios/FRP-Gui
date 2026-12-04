"""UI behaviour when a 1.3-damaged config is opened."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.ui

GLUED = """\
serverAddr = "203.0.113.5"
serverPort = 7000

[[proxies]]
name = "first"
type = "tcp"
localPort = 48002
remotePort = 48002

[[proxies]]
name = "second"
type = "udp"
localPort = 48010
remotePort = 48010[[proxies]]
name = "third"
type = "tcp"
localPort = 28894
remotePort = 28894
"""


def pump(root, seconds: float = 0.8) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        root.update()
        time.sleep(0.02)


@pytest.fixture()
def make_app(tmp_path: Path, monkeypatch, tk_window):
    monkeypatch.setenv("FRP_GUI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)
    import frp_gui.ui.app as ui_app
    from frp_gui.core.settings import Settings
    from frp_gui.ui.app import FrpGuiApp

    config = tmp_path / "frpc.toml"
    config.write_text(GLUED, encoding="utf-8")
    settings = Settings.load()
    settings.set("toml_path", str(config))
    settings.set("exe_path", str(tmp_path / "frpc.exe"))
    for flag in ("check_updates", "load_gif", "auto_detect_on_start", "config_check_on_start"):
        settings.set(flag, False)

    created = []

    def build():
        ui = FrpGuiApp(tk_window, settings)
        ui.check_updates = lambda: None
        created.append(ui)
        return ui

    yield build, config, ui_app, tk_window

    for ui in created:
        ui.stop_background_loops()
        ui.dispatcher.close()


def test_damaged_config_is_repaired_after_prompt(make_app):
    build, config, ui_app, root = make_app
    asked = {}
    answers = {"value": True}

    def ask(title, message, **kwargs):
        asked["title"] = title
        asked["message"] = message
        return answers["value"]

    # Patched before construction: the prompt is deferred to the event loop.
    ui_app.messagebox.askyesno = ask
    ui = build()
    pump(root, 1.0)

    assert asked.get("title") == "Repair configuration"
    assert "glued" in asked.get("message", "").lower()
    assert [r.name for r in ui.records.values()] == ["first", "second", "third"]

    text = config.read_text(encoding="utf-8")
    assert "48010[[proxies]]" not in text
    assert text.endswith("\n")

    from frp_gui.core.config import FrpcConfig

    reparsed = FrpcConfig(config)
    reparsed.load()  # must not raise
    assert [r.name for r in reparsed.proxies()] == ["first", "second", "third"]
    assert config.with_name("frpc.toml.corrupt").is_file()


def test_declining_repair_leaves_file_untouched(make_app):
    build, config, ui_app, root = make_app
    ui_app.messagebox.askyesno = lambda *a, **k: False
    ui = build()
    pump(root, 1.0)

    assert "48010[[proxies]]" in config.read_text(encoding="utf-8")
    assert [r.name for r in ui.records.values()] == ["first", "second", "third"]
    assert "unchanged" in ui.manage_hint.cget("text").lower()


def test_non_recoverable_config_shows_error(tmp_path, monkeypatch, tk_window):
    monkeypatch.setenv("FRP_GUI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)
    import frp_gui.ui.app as ui_app
    from frp_gui.core.settings import Settings
    from frp_gui.ui.app import FrpGuiApp

    config = tmp_path / "frpc.toml"
    config.write_text("this is [[not toml\n", encoding="utf-8")
    settings = Settings.load()
    settings.set("toml_path", str(config))
    settings.set("exe_path", str(tmp_path / "frpc.exe"))
    for flag in ("check_updates", "load_gif", "auto_detect_on_start", "config_check_on_start"):
        settings.set(flag, False)

    errors = []
    monkeypatch.setattr(
        ui_app.messagebox, "showerror", lambda title, message, **kw: errors.append(message)
    )
    ui = FrpGuiApp(tk_window, settings)
    ui.check_updates = lambda: None
    try:
        pump(tk_window, 0.8)
        assert ui.records == {}
        assert ui.download_btn.winfo_exists()
    finally:
        ui.stop_background_loops()
        ui.dispatcher.close()
