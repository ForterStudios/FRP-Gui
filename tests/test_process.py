from __future__ import annotations

import queue
import sys
import time
from pathlib import Path

import pytest

from frp_gui.core.process import FrpcManager, ProcessError


def drain(q: "queue.Queue", predicate, timeout: float = 8.0):
    deadline = time.monotonic() + timeout
    seen = []
    while time.monotonic() < deadline:
        try:
            event = q.get(timeout=0.05)
        except queue.Empty:
            continue
        seen.append(event)
        if predicate(event):
            return seen
    raise AssertionError(f"event not seen; got {[(e.kind, e.state, e.text) for e in seen]}")


def make_exe(tmp_path: Path, body: str) -> tuple[Path, Path]:
    exe = tmp_path / "frpc.exe"
    exe.write_text("", encoding="utf-8")
    script = tmp_path / "fake_frpc.py"
    script.write_text(body, encoding="utf-8")
    cfg = tmp_path / "frpc.toml"
    cfg.write_text('serverAddr = "127.0.0.1"\n', encoding="utf-8")
    return exe, cfg


@pytest.fixture()
def manager():
    mgr = FrpcManager()
    yield mgr
    mgr.shutdown()


def test_start_missing_exe_raises(manager, tmp_path):
    cfg = tmp_path / "frpc.toml"
    cfg.write_text("", encoding="utf-8")
    with pytest.raises(ProcessError):
        manager.start(str(tmp_path / "nope.exe"), str(cfg))
    assert manager.state == "stopped" or manager.state == "crashed"


def test_start_missing_config_raises(manager, tmp_path):
    exe = tmp_path / "frpc.exe"
    exe.write_text("", encoding="utf-8")
    with pytest.raises(ProcessError):
        manager.start(str(exe), str(tmp_path / "missing.toml"))


def test_double_start_is_rejected(manager, tmp_path, monkeypatch):
    exe, cfg = make_exe(tmp_path, "")
    mgr = FrpcManager(manager.events)
    # Use a long-running process.
    mgr._status.state = "running"
    with pytest.raises(ProcessError):
        mgr.start(str(exe), str(cfg))
    mgr._status.state = "stopped"


def test_command_building():
    mgr = FrpcManager()
    assert mgr.build_command("frpc.exe", "frpc.toml") == ["frpc.exe", "-c", "frpc.toml"]
    assert mgr.build_command("frpc.exe", "frpc.toml", "--log-level debug") == [
        "frpc.exe",
        "-c",
        "frpc.toml",
        "--log-level",
        "debug",
    ]
    with pytest.raises(ProcessError):
        mgr.build_command("", "frpc.toml")


class _FakeProcess:
    """Minimal Popen stand-in used by deterministic lifecycle tests."""

    def __init__(self, lines, code=0, delay=0.0):
        import io
        import threading

        self.stdout = io.StringIO("".join(lines))
        self.pid = 4242
        self._code = code
        self._delay = delay
        self._terminated = threading.Event()
        self.killed = False

    def wait(self, timeout=None):
        if self._delay:
            self._terminated.wait(min(self._delay, timeout or self._delay))
        return self._code

    def poll(self):
        return self._code

    def terminate(self):
        self._terminated.set()

    def kill(self):
        self.killed = True
        self._terminated.set()


def test_reader_emits_log_lines():
    mgr = FrpcManager()
    fake = _FakeProcess(["line one\n", "line two\n"])
    mgr._read_output(fake, 0)
    texts = []
    while not mgr.events.empty():
        event = mgr.events.get_nowait()
        if event.kind == "log":
            texts.append(event.text)
    assert texts == ["line one\n", "line two\n"]


def test_reader_ignores_events_from_stale_run():
    mgr = FrpcManager()
    mgr._run_id = 5
    fake = _FakeProcess(["stale\n"])
    mgr._read_output(fake, 4)
    assert mgr.events.empty()


def test_stale_exit_does_not_clear_new_process(monkeypatch):
    mgr = FrpcManager()
    mgr._run_id = 7
    mgr._status.state = "running"
    fake = _FakeProcess([], code=0)
    # Event belongs to run 6, current run is 7: must be ignored.
    mgr._wait_process(fake, 6)
    assert mgr._status.state == "running"


def test_stop_without_process_is_safe():
    mgr = FrpcManager()
    assert mgr.stop() is False


def test_real_subprocess_lifecycle(tmp_path: Path):
    """End-to-end: real Popen, real pipes, real termination."""
    mgr = FrpcManager()
    script = tmp_path / "child.py"
    script.write_text(
        "import sys, time\n"
        "print('ready', flush=True)\n"
        "for i in range(3):\n"
        "    print('tick', i, flush=True)\n"
        "    time.sleep(0.05)\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    launcher = tmp_path / "frpc.cmd"
    launcher.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    cfg = tmp_path / "frpc.toml"
    cfg.write_text("", encoding="utf-8")

    if sys.platform == "win32":
        # A .cmd file is directly executable through CreateProcess.
        pass
    run_id = mgr.start(str(launcher), str(cfg))
    assert run_id == 1
    events = drain(mgr.events, lambda e: e.kind == "log" and "ready" in e.text)
    assert events[-1].text.strip() == "ready"
    assert mgr.is_running()
    assert mgr.stop(timeout=5.0) is True
    drain(mgr.events, lambda e: e.kind == "exit", timeout=6.0)
    assert mgr.state == "stopped"
    # Restart after stop must work (regression for 1.3 button lockup).
    run_id2 = mgr.start(str(launcher), str(cfg))
    assert run_id2 == 2
    assert mgr.stop(timeout=5.0)
