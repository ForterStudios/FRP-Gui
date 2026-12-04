"""UI wiring for the one-click frpc download/update button."""

from __future__ import annotations

import hashlib
import io
import zipfile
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
    settings.set("exe_path", str(tmp_path / "missing-frpc.exe"))
    for flag in ("check_updates", "load_gif", "auto_detect_on_start", "config_check_on_start"):
        settings.set(flag, False)
    ui = FrpGuiApp(tk_window, settings)
    ui.check_updates = lambda: None
    tk_window.update()
    yield tk_window, ui, settings
    ui.stop_background_loops()
    ui.dispatcher.close()


def app_paths_bin():
    from frp_gui.utils import paths as app_paths

    return app_paths.bin_binary_path()


def pump(root, seconds: float = 0.5) -> None:
    import time

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        root.update()
        time.sleep(0.02)


def wait_until(root, predicate, timeout: float = 10.0) -> bool:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def find_widgets(widget, predicate):
    found = []
    for child in widget.winfo_children():
        if predicate(child):
            found.append(child)
        found.extend(find_widgets(child, predicate))
    return found


def test_download_button_exists_in_paths_section(app):
    root, ui, _settings = app
    buttons = find_widgets(ui.tab_settings, lambda w: w.winfo_class() == "TButton")
    labels = {str(b.cget("text")) for b in buttons}
    assert "Download / Update frpc" in labels
    # Progress + status widgets exist alongside it.
    assert ui.download_progress.winfo_exists()
    assert ui.download_status_v.get() == ""


def test_installed_binary_becomes_selected_executable(app, tmp_path, monkeypatch):
    from frp_gui.core.updates import InstallResult

    root, ui, settings = app
    target = tmp_path / "bin" / ("frpc.exe")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"MZ")

    result = InstallResult(path=target, version="0.72.0", replaced=False, backup=None)
    ui._on_frpc_installed(result, "0.72.0")
    root.update()

    assert ui.exe_v.get() == str(target)
    assert settings.get("exe_path") == str(target)
    assert "0.72.0" in ui.download_status_v.get()
    # Persisted immediately so a restart keeps the new binary.
    from frp_gui.core.settings import Settings

    assert Settings.load().get("exe_path") == str(target)


def build_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("frp_0.72.0_windows_amd64/frpc.exe", b"MZ-fake")
    return buffer.getvalue()


def test_dialog_downloads_and_reports_progress_on_main_thread(app, monkeypatch, tmp_path):
    """Full dialog flow with a mocked network, asserting Tk calls stay on main."""
    from frp_gui.core import updates
    from frp_gui.core.updates import Asset, Release
    from frp_gui.ui import updater_dialog

    root, ui, _settings = app
    payload = build_zip()
    digest = hashlib.sha256(payload).hexdigest()
    asset = Asset(
        "frp_0.72.0_windows_amd64.zip", "https://example/frp.zip", len(payload),
        digest=f"sha256:{digest}",
    )
    release = Release(tag="v0.72.0", assets=[asset])

    monkeypatch.setattr(updates, "fetch_release", lambda *a, **k: release)
    monkeypatch.setattr(
        updates.urllib.request,
        "urlopen",
        lambda request, timeout=None: updater_dialog_request(payload),
    )
    monkeypatch.setattr(updater_dialog.messagebox, "showinfo", lambda *a, **k: None)
    monkeypatch.setattr(updater_dialog.messagebox, "showerror", lambda *a, **k: None)

    dialog = updater_dialog.FrpcUpdaterDialog(
        root,
        ui.dispatcher,
        current_version="0.71.0",
        target_path=app_paths_bin(),
        frpc_running=False,
        stop_frpc=lambda: None,
        on_installed=ui._on_frpc_installed,
    )
    ready = wait_until(root, lambda: "v0.72.0" in dialog.version_v.get())
    if not ready:
        pytest.fail(
            f"dialog never fetched the release; version={dialog.version_v.get()!r} "
            f"status={dialog.status_v.get()!r}"
        )
    assert str(dialog.install_btn.cget("state")) == "normal"

    from frp_gui.utils import paths as app_paths

    installed = app_paths.bin_binary_path()
    installed_events: list[tuple[str, str]] = []

    def record_install(result, version):
        # Exercise the real adoption path too, in the same main-thread callback.
        ui._on_frpc_installed(result, version)
        installed_events.append((str(result.path), version))

    dialog._on_installed = record_install
    dialog.start()
    # Synchronise on the main-thread callback, which runs after every queued
    # progress update from the worker.
    assert wait_until(root, lambda: bool(installed_events), timeout=20)
    assert installed_events == [(str(installed), "0.72.0")]
    assert dialog.progress.get() == pytest.approx(100.0)
    assert ui.exe_v.get() == str(installed)
    assert ui.settings.get("exe_path") == str(installed)

    if dialog.winfo_exists():
        dialog.close()
    pump(root, 0.1)


def updater_dialog_request(payload: bytes):
    class Response:
        def __init__(self):
            self._stream = io.BytesIO(payload)
            self.headers = {"Content-Length": str(len(payload))}

        def read(self, size=-1):
            return self._stream.read(size)

        def close(self):
            pass

    return Response()
