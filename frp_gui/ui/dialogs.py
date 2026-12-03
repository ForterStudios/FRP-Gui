"""Modal add/edit proxy dialog and validation result windows."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from ..core.models import PROXY_TYPES, ProxyInput, ProxyRecord, ValidationResult
from ..core.validation import validate_proxy_input


class ProxyDialog(tk.Toplevel):
    """Add or edit one proxy. Returns ProxyInput through ``on_submit``."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        title: str,
        on_submit: Callable[[ProxyInput], None],
        proxy: ProxyRecord | None = None,
        existing_names: set[str] | None = None,
        server_default: str = "",
    ):
        super().__init__(master)
        self.title(title)
        self.transient(master.winfo_toplevel())
        self.resizable(False, False)
        self._on_submit = on_submit
        self._existing_names = set(existing_names or ())
        if proxy is not None:
            self._existing_names.discard(proxy.name)

        self.name_v = tk.StringVar(value=proxy.name if proxy else "")
        self.type_v = tk.StringVar(value=proxy.type if proxy else "tcp")
        self.lp_v = tk.StringVar(value=proxy.local_port if proxy else "")
        self.rp_v = tk.StringVar(value=proxy.remote_port if proxy else "")
        self.ip_v = tk.StringVar(value=proxy.local_ip if proxy else "127.0.0.1")
        self._proxy = proxy

        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)

        ttk.Label(body, text="Name:").grid(row=0, column=0, sticky="w", pady=4)
        self.name_entry = ttk.Entry(body, textvariable=self.name_v, width=32)
        self.name_entry.grid(row=0, column=1, columnspan=3, sticky="ew", pady=4)

        ttk.Label(body, text="Type:").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Combobox(
            body, textvariable=self.type_v, values=list(PROXY_TYPES), state="readonly", width=10
        ).grid(row=1, column=1, sticky="w", pady=4)
        ttk.Label(body, text="Local IP:").grid(row=1, column=2, sticky="e", padx=(12, 4), pady=4)
        ttk.Entry(body, textvariable=self.ip_v, width=16).grid(row=1, column=3, sticky="w", pady=4)

        ttk.Label(body, text="Local Port:").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Entry(body, textvariable=self.lp_v, width=10).grid(row=2, column=1, sticky="w", pady=4)
        ttk.Label(body, text="Remote Port:").grid(row=2, column=2, sticky="e", padx=(12, 4), pady=4)
        ttk.Entry(body, textvariable=self.rp_v, width=10).grid(row=2, column=3, sticky="w", pady=4)

        # Convenience only; never overwrite a value the user already typed.
        self.lp_v.trace_add("write", self._mirror_local_port)

        self.error = ttk.Label(body, text="", style="Error.TLabel", wraplength=380)
        self.error.grid(row=3, column=0, columnspan=4, sticky="w", pady=(8, 0))

        buttons = ttk.Frame(body)
        buttons.grid(row=4, column=0, columnspan=4, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(buttons, text="Save", command=self._save).pack(side="right")

        self.bind("<Return>", lambda _e: self._save())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.name_entry.focus_set()
        self._center(master)

    def _mirror_local_port(self, *_args) -> None:
        if self._proxy is not None:
            return
        local = self.lp_v.get().strip()
        if local and not self.rp_v.get().strip():
            self.rp_v.set(local)

    def _center(self, master: tk.Misc) -> None:
        self.update_idletasks()
        try:
            top = master.winfo_toplevel()
            x = top.winfo_rootx() + (top.winfo_width() - self.winfo_width()) // 2
            y = top.winfo_rooty() + (top.winfo_height() - self.winfo_height()) // 3
            self.geometry(f"+{max(0, x)}+{max(0, y)}")
        except tk.TclError:
            pass

    def _save(self) -> None:
        proxy = ProxyInput(
            name=self.name_v.get().strip(),
            type=self.type_v.get().strip() or "tcp",
            local_port=self.lp_v.get().strip(),
            remote_port=self.rp_v.get().strip(),
            local_ip=self.ip_v.get().strip() or None,
        )
        result = validate_proxy_input(proxy, existing_names=self._existing_names)
        if not result.ok:
            self.error.configure(text="\n".join(issue.message for issue in result.errors))
            return
        try:
            self._on_submit(proxy)
        except Exception as exc:
            self.error.configure(text=str(exc))
            return
        self.destroy()

    def show(self) -> None:
        self.grab_set()
        self.wait_window()


def show_validation_result(master: tk.Misc, title: str, result: ValidationResult) -> None:
    window = tk.Toplevel(master)
    window.title(title)
    window.transient(master.winfo_toplevel())
    frame = ttk.Frame(window, padding=12)
    frame.pack(fill="both", expand=True)
    header = "Configuration is valid." if result.ok else "Configuration has problems."
    ttk.Label(frame, text=header, style="Ok.TLabel" if result.ok else "Error.TLabel").pack(
        anchor="w", pady=(0, 8)
    )
    text = tk.Text(frame, width=72, height=14, wrap="word")
    text.pack(fill="both", expand=True)
    lines = []
    for issue in result.issues:
        prefix = "ERROR  " if issue.is_error else "WARNING"
        where = f" [{issue.proxy_name}]" if issue.proxy_name else ""
        lines.append(f"{prefix}{where}: {issue.message}")
    if not lines:
        lines.append("No issues found.")
    text.insert("1.0", "\n".join(lines))
    text.configure(state="disabled")
    ttk.Button(frame, text="Close", command=window.destroy).pack(anchor="e", pady=(8, 0))
    window.grab_set()
    window.wait_window()
