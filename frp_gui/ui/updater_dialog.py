"""One-click frpc download/update dialog.

All network and archive work runs on a worker thread. The worker never touches
Tk: it reports through the injected ``UiDispatcher``, and every widget update
in this module therefore happens on the main thread.
"""

from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from ..core import updates
from ..core.logging_setup import get_logger
from ..utils import paths

BINARY_NAME = "frpc.exe" if __import__("os").name == "nt" else "frpc"
MIB = 1024 * 1024


def _fmt_size(value: int) -> str:
    if value >= MIB:
        return f"{value / MIB:.1f} MB"
    if value >= 1024:
        return f"{value / 1024:.0f} KB"
    return f"{value} B"


class FrpcUpdaterDialog(tk.Toplevel):
    def __init__(
        self,
        master: tk.Misc,
        dispatcher,
        *,
        current_version: str | None,
        target_path: Path,
        frpc_running: bool,
        stop_frpc,
        wait_for_stop=None,
        on_installed=None,
    ):
        super().__init__(master)
        self.title("Download / Update frpc")
        self.transient(master.winfo_toplevel())
        self.resizable(False, False)
        self._dispatcher = dispatcher
        self._current_version = current_version
        self._target_path = Path(target_path)
        self._frpc_running = frpc_running
        self._stop_frpc = stop_frpc
        self._wait_for_stop_cb = wait_for_stop
        self._on_installed = on_installed
        self._cancel = threading.Event()
        self._worker: threading.Thread | None = None
        self._finished = False

        self.version_v = tk.StringVar(value="Checking GitHub for the latest release...")
        self.status_v = tk.StringVar(value="")
        self.detail_v = tk.StringVar(value="")
        self.progress = tk.DoubleVar(value=0.0)

        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)

        ttk.Label(body, textvariable=self.version_v, font=("Arial", 10, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        ttk.Label(
            body,
            text=f"frpc currently in use: {current_version or 'unknown'}",
            style="Muted.TLabel",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 8))
        ttk.Label(
            body, text=f"Destination: {self._target_path}", style="Muted.TLabel", wraplength=460
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, 8))

        if frpc_running:
            ttk.Label(
                body,
                text="frpc is running. It will be stopped before the binary is replaced.",
                style="Error.TLabel",
                wraplength=460,
            ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, 8))

        self.progress_bar = ttk.Progressbar(
            body, orient="horizontal", mode="determinate", maximum=100.0,
            variable=self.progress, length=460,
        )
        self.progress_bar.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        ttk.Label(body, textvariable=self.status_v).grid(row=5, column=0, sticky="w")
        ttk.Label(body, textvariable=self.detail_v, style="Muted.TLabel").grid(
            row=5, column=1, sticky="e"
        )

        buttons = ttk.Frame(body)
        buttons.grid(row=6, column=0, columnspan=2, sticky="e", pady=(14, 0))
        self.install_btn = ttk.Button(buttons, text="Download & install", command=self.start)
        self.install_btn.pack(side="right", padx=(6, 0))
        self.close_btn = ttk.Button(buttons, text="Close", command=self.close)
        self.close_btn.pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self.close)
        self._center(master)
        self._dispatcher.post(self._fetch_release)

    # ------------------------------------------------------------- main thread
    def _center(self, master: tk.Misc) -> None:
        self.update_idletasks()
        try:
            top = master.winfo_toplevel()
            x = top.winfo_rootx() + (top.winfo_width() - self.winfo_width()) // 2
            y = top.winfo_rooty() + (top.winfo_height() - self.winfo_height()) // 3
            self.geometry(f"+{max(0, x)}+{max(0, y)}")
        except tk.TclError:
            pass

    def _fetch_release(self) -> None:
        if self._finished:
            return
        try:
            release = updates.fetch_release()
        except updates.UpdateError as exc:
            self.version_v.set("Latest release: unavailable")
            self.status_v.set(str(exc))
            self.install_btn.configure(state="disabled")
            return
        self._release = release
        try:
            asset = updates.select_asset(release.assets)
        except updates.AssetNotFoundError as exc:
            self.version_v.set(f"Latest release: v{release.version}")
            self.status_v.set(str(exc))
            self.install_btn.configure(state="disabled")
            return
        self._asset = asset
        self.version_v.set(
            f"Latest release: v{release.version}  ({asset.name}, {_fmt_size(asset.size)})"
        )
        if self._current_version and self._current_version == release.version:
            self.status_v.set("You already have the latest version — reinstall is available.")
        else:
            self.status_v.set("Ready to download.")
        self.install_btn.configure(state="normal")

    def start(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        if not hasattr(self, "_release") or not hasattr(self, "_asset"):
            return
        self.install_btn.configure(state="disabled")
        self.close_btn.configure(state="disabled")
        self.status_v.set("Downloading...")
        self.detail_v.set("")
        self.progress.set(0.0)
        release = self._release
        asset = self._asset
        running = self._frpc_running
        self._worker = threading.Thread(
            target=self._download_worker, args=(release, asset, running),
            name="frpc-download", daemon=True,
        )
        self._worker.start()

    # ------------------------------------------------------------ worker thread
    def _download_worker(self, release, asset, running: bool) -> None:
        try:
            if running:
                self._dispatcher.post(self.status_v.set, "Stopping frpc...")
                self._stop_frpc()
                if self._wait_for_stop_cb is not None:
                    self._wait_for_stop_cb()
            expected = asset.sha256
            if not expected and release.checksums_url:
                self._dispatcher.post(self.status_v.set, "Fetching checksums...")
                checksums = updates.fetch_checksums(release.checksums_url)
                expected = checksums.get(asset.name, "")

            def on_progress(done: int, total: int) -> None:
                self._dispatcher.post(self._on_progress, done, total)

            result = updates.install_frpc(
                release,
                asset,
                paths.bin_dir(),
                progress=on_progress,
                cancel=self._cancel,
                expected_sha256=expected,
                workdir=paths.data_dir() / "tmp",
            )
            self._dispatcher.post(self.status_v.set, "Verifying and installing...")
        except updates.UpdateError as exc:
            self._dispatcher.post(self._on_failed, str(exc))
            return
        except Exception as exc:  # unexpected bug must still reach the UI
            get_logger().exception("frpc update crashed")
            self._dispatcher.post(self._on_failed, f"{type(exc).__name__}: {exc}")
            return
        self._dispatcher.post(self._on_success, result, release.version)

    # ------------------------------------------------------- worker -> UI hooks
    def _on_progress(self, done: int, total: int) -> None:
        if self._finished:
            return
        if total > 0:
            percent = min(100.0, done * 100.0 / total)
            self.progress.set(percent)
            self.detail_v.set(f"{_fmt_size(done)} / {_fmt_size(total)}")
        else:
            self.detail_v.set(_fmt_size(done))

    def _on_success(self, result, version: str) -> None:
        if self._finished:
            return
        self._finished = True
        self.progress.set(100.0)
        self.status_v.set(f"Installed frpc v{version}.")
        self.detail_v.set(str(result.path))
        self.close_btn.configure(state="normal")
        if self._on_installed is not None:
            try:
                self._on_installed(result, version)
            except Exception:
                get_logger().exception("Post-install callback failed")
        messagebox.showinfo(
            "frpc update",
            f"frpc v{version} installed to:\n{result.path}",
            parent=self,
        )
        self.close()

    def _on_failed(self, message: str) -> None:
        if self._finished:
            return
        self.status_v.set("Update failed.")
        self.detail_v.set(message)
        self.install_btn.configure(state="normal")
        self.close_btn.configure(state="normal")
        messagebox.showerror("frpc update", message, parent=self)

    # ------------------------------------------------------------------- close
    def close(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            if not messagebox.askyesno(
                "Cancel download", "Cancel the download and close?", parent=self
            ):
                return
            self._cancel.set()
        self._finished = True
        self.destroy()
