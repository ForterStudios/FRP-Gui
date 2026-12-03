"""Light/dark/system ttk theme handling."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

LIGHT = {
    "bg": "#f4f5f7",
    "fg": "#202124",
    "muted": "#5f6368",
    "panel": "#ffffff",
    "accent": "#2196F3",
    "ok": "#1e8e3e",
    "err": "#d93025",
    "log_bg": "#1e1e1e",
    "log_fg": "#00e676",
    "input_bg": "#ffffff",
    "border": "#d0d5dd",
}

DARK = {
    "bg": "#1f2328",
    "fg": "#e6edf3",
    "muted": "#9da7b3",
    "panel": "#262c33",
    "accent": "#58a6ff",
    "ok": "#3fb950",
    "err": "#f85149",
    "log_bg": "#0d1117",
    "log_fg": "#7ee787",
    "input_bg": "#0d1117",
    "border": "#3d444d",
}


class ThemeManager:
    def __init__(self, root: tk.Tk, row_height: int = 22):
        self.root = root
        self.mode = "light"
        self.palette = dict(LIGHT)
        self.style = ttk.Style(root)
        self.row_height = row_height

    def apply(self, mode: str = "system") -> str:
        resolved = self._resolve(mode)
        self.mode = resolved
        self.palette = dict(DARK if resolved == "dark" else LIGHT)
        palette = self.palette
        try:
            base_theme = "clam" if "clam" in self.style.theme_names() else self.style.theme_use()
            self.style.theme_use(base_theme)
        except tk.TclError:
            pass
        self.root.configure(bg=palette["bg"])
        self.style.configure(".", background=palette["bg"], foreground=palette["fg"])
        self.style.configure("TFrame", background=palette["bg"])
        self.style.configure("TLabel", background=palette["bg"], foreground=palette["fg"])
        self.style.configure("TLabelframe", background=palette["bg"], foreground=palette["fg"])
        self.style.configure("TLabelframe.Label", background=palette["bg"], foreground=palette["fg"])
        self.style.configure("TCheckbutton", background=palette["bg"], foreground=palette["fg"])
        self.style.configure("TRadiobutton", background=palette["bg"], foreground=palette["fg"])
        self.style.configure(
            "TNotebook", background=palette["bg"], bordercolor=palette["border"]
        )
        self.style.configure(
            "TNotebook.Tab", background=palette["panel"], foreground=palette["fg"], padding=(10, 4)
        )
        self.style.map(
            "TNotebook.Tab",
            background=[("selected", palette["bg"])],
            foreground=[("selected", palette["accent"])],
        )
        self.style.configure(
            "Treeview",
            background=palette["input_bg"],
            fieldbackground=palette["input_bg"],
            foreground=palette["fg"],
            rowheight=self.row_height,
        )
        self.style.map(
            "Treeview",
            background=[("selected", palette["accent"])],
            foreground=[("selected", "#ffffff")],
        )
        self.style.configure("Treeview.Heading", background=palette["panel"], foreground=palette["fg"])
        self.style.configure(
            "TEntry",
            fieldbackground=palette["input_bg"],
            foreground=palette["fg"],
            insertcolor=palette["fg"],
        )
        self.style.configure(
            "TCombobox",
            fieldbackground=palette["input_bg"],
            foreground=palette["fg"],
        )
        self.style.configure("TButton", padding=(8, 3))
        self.style.configure("Muted.TLabel", foreground=palette["muted"])
        self.style.configure("Status.TLabel", foreground=palette["muted"])
        self.style.configure("Ok.TLabel", foreground=palette["ok"])
        self.style.configure("Error.TLabel", foreground=palette["err"])
        return resolved

    def _resolve(self, mode: str) -> str:
        if mode == "dark":
            return "dark"
        if mode == "light":
            return "light"
        if self._system_prefers_dark():
            return "dark"
        return "light"

    def _system_prefers_dark(self) -> bool:
        import sys

        if sys.platform != "win32":
            return False
        try:
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            )
            with key:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(value) == 0
        except (OSError, ValueError, ImportError):
            return False
