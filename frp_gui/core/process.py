"""Supervised frpc process.

All blocking work (spawn, reading, waiting) happens on background threads and
is reported through a queue of :class:`ProcessEvent`. Tkinter never touches a
pipe, and every event carries a ``run_id`` so a late exit from an old process
can never clobber the state of a newly started one.
"""

from __future__ import annotations

import os
import queue
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .models import ProcessEvent


class ProcessError(Exception):
    pass


@dataclass
class ProcessStatus:
    state: str = "stopped"  # stopped | starting | running | stopping | crashed
    run_id: int = 0
    pid: int | None = None
    started_at: float | None = None
    exit_code: int | None = None
    message: str = ""

    @property
    def uptime(self) -> float:
        if self.state != "running" or self.started_at is None:
            return 0.0
        return max(0.0, time.monotonic() - self.started_at)


class FrpcManager:
    """Owns at most one frpc child process at a time."""

    def __init__(self, events: "queue.Queue[ProcessEvent] | None" = None):
        self.events: queue.Queue[ProcessEvent] = events or queue.Queue()
        self._lock = threading.RLock()
        self._process: subprocess.Popen[str] | None = None
        self._run_id = 0
        self._reader: threading.Thread | None = None
        self._waiter: threading.Thread | None = None
        self._stopping = False
        self._status = ProcessStatus()

    # ------------------------------------------------------------------ state
    @property
    def state(self) -> str:
        with self._lock:
            return self._status.state

    @property
    def status(self) -> ProcessStatus:
        with self._lock:
            return ProcessStatus(**vars(self._status))

    def is_running(self) -> bool:
        with self._lock:
            return self._status.state in {"starting", "running", "stopping"}

    def _emit(self, kind: str, **kwargs) -> None:
        self.events.put(ProcessEvent(kind=kind, run_id=self._run_id, **kwargs))

    def _set_state(self, state: str, message: str = "", exit_code: int | None = None) -> None:
        with self._lock:
            self._status.state = state
            self._status.message = message
            if exit_code is not None:
                self._status.exit_code = exit_code
            elif state in {"starting", "running"}:
                self._status.exit_code = None
        self._emit("state", state=state, detail=message)

    # ------------------------------------------------------------------- start
    def build_command(self, exe: str, config: str, extra_args: str = "") -> list[str]:
        if not str(exe).strip():
            raise ProcessError("The frpc executable path is empty")
        command = [str(exe).strip(), "-c", str(config).strip()]
        if extra_args.strip():
            command.extend(_split_args(extra_args))
        return command

    def start(
        self,
        exe: str,
        config: str,
        *,
        workdir: str | Path | None = None,
        extra_args: str = "",
    ) -> int:
        with self._lock:
            if self._status.state in {"starting", "running", "stopping"}:
                raise ProcessError("frpc is already running")
            exe_path = Path(str(exe).strip())
            if not exe_path.is_file():
                raise ProcessError(f"frpc executable not found: {exe_path}")
            config_path = Path(str(config).strip())
            if not config_path.is_file():
                raise ProcessError(f"Configuration file not found: {config_path}")
            command = self.build_command(str(exe_path), str(config_path), extra_args)
            cwd = Path(workdir) if workdir and str(workdir).strip() else config_path.parent
            if not cwd.is_dir():
                cwd = config_path.parent

            self._run_id += 1
            run_id = self._run_id
            self._stopping = False
            self._status = ProcessStatus(state="starting", run_id=run_id)

            flags = 0
            if os.name == "nt":
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            env = os.environ.copy()
            env.setdefault("PYTHONIOENCODING", "utf-8")
            try:
                process = subprocess.Popen(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    cwd=str(cwd),
                    creationflags=flags,
                    env=env,
                )
            except OSError as exc:
                self._status = ProcessStatus(state="crashed", run_id=run_id, message=str(exc))
                self._emit("state", state="crashed", detail=str(exc))
                raise ProcessError(f"Cannot start frpc: {exc}") from exc

            self._process = process
            self._status.pid = process.pid
            self._status.started_at = time.monotonic()
            self._status.state = "running"
            self._emit("state", state="running", detail=f"pid {process.pid}")

            self._reader = threading.Thread(
                target=self._read_output, args=(process, run_id), name="frpc-stdout", daemon=True
            )
            self._waiter = threading.Thread(
                target=self._wait_process, args=(process, run_id), name="frpc-wait", daemon=True
            )
            self._reader.start()
            self._waiter.start()
            return run_id

    # ------------------------------------------------------------- background
    def _read_output(self, process: subprocess.Popen[str], run_id: int) -> None:
        if process.stdout is None:
            return
        stream = process.stdout
        try:
            while True:
                try:
                    line = stream.readline()
                except (ValueError, OSError):
                    break
                if line == "":
                    break
                if line is None:  # non-blocking streams can return None
                    continue
                if self._run_id != run_id:
                    break
                self.events.put(ProcessEvent(kind="log", run_id=run_id, text=line))
        finally:
            try:
                stream.close()
            except (OSError, ValueError):
                pass

    def _wait_process(self, process: subprocess.Popen[str], run_id: int) -> None:
        code = process.wait()
        with self._lock:
            if self._run_id != run_id:
                return
            intentional = self._stopping
            self._status.exit_code = code
            self._status.pid = None
            if intentional:
                self._status.state = "stopped"
                self._status.message = "Stopped"
            else:
                self._status.state = "crashed" if code not in (0, None) else "stopped"
                self._status.message = (
                    f"frpc exited with code {code}" if code else "frpc exited"
                )
            # Let the reader drain remaining lines before reporting the exit.
            reader = self._reader
        if reader is not None and reader.is_alive() and reader is not threading.current_thread():
            reader.join(timeout=2.0)
        with self._lock:
            if self._run_id != run_id:
                return
            final_state = self._status.state
            final_message = self._status.message
            self._process = None
        self._emit("exit", state=final_state, exit_code=code, detail=final_message)

    # -------------------------------------------------------------------- stop
    def stop(self, timeout: float = 5.0) -> bool:
        """Terminate then kill if needed. Safe to call from any thread."""
        with self._lock:
            process = self._process
            if process is None or process.poll() is not None:
                if self._status.state in {"starting", "running", "stopping"}:
                    self._status.state = "stopped"
                    self._status.pid = None
                    self._emit("state", state="stopped", detail="Stopped")
                return False
            self._stopping = True
            self._status.state = "stopping"
            run_id = self._run_id
        self._emit("state", state="stopping", detail="Stopping frpc")

        try:
            self._terminate_tree(process)
        except OSError as exc:
            self._emit("log", text=f"[gui] terminate failed: {exc}\n")
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._emit("log", text="[gui] frpc did not stop in time, killing it\n")
            try:
                self._kill_tree(process)
                process.wait(timeout=3.0)
            except (OSError, subprocess.TimeoutExpired) as exc:
                self._emit("log", text=f"[gui] kill failed: {exc}\n")
        # Wait for the waiter thread to publish the exit event.
        waiter = self._waiter
        if waiter is not None and waiter.is_alive() and waiter is not threading.current_thread():
            waiter.join(timeout=3.0)
        with self._lock:
            if self._run_id != run_id:
                return True
            self._process = None
            self._status.pid = None
            self._status.started_at = None
        return True

    def _terminate_tree(self, process: subprocess.Popen[str]) -> None:
        """Terminate frpc and any helper processes it spawned.

        frpc can launch plugin subprocesses; killing only the parent on Windows
        leaves them alive and keeps the stdout pipe open, which used to leave
        the reader thread (and therefore the UI state) stuck.

        ``taskkill`` without ``/F`` does not stop console applications, so the
        parent is terminated directly and the remaining tree is force-cleaned.
        """
        if os.name == "nt":
            try:
                process.terminate()
            finally:
                self._taskkill(process.pid, force=True)
            return
        process.terminate()

    def _kill_tree(self, process: subprocess.Popen[str]) -> None:
        if os.name == "nt":
            self._taskkill(process.pid, force=True)
            return
        process.kill()

    @staticmethod
    def _taskkill(pid: int, *, force: bool) -> None:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        command = ["taskkill", "/PID", str(pid), "/T"]
        if force:
            command.append("/F")
        try:
            subprocess.run(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            # The parent is already gone; nothing left to clean up.
            pass

    def wait_stopped(self, timeout: float = 15.0, interval: float = 0.05) -> bool:
        """Block until no frpc process is tracked. For worker threads only."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.is_running():
                return True
            time.sleep(interval)
        return not self.is_running()

    def shutdown(self) -> None:
        try:
            self.stop(timeout=3.0)
        except Exception as exc:  # shutdown must never raise
            self.events.put(
                ProcessEvent(kind="log", run_id=self._run_id, text=f"[gui] shutdown error: {exc}\n")
            )


def _split_args(value: str) -> list[str]:
    import shlex

    try:
        return shlex.split(value, posix=os.name != "nt")
    except ValueError:
        return value.split()
