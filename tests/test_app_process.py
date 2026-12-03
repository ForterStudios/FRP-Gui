"""Integration: real Tk window driving a real child process.

Uses a small Python script as a stand-in for frpc so the full path from
button handler -> FrpcManager -> pipe reader -> main-thread log widget is
exercised, including stop and restart.
"""

from __future__ import annotations

import sys
import time
import tkinter as tk
from pathlib import Path

import pytest

pytestmark = pytest.mark.ui


def pump(root: tk.Tk, app, seconds: float) -> None:
    """Run the Tk event loop for a while (keeps the dispatcher working)."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        root.update()
        time.sleep(0.02)


def wait_until(root: tk.Tk, predicate, timeout: float = 10.0) -> bool:
    """Pump the event loop until ``predicate`` is true or the timeout expires."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


@pytest.fixture()
def app_env(tmp_path: Path, monkeypatch, tk_window):
    monkeypatch.setenv("FRP_GUI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)

    child = tmp_path / "child.py"
    child.write_text(
        "import sys, time\n"
        "print('frpc ready', flush=True)\n"
        "for i in range(100):\n"
        "    print('tick %d' % i, flush=True)\n"
        "    time.sleep(0.05)\n",
        encoding="utf-8",
    )
    launcher = tmp_path / "frpc.cmd"
    launcher.write_text(f'@"{sys.executable}" "{child}" %*\n', encoding="utf-8")
    config = tmp_path / "frpc.toml"
    config.write_text(
        'serverAddr = "127.0.0.1"\nserverPort = 7000\n'
        '[[proxies]]\nname = "t"\ntype = "tcp"\nlocalPort = 1\nremotePort = 2\n',
        encoding="utf-8",
    )

    root = tk_window

    from frp_gui.core.settings import Settings
    from frp_gui.ui.app import FrpGuiApp

    settings = Settings.load()
    settings.set("toml_path", str(config))
    settings.set("exe_path", str(launcher))
    settings.set("check_updates", False)
    settings.set("load_gif", False)
    settings.set("auto_detect_on_start", False)
    settings.set("config_check_on_start", False)
    app = FrpGuiApp(root, settings)
    app.check_updates = lambda: None
    root.update()
    yield root, app, config
    app.stop_background_loops()
    app.manager.shutdown()
    app.dispatcher.close()
    try:
        root.destroy()
    except tk.TclError:
        pass


def app_log_text(app) -> str:
    return app.log_area.get("1.0", "end")


def test_start_streams_logs_and_stops(app_env):
    root, app, _config = app_env
    app.start_frpc()
    assert wait_until(root, lambda: "frpc ready" in app_log_text(app))
    assert app.manager.is_running()
    assert str(app.btn_start.cget("state")) == "disabled"

    app.stop_frpc()
    assert wait_until(root, lambda: not app.manager.is_running(), timeout=15)
    assert wait_until(root, lambda: str(app.btn_start.cget("state")) == "normal")
    assert str(app.btn_stop.cget("state")) == "disabled"
    assert app.manager.state == "stopped"


def test_restart_works(app_env):
    root, app, _config = app_env
    app.start_frpc()
    assert wait_until(root, lambda: app.manager.state == "running")
    first_run = app.manager.status.run_id
    app.restart_frpc()
    assert wait_until(root, lambda: app.manager.is_running() and app.manager.status.run_id > first_run,
                      timeout=20)
    app.stop_frpc()
    assert wait_until(root, lambda: not app.manager.is_running(), timeout=15)


def test_double_start_is_ignored(app_env):
    root, app, _config = app_env
    app.start_frpc()
    assert wait_until(root, lambda: app.manager.state == "running")
    pid = app.manager.status.pid
    app.start_frpc()
    pump(root, app, 0.4)
    assert app.manager.status.pid == pid
    app.stop_frpc()
    assert wait_until(root, lambda: not app.manager.is_running(), timeout=15)


def test_missing_executable_is_reported(app_env, monkeypatch):
    root, app, _config = app_env
    app.exe_v.set(str(Path("does-not-exist.exe")))
    shown = {}
    import frp_gui.ui.app as ui_app

    monkeypatch.setattr(
        ui_app.messagebox, "showerror", lambda title, message, **kw: shown.update(t=title, m=message)
    )
    app.start_frpc()
    assert not app.manager.is_running()
    assert "not found" in shown.get("m", "").lower()


def test_crash_is_detected(app_env, tmp_path):
    root, app, config = app_env
    child = tmp_path / "crash.py"
    child.write_text("import sys\nsys.exit(3)\n", encoding="utf-8")
    launcher = tmp_path / "crash.cmd"
    launcher.write_text(f'@"{sys.executable}" "{child}"\n', encoding="utf-8")
    app.exe_v.set(str(launcher))
    app.start_frpc()
    assert wait_until(root, lambda: app.manager.state == "crashed", timeout=15)
    assert wait_until(root, lambda: str(app.btn_start.cget("state")) == "normal")
    status = app.manager.status
    assert status.exit_code == 3
