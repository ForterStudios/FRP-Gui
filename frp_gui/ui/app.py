"""Main window and application controller for FRP-Gui 1.4."""

from __future__ import annotations

import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from .. import APP_TITLE, VERSION
from ..core import autostart, discovery
from ..core.config import (
    ConfigError,
    ConfigRepairedInMemoryError,
    FrpcConfig,
    ProxyNotFoundError,
)
from ..core.logging_setup import FrpcLogWriter, setup_logging
from ..core.models import ProcessEvent, ProxyInput, ProxyRecord
from ..core.process import FrpcManager, ProcessError
from ..core.settings import Settings
from ..core.updates import detect_local_version, fetch_latest
from ..core.validation import validate_config_file
from ..utils import paths
from ..utils.net import AddressError, format_host_port, parse_host_port
from .dialogs import ProxyDialog, show_validation_result
from .dispatcher import UiDispatcher
from .gifplayer import GifPlayer, fetch_bytes
from .theme import ThemeManager
from .tray import TrayIcon
from .updater_dialog import FrpcUpdaterDialog

GIF_URL = "https://media.tenor.com/GQAsycjoZG8AAAAj/scuba-scuba-cat.gif"
STATUS_POLL_MS = 500


class FrpGuiApp:
    def __init__(self, root: tk.Tk, settings: Settings | None = None):
        self.root = root
        self.settings = settings or Settings.load()
        self.log = setup_logging(self.settings.get_str("log_level"))
        self.dispatcher = UiDispatcher(root)
        self.manager = FrpcManager()
        self.frpc_log = FrpcLogWriter()
        self.theme = ThemeManager(root, row_height=self.settings.get_int("font_size") + 12)
        self.tray: TrayIcon | None = None
        self.config = FrpcConfig(self.settings.get_str("toml_path") or "frpc.toml")
        self.records: dict[str, ProxyRecord] = {}
        self._gif_player: GifPlayer | None = None
        self._closing = False
        self._syncing_settings = False
        self._last_status_line = ""
        self._process_events: "queue.Queue[ProcessEvent]" = self.manager.events
        self._after_ids: set[str] = set()
        self._poll_after_id: str | None = None
        self._external_check_paused = False

        self.root.title(APP_TITLE)
        self.root.geometry("760x720")
        self.root.minsize(680, 560)
        self._set_window_icon()
        self.theme.apply(self.settings.get_str("theme"))

        self._build_vars()
        self._build_ui()
        self.dispatcher.start()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close_request)

        if self.settings.get_bool("windows_run") != autostart.is_enabled():
            self._sync_autostart_registry()

        self._load_config(initial=True)
        self._apply_startup_state()
        self._schedule(STATUS_POLL_MS, self._poll_process_events)
        self._schedule(200, self._on_startup_tasks)
        if self.settings.get_bool("autostart_frp") and not self._started_from_startup():
            self._schedule(1200, self.start_frpc)
        if getattr(self, "_start_minimized", False):
            self._schedule(150, self._hide_to_tray)

    # --------------------------------------------------------------- variables
    def _build_vars(self) -> None:
        self._syncing_settings = True
        self.filepath_v = tk.StringVar(value=self.settings.get_str("toml_path"))
        self.exe_v = tk.StringVar(value=self.settings.get_str("exe_path"))
        self.server_v = tk.StringVar(value=self.settings.get_str("server_addr"))
        self.search_v = tk.StringVar()
        self.status_v = tk.StringVar(value="FRPC stopped")
        self.status_detail_v = tk.StringVar(value="")
        self.autostart_frp_v = tk.BooleanVar(value=self.settings.get_bool("autostart_frp"))
        self.working_dir_v = tk.StringVar(value=self.settings.get_str("working_dir"))
        self.extra_args_v = tk.StringVar(value=self.settings.get_str("frpc_extra_args"))
        self.theme_v = tk.StringVar(value=self.settings.get_str("theme"))
        self.font_size_v = tk.IntVar(value=self.settings.get_int("font_size"))
        self.log_lines_v = tk.IntVar(value=self.settings.get_int("log_max_lines"))
        self.confirm_delete_v = tk.BooleanVar(value=self.settings.get_bool("confirm_delete"))
        self.check_updates_v = tk.BooleanVar(value=self.settings.get_bool("check_updates"))
        self.load_gif_v = tk.BooleanVar(value=self.settings.get_bool("load_gif"))
        self.minimize_tray_v = tk.BooleanVar(value=self.settings.get_bool("minimize_to_tray"))
        self.close_tray_v = tk.BooleanVar(value=self.settings.get_bool("close_to_tray"))
        self.windows_run_v = tk.BooleanVar(value=self.settings.get_bool("windows_run"))
        self.auto_detect_v = tk.BooleanVar(value=self.settings.get_bool("auto_detect_on_start"))
        self.check_on_start_v = tk.BooleanVar(value=self.settings.get_bool("config_check_on_start"))
        self.log_level_v = tk.StringVar(value=self.settings.get_str("log_level"))
        self.backup_keep_v = tk.IntVar(value=self.settings.get_int("backup_keep"))

        self.search_v.trace_add("write", lambda *_: self.refresh_tree())
        self.filepath_v.trace_add("write", lambda *_: self._on_config_path_changed())
        self.server_v.trace_add("write", lambda *_: self._on_server_changed())
        self._syncing_settings = False

    # --------------------------------------------------------------------- UI
    def _set_window_icon(self) -> None:
        icon = paths.resource_path("frp_gui_icon.ico")
        if not os.path.exists(icon):
            return
        try:
            if os.name == "nt":
                self.root.iconbitmap(icon)
            else:
                self._icon_image = tk.PhotoImage(file=icon)
                self.root.iconphoto(True, self._icon_image)
        except tk.TclError as exc:
            self.log.info("Window icon not applied: %s", exc)

    def _build_ui(self) -> None:
        style = ttk.Style(self.root)
        style.configure(
            "Treeview", rowheight=max(22, self.settings.get_int("font_size") + 12)
        )

        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True, padx=8, pady=(8, 4))

        self.tab_manage = ttk.Frame(self.nb)
        self.tab_logs = ttk.Frame(self.nb)
        self.tab_settings = ttk.Frame(self.nb)
        self.tab_about = ttk.Frame(self.nb)
        self.nb.add(self.tab_manage, text=" Ports Manager ")
        self.nb.add(self.tab_logs, text=" FRP Logs ")
        self.nb.add(self.tab_settings, text=" Settings ")
        self.nb.add(self.tab_about, text=" About ")

        top = ttk.Frame(self.root)
        top.pack(fill="x", padx=10, pady=(6, 0))
        ttk.Label(top, text="Config:").pack(side="left")
        ttk.Entry(top, textvariable=self.filepath_v).pack(side="left", fill="x", expand=True, padx=5)
        ttk.Button(top, text="Browse", command=self.browse_toml).pack(side="left")
        ttk.Button(top, text="Reload", command=lambda: self._load_config(force=True)).pack(
            side="left", padx=(4, 0)
        )

        status_bar = ttk.Frame(self.root)
        status_bar.pack(fill="x", padx=10, pady=(4, 8))
        self.status_label = ttk.Label(status_bar, textvariable=self.status_v, style="Status.TLabel")
        self.status_label.pack(side="left")
        ttk.Label(status_bar, textvariable=self.status_detail_v, style="Muted.TLabel").pack(
            side="left", padx=10
        )
        ttk.Button(status_bar, text="Validate", command=self.validate_now).pack(side="right")

        self._build_manage_tab()
        self._build_logs_tab()
        self._build_settings_tab()
        self._build_about_tab()

    # ------------------------------------------------------------ manage tab
    def _build_manage_tab(self) -> None:
        list_frame = ttk.LabelFrame(self.tab_manage, text=" Proxies ")
        list_frame.pack(fill="both", expand=True, padx=6, pady=6)

        search = ttk.Frame(list_frame)
        search.pack(fill="x", padx=6, pady=(6, 0))
        ttk.Label(search, text="Search:").pack(side="left")
        ttk.Entry(search, textvariable=self.search_v).pack(
            side="left", fill="x", expand=True, padx=6
        )
        ttk.Button(search, text="Clear", command=lambda: self.search_v.set("")).pack(side="right")

        columns = ("name", "type", "local", "remote", "ip", "extra")
        self.tree = ttk.Treeview(list_frame, columns=columns, show="headings", selectmode="extended")
        headings = {
            "name": "Name",
            "type": "Type",
            "local": "Local Port",
            "remote": "Remote Port",
            "ip": "Local IP",
            "extra": "Extra keys",
        }
        widths = {"name": 160, "type": 60, "local": 80, "remote": 80, "ip": 100, "extra": 120}
        for column in columns:
            self.tree.heading(column, text=headings[column], command=lambda c=column: self.sort_by(c))
            self.tree.column(column, width=widths[column], anchor="w")
        self.tree.pack(fill="both", expand=True, side="left", padx=(6, 0), pady=6)
        bar = ttk.Scrollbar(list_frame, command=self.tree.yview)
        bar.pack(side="right", fill="y", pady=6, padx=(0, 6))
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.bind("<Double-1>", lambda _e: self.edit_selected())
        self.tree.bind("<Delete>", lambda _e: self.delete_selected())
        self.sort_column = "name"
        self.sort_reverse = False

        buttons = ttk.Frame(self.tab_manage)
        buttons.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Button(buttons, text="Add Proxy", command=self.add_proxy_dialog).pack(side="left")
        ttk.Button(buttons, text="Edit", command=self.edit_selected).pack(side="left", padx=6)
        ttk.Button(buttons, text="Duplicate", command=self.duplicate_selected).pack(side="left")
        ttk.Button(buttons, text="Delete Selected", command=self.delete_selected).pack(
            side="left", padx=6
        )
        self.manage_hint = ttk.Label(
            self.tab_manage, text="", style="Muted.TLabel", wraplength=700
        )
        self.manage_hint.pack(fill="x", padx=8, pady=(0, 4))
        self._set_hint("Double-click a proxy to edit it. Hidden proxies are kept when you filter.")

    def _set_hint(self, text: str, *, error: bool = False) -> None:
        if not hasattr(self, "manage_hint"):
            return
        try:
            self.manage_hint.configure(text=text, style="Error.TLabel" if error else "Muted.TLabel")
        except tk.TclError:
            pass

    def _schedule(self, delay_ms: int, callback) -> None:
        """Schedule a callback and remember it so shutdown can cancel it."""
        if self._closing:
            return
        try:
            after_id = self.root.after(delay_ms, callback)
        except tk.TclError:
            return
        self._after_ids.add(after_id)

    def _cancel_scheduled(self) -> None:
        ids = list(self._after_ids)
        self._after_ids.clear()
        if self._poll_after_id is not None:
            ids.append(self._poll_after_id)
            self._poll_after_id = None
        for after_id in ids:
            try:
                self.root.after_cancel(after_id)
            except tk.TclError:
                pass

    def stop_background_loops(self) -> None:
        """Cancel timers; safe to call from tests and from shutdown."""
        self._closing = True
        self._cancel_scheduled()

    # -------------------------------------------------------------- logs tab
    def _build_logs_tab(self) -> None:
        control = ttk.Frame(self.tab_logs)
        control.pack(fill="x", padx=6, pady=6)
        self.btn_start = ttk.Button(control, text="> START FRP <", command=self.start_frpc)
        self.btn_start.pack(side="left")
        self.btn_stop = ttk.Button(control, text="Stop", command=self.stop_frpc, state="disabled")
        self.btn_stop.pack(side="left", padx=6)
        self.btn_restart = ttk.Button(control, text="Restart", command=self.restart_frpc)
        self.btn_restart.pack(side="left")
        ttk.Button(control, text="Clear log", command=self.clear_log).pack(side="right")
        ttk.Button(control, text="Open log file", command=self.open_log_file).pack(
            side="right", padx=6
        )

        self.log_area = tk.Text(
            self.tab_logs,
            bg=self.theme.palette["log_bg"],
            fg=self.theme.palette["log_fg"],
            insertbackground=self.theme.palette["log_fg"],
            font=("Consolas", self.settings.get_int("font_size")),
            state="disabled",
            wrap="none",
        )
        self.log_area.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        scroll = ttk.Scrollbar(self.tab_logs, command=self.log_area.yview)
        scroll.place(relx=1.0, rely=1.0, anchor="se")
        self.log_area.configure(yscrollcommand=scroll.set)

    # ---------------------------------------------------------- settings tab
    def _build_settings_tab(self) -> None:
        notebook = ttk.Notebook(self.tab_settings)
        notebook.pack(fill="both", expand=True, padx=6, pady=6)
        general = ttk.Frame(notebook, padding=12)
        paths_tab = ttk.Frame(notebook, padding=12)
        appearance = ttk.Frame(notebook, padding=12)
        startup = ttk.Frame(notebook, padding=12)
        advanced = ttk.Frame(notebook, padding=12)
        notebook.add(general, text="General")
        notebook.add(paths_tab, text="Paths")
        notebook.add(appearance, text="Appearance")
        notebook.add(startup, text="Startup")
        notebook.add(advanced, text="Advanced")

        # General
        ttk.Checkbutton(
            general,
            text="Ask for confirmation before deleting proxies",
            variable=self.confirm_delete_v,
            command=self._save_settings_from_ui,
        ).pack(anchor="w", pady=3)
        ttk.Checkbutton(
            general,
            text="Check for the latest FRP release on the About tab",
            variable=self.check_updates_v,
            command=self._save_settings_from_ui,
        ).pack(anchor="w", pady=3)
        ttk.Checkbutton(
            general,
            text="Load the animated GIF on the About tab",
            variable=self.load_gif_v,
            command=self._save_settings_from_ui,
        ).pack(anchor="w", pady=3)
        ttk.Checkbutton(
            general,
            text="Minimize to the system tray",
            variable=self.minimize_tray_v,
            command=self._save_settings_from_ui,
        ).pack(anchor="w", pady=3)
        ttk.Checkbutton(
            general,
            text="Close button hides the window to the tray instead of quitting",
            variable=self.close_tray_v,
            command=self._save_settings_from_ui,
        ).pack(anchor="w", pady=3)
        ttk.Separator(general).pack(fill="x", pady=8)
        ttk.Label(general, text=f"Settings file: {self.settings.file}", style="Muted.TLabel").pack(anchor="w")
        ttk.Label(general, text=f"Data folder: {paths.data_dir()}", style="Muted.TLabel").pack(anchor="w")
        ttk.Button(general, text="Open data folder", command=self.open_data_folder).pack(
            anchor="w", pady=6
        )

        # Paths
        paths_tab.columnconfigure(1, weight=1)
        ttk.Label(paths_tab, text="frpc executable:").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(paths_tab, textvariable=self.exe_v).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(paths_tab, text="Browse", command=self.browse_exe).grid(row=0, column=2)

        download_bar = ttk.Frame(paths_tab)
        download_bar.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        self.download_btn = ttk.Button(
            download_bar, text="Download / Update frpc", command=self.open_frpc_updater
        )
        self.download_btn.pack(side="left")
        self.download_status_v = tk.StringVar(value="")
        ttk.Label(
            download_bar, textvariable=self.download_status_v, style="Muted.TLabel"
        ).pack(side="left", padx=10)
        self.download_progress = ttk.Progressbar(
            paths_tab, orient="horizontal", mode="determinate", maximum=100.0, length=420
        )
        self.download_progress.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(4, 0))

        ttk.Label(paths_tab, text="Config file:").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(paths_tab, textvariable=self.filepath_v).grid(row=1, column=1, sticky="ew", padx=6)
        ttk.Button(paths_tab, text="Browse", command=self.browse_toml).grid(row=1, column=2)
        ttk.Label(paths_tab, text="Server (host:port):").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Entry(paths_tab, textvariable=self.server_v).grid(
            row=2, column=1, columnspan=2, sticky="ew", padx=6
        )
        ttk.Label(
            paths_tab,
            text="IPv6 works too: use [fd00::1]:7000, or a bare address for port 7000.",
            style="Muted.TLabel",
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=(0, 8))
        ttk.Checkbutton(
            paths_tab,
            text="Detect frpc and TOML files automatically at startup",
            variable=self.auto_detect_v,
            command=self._save_settings_from_ui,
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=3)
        ttk.Button(paths_tab, text="Write server to config", command=self.write_server_to_config).grid(
            row=5, column=0, sticky="w", pady=8
        )
        ttk.Button(paths_tab, text="Auto-detect now", command=self.run_auto_detect).grid(
            row=5, column=1, sticky="w", pady=8
        )

        # Appearance
        ttk.Label(appearance, text="Theme:").pack(anchor="w")
        themes = ttk.Combobox(
            appearance,
            textvariable=self.theme_v,
            values=["system", "light", "dark"],
            state="readonly",
            width=12,
        )
        themes.pack(anchor="w", pady=(2, 10))
        themes.bind("<<ComboboxSelected>>", lambda _e: self._apply_theme())
        ttk.Label(appearance, text="Font size:").pack(anchor="w")
        ttk.Spinbox(
            appearance, from_=7, to=24, textvariable=self.font_size_v, width=6,
            command=self._apply_appearance,
        ).pack(anchor="w", pady=(2, 10))
        ttk.Label(appearance, text="Log lines kept in the window:").pack(anchor="w")
        ttk.Spinbox(
            appearance, from_=500, to=200000, increment=500, textvariable=self.log_lines_v,
            width=10,
        ).pack(anchor="w", pady=(2, 10))
        ttk.Button(appearance, text="Apply appearance", command=self._apply_appearance).pack(anchor="w")

        # Startup
        ttk.Checkbutton(
            startup,
            text="Run FRP-Gui when Windows starts",
            variable=self.windows_run_v,
            command=self._toggle_windows_autostart,
        ).pack(anchor="w", pady=4)
        ttk.Checkbutton(
            startup,
            text="Start frpc automatically when the app starts",
            variable=self.autostart_frp_v,
            command=self._save_settings_from_ui,
        ).pack(anchor="w", pady=4)
        self.autostart_info = ttk.Label(startup, text="", style="Muted.TLabel", wraplength=620)
        self.autostart_info.pack(anchor="w", pady=(6, 0))
        ttk.Button(startup, text="Refresh status", command=self._refresh_autostart_info).pack(
            anchor="w", pady=8
        )

        # Advanced
        advanced.columnconfigure(1, weight=1)
        ttk.Label(advanced, text="Working directory:").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(advanced, textvariable=self.working_dir_v).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(advanced, text="Browse", command=self.browse_working_dir).grid(row=0, column=2)
        ttk.Label(advanced, text="Extra frpc arguments:").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(advanced, textvariable=self.extra_args_v).grid(
            row=1, column=1, columnspan=2, sticky="ew", padx=6
        )
        ttk.Label(advanced, text="Log level:").grid(row=2, column=0, sticky="w", pady=4)
        log_level = ttk.Combobox(
            advanced, textvariable=self.log_level_v, values=["debug", "info", "warning", "error"],
            state="readonly", width=12,
        )
        log_level.grid(row=2, column=1, sticky="w", padx=6)
        log_level.bind("<<ComboboxSelected>>", lambda _e: self._apply_log_level())
        ttk.Checkbutton(
            advanced,
            text="Validate the configuration before every start",
            variable=self.check_on_start_v,
            command=self._save_settings_from_ui,
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=6)
        ttk.Label(advanced, text="Backups to keep per file:").grid(row=4, column=0, sticky="w", pady=4)
        ttk.Spinbox(advanced, from_=1, to=100, textvariable=self.backup_keep_v, width=6).grid(
            row=4, column=1, sticky="w", padx=6
        )
        ttk.Button(advanced, text="Save advanced settings", command=self._save_settings_from_ui).grid(
            row=5, column=0, sticky="w", pady=10
        )
        ttk.Button(advanced, text="Open backups folder", command=self.open_backups_folder).grid(
            row=5, column=1, sticky="w", pady=10
        )
        self._refresh_autostart_info()

    # ------------------------------------------------------------- about tab
    def _build_about_tab(self) -> None:
        ttk.Label(
            self.tab_about,
            text="Fast-Reverse-Proxy GUI",
            font=("Arial", 14, "bold"),
        ).pack(pady=(18, 2))
        ttk.Label(
            self.tab_about,
            text=f"Version {VERSION}\nDesigned for speed and simplicity.\nMade by ForterGames (Asanov Denis)",
            justify="center",
        ).pack(pady=4)
        self.version_label = ttk.Label(self.tab_about, text="Latest FRP version: not checked yet")
        self.version_label.pack(pady=6)
        self.gif_label = ttk.Label(self.tab_about, text="", compound="top", justify="center")
        self.gif_label.pack(pady=10)
        ttk.Button(self.tab_about, text="Check for updates", command=self.check_updates).pack(pady=4)

    # ----------------------------------------------------------- startup glue
    def _started_from_startup(self) -> bool:
        return "--startup" in (getattr(self, "_argv", []) or [])

    def _apply_startup_state(self) -> None:
        self._argv = list(sys.argv)
        self._start_minimized = self.settings.get_bool("start_minimized") or self._started_from_startup()

    def _on_startup_tasks(self) -> None:
        if self.settings.get_bool("auto_detect_on_start") and not self._paths_are_valid():
            self.run_auto_detect(quiet=True)
        if self.settings.get_bool("check_updates"):
            self.check_updates()

    def _paths_are_valid(self) -> bool:
        return Path(self.settings.get_str("exe_path")).is_file() and Path(
            self.settings.get_str("toml_path")
        ).is_file()

    # -------------------------------------------------------- config loading
    def _apply_settings_to_paths(self) -> None:
        self.filepath_v.set(self.settings.get_str("toml_path"))
        self.exe_v.set(self.settings.get_str("exe_path"))
        self.server_v.set(self.settings.get_str("server_addr"))

    def _on_config_path_changed(self) -> None:
        if self._syncing_settings or not hasattr(self, "tree"):
            return
        value = self.filepath_v.get().strip()
        if value and value != self.settings.get_str("toml_path"):
            self.settings.set("toml_path", value)
            self._save_settings_quietly()
            self._load_config()

    def _on_server_changed(self) -> None:
        if self._syncing_settings:
            return
        value = self.server_v.get().strip()
        if value and value != self.settings.get_str("server_addr"):
            self.settings.set("server_addr", value)
            self._save_settings_quietly()

    def _load_config(self, *, initial: bool = False, force: bool = False) -> None:
        path = self.settings.get_str("toml_path") or "frpc.toml"
        self.config = FrpcConfig(path)
        try:
            self.config.load()
            self.records = {record.uid: record for record in self.config.proxies()}
        except ConfigRepairedInMemoryError as exc:
            self._handle_recoverable_config(exc, defer=initial)
            return
        except ConfigError as exc:
            self.records = {}
            self.log.error("Config load failed: %s", exc)
            self._set_hint(f"Cannot read configuration: {exc}", error=True)
            self.status_detail_v.set("Configuration error")
            if not initial:
                messagebox.showerror("Configuration error", str(exc), parent=self.root)
        else:
            self._set_hint(
                f"{len(self.records)} proxies loaded from {path}. Hidden proxies are kept when filtering."
            )
            if self.config.has_server():
                host = self.config.server_addr or ""
                port = self.config.server_port or 7000
                self._syncing_settings = True
                try:
                    self.server_v.set(format_host_port(host, port))
                    self.settings.set("server_addr", format_host_port(host, port))
                finally:
                    self._syncing_settings = False
        self.refresh_tree()

    def _handle_recoverable_config(
        self, exc: ConfigRepairedInMemoryError, *, defer: bool = False
    ) -> None:
        """Offer to fix glued table headers written by FRP-Gui 1.3.

        The repaired document is already in memory, so the proxy list is usable
        immediately. The modal question is deferred when this runs during
        construction, because a dialog opened before the event loop starts would
        block startup.
        """
        self.records = {record.uid: record for record in self.config.proxies()}
        path = self.config.path
        self.log.warning("Recoverable config damage in %s: %s", path, exc.info.summary)
        self.status_detail_v.set("Configuration needs repair")
        self._set_hint(
            f"Configuration needs repair ({exc.info.summary}); refresh or restart to repair.",
            error=True,
        )
        self._apply_loaded_config_to_ui()
        if defer:
            self._schedule(400, lambda: self._prompt_config_repair(exc.info, path))
            return
        self._prompt_config_repair(exc.info, path)

    def _prompt_config_repair(self, info, path: Path) -> None:
        answer = messagebox.askyesno(
            "Repair configuration",
            f"{path.name} was damaged by an older FRP-Gui version:\n\n"
            f"    {info.summary}\n\n"
            "The last line of a proxy was glued to the next [[proxies]] header, "
            "which makes the file invalid TOML.\n\n"
            "Repair it now? A copy of the damaged file is kept as "
            f"{path.name}.corrupt and a timestamped backup is created.\n\n"
            "Choosing No keeps the file untouched; some proxies may not be editable.",
            parent=self.root,
        )
        if answer:
            try:
                self.config.apply_repair(backups_dir=paths.backups_dir())
            except (ConfigError, OSError) as repair_error:
                self.log.error("Config repair failed: %s", repair_error)
                self._set_hint(f"Repair failed: {repair_error}", error=True)
                messagebox.showerror(
                    "Repair configuration", str(repair_error), parent=self.root
                )
            else:
                self.log.info("Configuration %s repaired", path)
                self._set_hint(f"Configuration repaired ({info.summary}).")
                self.status_detail_v.set("")
        else:
            self._set_hint(
                f"Configuration left unchanged ({info.summary}); proxies are shown from memory.",
                error=True,
            )

    def _apply_loaded_config_to_ui(self, *, path: str | None = None) -> None:
        self.refresh_tree()
        count = len(self.records)
        self._set_hint(
            f"{count} proxies loaded from {path or self.settings.get_str('toml_path')}. "
            "Hidden proxies are kept when filtering."
        )
        if self.config.has_server():
            host = self.config.server_addr or ""
            port = self.config.server_port or 7000
            formatted = format_host_port(host, port)
            self._syncing_settings = True
            try:
                self.server_v.set(formatted)
                self.settings.set("server_addr", formatted)
            finally:
                self._syncing_settings = False

    def refresh_tree(self, *_args) -> None:
        if not hasattr(self, "tree"):
            return
        self._check_external_changes()
        selected = self._selected_uids()
        for item in self.tree.get_children():
            self.tree.delete(item)
        query = (self.search_v.get() or "").strip().lower()
        records = [
            r
            for r in self.records.values()
            if not query or self._record_matches(r, query)
        ]
        records.sort(key=self._sort_key, reverse=self.sort_reverse)
        for record in records:
            self.tree.insert(
                "",
                "end",
                iid=record.uid,
                values=(
                    record.name,
                    record.type,
                    record.local_port,
                    record.remote_port,
                    record.local_ip,
                    ", ".join(record.extra_keys),
                ),
            )
        for uid in selected:
            if uid in self.records:
                try:
                    self.tree.selection_add(uid)
                except tk.TclError:
                    pass

    @staticmethod
    @staticmethod
    def _record_matches(record: ProxyRecord, query: str) -> bool:
        haystack = " ".join(
            [record.name, record.type, record.local_port, record.remote_port, record.local_ip]
        ).lower()
        return query in haystack

    def _check_external_changes(self) -> None:
        """Pick up edits made by another tool before touching the document.

        Without this, a save would silently write an in-memory document parsed
        before the external edit, discarding that edit.
        """
        if self._external_check_paused:
            return
        try:
            changed = self.config.reload_if_changed()
        except ConfigError as exc:
            self.log.warning("External change check failed: %s", exc)
            self._external_check_paused = True
            return
        if not changed:
            return
        self.records = {record.uid: record for record in self.config.proxies()}
        if self.config.has_server():
            host = self.config.server_addr or ""
            port = self.config.server_port or 7000
            self._syncing_settings = True
            try:
                self.server_v.set(format_host_port(host, port))
            finally:
                self._syncing_settings = False
        self._set_hint("The configuration file changed on disk and was reloaded.")

    def _sort_key(self, record: ProxyRecord) -> Any:
        if self.sort_column in {"local", "remote"}:
            value = record.local_port if self.sort_column == "local" else record.remote_port
            try:
                return (0, int(value))
            except (TypeError, ValueError):
                return (1, 0)
        if self.sort_column == "name":
            return record.name.lower()
        if self.sort_column == "type":
            return record.type.lower()
        if self.sort_column == "ip":
            return record.local_ip.lower()
        return ", ".join(record.extra_keys).lower()

    def sort_by(self, column: str) -> None:
        if column == self.sort_column:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_column = column
            self.sort_reverse = False
        self.refresh_tree()

    def _selected_uids(self) -> list[str]:
        self._check_external_changes()
        selected = []
        for item in self.tree.selection():
            if item in self.records:
                selected.append(item)
        return selected

    # --------------------------------------------------------- proxy actions
    def add_proxy_dialog(self) -> None:
        if not self._ensure_config_writable():
            return
        names = {r.name for r in self.records.values()}

        def submit(proxy: ProxyInput) -> None:
            self._ensure_server_in_config()
            uid = self.config.add_proxy(proxy)
            self.config.save(backups_dir=paths.backups_dir(), create_backup=True)
            self._load_config()
            self._select_uid(uid)
            self._set_hint(f"Proxy {proxy.name!r} added.")

        ProxyDialog(
            self.root,
            title="Add proxy",
            on_submit=submit,
            existing_names=names,
        ).show()

    def edit_selected(self) -> None:
        uids = self._selected_uids()
        if not uids:
            messagebox.showinfo("Edit proxy", "Select a proxy first.", parent=self.root)
            return
        if len(uids) > 1:
            messagebox.showinfo("Edit proxy", "Select exactly one proxy to edit.", parent=self.root)
            return
        uid = uids[0]
        record = self.records[uid]
        position = list(self.records.keys()).index(uid)
        names = {r.name for r in self.records.values()}

        def submit(proxy: ProxyInput) -> None:
            self.config.update_proxy(uid, proxy)
            self.config.save(backups_dir=paths.backups_dir(), create_backup=True)
            self._load_config()
            # Position is stable across an in-place edit, unlike a name lookup
            # which would be ambiguous when duplicate names exist.
            ordered = list(self.records.keys())
            new_uid = ordered[position] if position < len(ordered) else uid
            self._select_uid(new_uid)
            self._set_hint(f"Proxy {proxy.name!r} updated.")

        ProxyDialog(
            self.root,
            title="Edit proxy",
            on_submit=submit,
            proxy=record,
            existing_names=names,
        ).show()

    def duplicate_selected(self) -> None:
        uids = self._selected_uids()
        if not uids:
            messagebox.showinfo("Duplicate proxy", "Select a proxy first.", parent=self.root)
            return
        try:
            new_uid = self.config.duplicate_proxy(uids[0])
            self.config.save(backups_dir=paths.backups_dir(), create_backup=True)
        except (ConfigError, ProxyNotFoundError) as exc:
            messagebox.showerror("Duplicate proxy", str(exc), parent=self.root)
            return
        self._load_config()
        self._select_uid(new_uid)
        self._set_hint("Proxy duplicated. Edit it to pick a different remote port if needed.")

    def delete_selected(self) -> None:
        uids = self._selected_uids()
        if not uids:
            messagebox.showinfo("Delete proxies", "Select one or more proxies first.", parent=self.root)
            return
        if self.settings.get_bool("confirm_delete"):
            label = self.records[uids[0]].name if len(uids) == 1 else f"{len(uids)} proxies"
            if not messagebox.askyesno("Delete", f"Delete {label}?", parent=self.root):
                return
        removed = self.config.delete_proxies(uids)
        if removed == 0:
            messagebox.showwarning(
                "Delete proxies",
                "The selected proxies are no longer in the configuration file. Reloading.",
                parent=self.root,
            )
            self._load_config()
            return
        try:
            self.config.save(backups_dir=paths.backups_dir(), create_backup=True)
        except ConfigError as exc:
            messagebox.showerror("Delete proxies", str(exc), parent=self.root)
            return
        self._load_config()
        self._set_hint(f"Deleted {removed} proxy(ies). Other proxies and unknown sections were kept.")

    def _select_uid(self, uid: str) -> None:
        if uid in self.records:
            try:
                self.tree.selection_set(uid)
                self.tree.see(uid)
            except tk.TclError:
                pass

    def _ensure_config_writable(self) -> bool:
        path = self.settings.get_str("toml_path")
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("Configuration", f"Cannot write to {path}: {exc}", parent=self.root)
            return False
        return True

    def _ensure_server_in_config(self) -> None:
        """Write serverAddr/serverPort only when the file has none.

        Existing values are never overwritten implicitly, so a server address
        typed in the GUI cannot silently replace a hand-tuned configuration.
        """
        if self.config.has_server():
            return
        try:
            host, port = parse_host_port(self.server_v.get(), default_port=7000)
        except AddressError:
            return
        self.config.set_server(host, port)

    def write_server_to_config(self) -> None:
        """Explicit action from the Paths section."""
        try:
            host, port = parse_host_port(self.server_v.get(), default_port=7000)
        except AddressError as exc:
            messagebox.showerror("Server", str(exc), parent=self.root)
            return
        try:
            self.config.set_server(host, port)
            backup = self.config.save(backups_dir=paths.backups_dir(), create_backup=True)
        except (ConfigError, OSError) as exc:
            messagebox.showerror("Server", f"Could not save: {exc}", parent=self.root)
            return
        self.settings.set("server_addr", format_host_port(host, port))
        self._save_settings_quietly()
        suffix = f" Backup: {backup.name}" if backup else ""
        self._set_hint(f"serverAddr/serverPort written to the config.{suffix}")

    # ----------------------------------------------------------- browse/detect
    def browse_toml(self) -> None:
        current = self.filepath_v.get()
        initial = str(Path(current).parent) if current else str(Path.home())
        chosen = filedialog.askopenfilename(
            parent=self.root,
            title="Select frpc configuration",
            initialdir=initial,
            filetypes=[("TOML", "*.toml"), ("All files", "*.*")],
        )
        if chosen:
            self.filepath_v.set(chosen)
            self._load_config(force=True)

    def browse_exe(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self.root,
            title="Select frpc executable",
            filetypes=[("Executable", "*.exe"), ("All files", "*.*")],
        )
        if chosen:
            self.exe_v.set(chosen)
            self.settings.set("exe_path", chosen)
            self._save_settings_quietly()

    def open_frpc_updater(self) -> None:
        """Open the download/update dialog from Settings -> Paths."""
        dialog = FrpcUpdaterDialog(
            self.root,
            self.dispatcher,
            current_version=self._detect_frpc_version(),
            target_path=paths.bin_binary_path(),
            frpc_running=self.manager.is_running(),
            stop_frpc=self.stop_frpc,
            wait_for_stop=lambda: self.manager.wait_stopped(timeout=15.0),
            on_installed=self._on_frpc_installed,
        )
        dialog.grab_set()

    def _detect_frpc_version(self) -> str | None:
        exe = self.exe_v.get().strip()
        if not exe or not Path(exe).is_file():
            return None
        return detect_local_version(exe)

    def _on_frpc_installed(self, result, version: str) -> None:
        """Adopt the freshly downloaded binary (main thread)."""
        self.exe_v.set(str(result.path))
        self.settings.set("exe_path", str(result.path))
        self._save_settings_quietly()
        self.download_status_v.set(f"frpc v{version} ready: {result.path.name}")
        self.download_progress["value"] = 100.0
        self._set_hint(f"frpc v{version} installed to {result.path} and selected as the executable.")
        self.log.info("frpc %s installed at %s", version, result.path)

    def browse_working_dir(self) -> None:
        chosen = filedialog.askdirectory(parent=self.root, title="Select working directory")
        if chosen:
            self.working_dir_v.set(chosen)
            self._save_settings_from_ui()

    def run_auto_detect(self, quiet: bool = False) -> None:
        def work() -> None:
            try:
                result = discovery.discover()
            except Exception as exc:
                self.dispatcher.post(self._on_detect_failed, exc, quiet)
                return
            self.dispatcher.post(self._on_detected, result, quiet)

        threading.Thread(target=work, name="discovery", daemon=True).start()

    def _on_detect_failed(self, exc: Exception, quiet: bool) -> None:
        if not quiet:
            messagebox.showerror("Auto-detect", str(exc), parent=self.root)

    def _on_detected(self, result: discovery.DiscoveryResult, quiet: bool) -> None:
        exe = self.exe_v.get().strip()
        config = self.filepath_v.get().strip()
        changed = False
        if result.executables and (not Path(exe).is_file()):
            self.exe_v.set(str(result.executables[0]))
            self.settings.set("exe_path", str(result.executables[0]))
            changed = True
        if result.configs and not Path(config).is_file():
            best = result.configs[0]
            self.filepath_v.set(str(best))
            self.settings.set("toml_path", str(best))
            changed = True
        if changed:
            self._save_settings_quietly()
            self._load_config(force=True)
        if not quiet:
            found_exe = len(result.executables)
            found_cfg = len(result.configs)
            messagebox.showinfo(
                "Auto-detect",
                f"Found {found_exe} frpc executable(s) and {found_cfg} TOML file(s) in "
                f"{result.scanned_dirs} folders ({result.elapsed:.1f}s).",
                parent=self.root,
            )

    # ------------------------------------------------------------- frpc control
    def start_frpc(self) -> None:
        if self.manager.is_running():
            return
        exe = self.exe_v.get().strip()
        config = self.filepath_v.get().strip()
        if not Path(exe).is_file():
            messagebox.showerror("Start frpc", f"frpc executable not found: {exe}", parent=self.root)
            return
        if not Path(config).is_file():
            messagebox.showerror("Start frpc", f"Configuration not found: {config}", parent=self.root)
            return
        if self.settings.get_bool("config_check_on_start"):
            result = validate_config_file(config)
            if not result.ok:
                show_validation_result(self.root, "Cannot start frpc", result)
                return
        try:
            self.manager.start(
                exe,
                config,
                workdir=self.working_dir_v.get().strip() or None,
                extra_args=self.extra_args_v.get(),
            )
        except ProcessError as exc:
            messagebox.showerror("Start frpc", str(exc), parent=self.root)
            return
        self._append_log(f"[gui] Starting frpc with {config}\n")
        self._update_buttons(running=True)
        self.status_detail_v.set("")

    def stop_frpc(self, *, quiet: bool = False) -> None:
        if not self.manager.is_running():
            if not quiet:
                self._append_log("[gui] frpc is not running\n")
            return
        self._update_buttons(running=True, stopping=True)
        self._append_log("[gui] Stopping frpc...\n")
        threading.Thread(
            target=self._stop_worker, name="frpc-stop", daemon=True
        ).start()

    def _stop_worker(self) -> None:
        self.manager.stop(timeout=5.0)

    def restart_frpc(self) -> None:
        if not self.manager.is_running():
            self.start_frpc()
            return
        self._append_log("[gui] Restart requested\n")
        self._update_buttons(running=True, stopping=True)

        def worker() -> None:
            self.manager.stop(timeout=5.0)
            self.dispatcher.post(self._restart_after_stop)

        threading.Thread(target=worker, name="frpc-restart", daemon=True).start()

    def _restart_after_stop(self) -> None:
        if self._closing:
            return
        self._update_buttons(running=False)
        self.start_frpc()

    def validate_now(self) -> None:
        result = validate_config_file(self.filepath_v.get().strip())
        show_validation_result(self.root, "Validation", result)

    def _poll_process_events(self) -> None:
        if self._closing:
            return
        try:
            while True:
                event = self._process_events.get_nowait()
                self._handle_process_event(event)
        except queue.Empty:
            pass
        self._update_status_line()
        if self._closing:
            return
        try:
            # One-shot chain: only the live timer id is remembered, so a long
            # session does not accumulate thousands of stale ids.
            if self._poll_after_id is not None:
                self._after_ids.discard(self._poll_after_id)
            self._poll_after_id = self.root.after(STATUS_POLL_MS, self._poll_process_events)
            self._after_ids.add(self._poll_after_id)
        except tk.TclError:
            self._poll_after_id = None

    def _handle_process_event(self, event: ProcessEvent) -> None:
        if event.kind == "log":
            self._append_log(event.text)
            self.frpc_log.append(event.text)
            return
        if event.kind == "state":
            if event.state == "stopping":
                self._append_log("[gui] stop requested\n")
                self._update_buttons(running=True, stopping=True)
            elif event.state == "running":
                self._append_log("[gui] frpc started\n")
                self._update_buttons(running=True)
                self._set_tray_status("Running")
            elif event.state == "crashed":
                self._append_log(f"[gui] {event.detail or 'frpc crashed'}\n")
                self._update_buttons(running=False)
                self._set_tray_status("Stopped")
                if self.tray:
                    self.tray.notify(event.detail or "frpc crashed", "FRPC stopped")
            return
        if event.kind == "exit":
            self._update_buttons(running=False)
            self._set_tray_status("Stopped")
            detail = event.detail or f"exit code {event.exit_code}"
            self._append_log(f"[gui] {detail}\n")
            if event.exit_code not in (0, None) and event.state != "stopped":
                self.status_detail_v.set(f"Last exit: {event.exit_code}")

    def _update_buttons(self, *, running: bool, stopping: bool = False) -> None:
        if not hasattr(self, "btn_start"):
            return
        start_state = "disabled" if (running or stopping) else "normal"
        stop_state = "normal" if (running and not stopping) else "disabled"
        self.btn_start.configure(state=start_state)
        self.btn_stop.configure(state=stop_state)

    def _update_status_line(self) -> None:
        status = self.manager.status
        if status.state == "running":
            minutes, seconds = divmod(int(status.uptime), 60)
            line = f"FRPC running (pid {status.pid}) — uptime {minutes:02d}:{seconds:02d}"
        elif status.state == "stopping":
            line = "Stopping frpc..."
        elif status.state == "crashed":
            line = f"FRPC crashed (exit code {status.exit_code})"
        elif status.state == "starting":
            line = "Starting frpc..."
        else:
            line = "FRPC stopped"
        if line != self._last_status_line:
            self._last_status_line = line
            self.status_v.set(line)
            if not self.tray:
                return
            self._set_tray_status("Running" if status.state == "running" else "Stopped")

    def _set_tray_status(self, value: str) -> None:
        if self.tray:
            self.tray.set_status(value)

    # -------------------------------------------------------------- app log UI
    def _append_log(self, text: str) -> None:
        if not text:
            return
        try:
            self.log_area.configure(state="normal")
            self.log_area.insert("end", text)
            max_lines = self.settings.get_int("log_max_lines")
            lines = int(self.log_area.index("end-1c").split(".")[0])
            if lines > max_lines:
                self.log_area.delete("1.0", f"{lines - max_lines}.0")
            self.log_area.see("end")
            self.log_area.configure(state="disabled")
        except tk.TclError:
            pass

    def clear_log(self) -> None:
        try:
            self.log_area.configure(state="normal")
            self.log_area.delete("1.0", "end")
            self.log_area.configure(state="disabled")
        except tk.TclError:
            pass

    def open_log_file(self) -> None:
        self._open_path(self.frpc_log.path)

    def open_data_folder(self) -> None:
        self._open_path(paths.data_dir())

    def open_backups_folder(self) -> None:
        self._open_path(paths.backups_dir())

    def _open_path(self, path: Path | str) -> None:
        try:
            if os.name == "nt":
                os.startfile(str(path))  # type: ignore[attr-defined]
            else:
                import subprocess
                import sys

                opener = "open" if sys.platform == "darwin" else "xdg-open"
                subprocess.Popen([opener, str(path)])
        except OSError as exc:
            messagebox.showerror("Open", str(exc), parent=self.root)

    # ------------------------------------------------------------- settings IO
    def _save_settings_quietly(self) -> None:
        try:
            self.settings.save(create_backup=False)
        except OSError as exc:
            self.log.error("Saving settings failed: %s", exc)
            self.status_detail_v.set("Could not save settings")

    def _save_settings_from_ui(self) -> None:
        if self._syncing_settings:
            return
        updates = {
            "exe_path": self.exe_v.get().strip(),
            "toml_path": self.filepath_v.get().strip(),
            "server_addr": self.server_v.get().strip(),
            "working_dir": self.working_dir_v.get().strip(),
            "frpc_extra_args": self.extra_args_v.get().strip(),
            "theme": self.theme_v.get(),
            "font_size": self.font_size_v.get(),
            "log_max_lines": self.log_lines_v.get(),
            "confirm_delete": bool(self.confirm_delete_v.get()),
            "check_updates": bool(self.check_updates_v.get()),
            "load_gif": bool(self.load_gif_v.get()),
            "minimize_to_tray": bool(self.minimize_tray_v.get()),
            "close_to_tray": bool(self.close_tray_v.get()),
            "windows_run": bool(self.windows_run_v.get()),
            "autostart_frp": bool(self.autostart_frp_v.get()),
            "auto_detect_on_start": bool(self.auto_detect_v.get()),
            "config_check_on_start": bool(self.check_on_start_v.get()),
            "log_level": self.log_level_v.get(),
            "backup_keep": self.backup_keep_v.get(),
        }
        self.settings.update(updates)
        try:
            self.settings.save(create_backup=True)
        except OSError as exc:
            messagebox.showerror("Settings", f"Could not save settings: {exc}", parent=self.root)

    def _apply_theme(self) -> None:
        mode = self.theme_v.get()
        resolved = self.theme.apply(mode)
        self.settings.set("theme", mode)
        self._save_settings_quietly()
        self.log_area.configure(
            bg=self.theme.palette["log_bg"],
            fg=self.theme.palette["log_fg"],
            insertbackground=self.theme.palette["log_fg"],
        )
        self._set_hint(f"Theme applied: {resolved}.")

    def _apply_appearance(self) -> None:
        size = self.font_size_v.get()
        self.settings.set("font_size", size)
        self.settings.set("log_max_lines", self.log_lines_v.get())
        self._save_settings_from_ui()
        self.theme.row_height = max(22, int(size) + 12)
        self.theme.apply(self.theme_v.get())
        try:
            self.log_area.configure(font=("Consolas", int(size)))
        except (tk.TclError, ValueError):
            pass

    def _apply_log_level(self) -> None:
        level = self.log_level_v.get()
        self.settings.set("log_level", level)
        setup_logging(level)
        self._save_settings_quietly()

    def _toggle_windows_autostart(self) -> None:
        enabled = bool(self.windows_run_v.get())
        try:
            autostart.set_enabled(enabled)
        except autostart.AutostartError as exc:
            messagebox.showerror("Startup", str(exc), parent=self.root)
            self.windows_run_v.set(autostart.is_enabled())
            return
        self.settings.set("windows_run", enabled)
        self._save_settings_quietly()
        self._refresh_autostart_info()

    def _sync_autostart_registry(self) -> None:
        want = self.settings.get_bool("windows_run")
        try:
            if want != autostart.is_enabled():
                autostart.set_enabled(want)
        except autostart.AutostartError as exc:
            self.log.warning("Autostart sync failed: %s", exc)

    def _refresh_autostart_info(self) -> None:
        status = autostart.status()
        if not status.supported:
            text = "Windows startup is not available on this platform."
        elif status.enabled:
            ok, problem = autostart.verify(status.command)
            text = f"Registered: {status.command}"
            if not ok:
                text = f"Registered entry looks broken ({problem}): {status.command}"
        else:
            text = "Not registered in the Windows Run key."
        try:
            self.autostart_info.configure(text=text)
        except (tk.TclError, AttributeError):
            pass

    # ---------------------------------------------------------------- about
    def check_updates(self) -> None:
        self.version_label.configure(text="Latest FRP version: checking...")
        self._load_gif()
        threading.Thread(target=self._check_updates_worker, name="updates", daemon=True).start()

    def _check_updates_worker(self) -> None:
        info = fetch_latest()
        self.dispatcher.post(self._on_update_info, info)

    def _on_update_info(self, info) -> None:
        if info.error or not info.version:
            self.version_label.configure(text="Latest FRP version: unavailable (network error)")
        else:
            self.version_label.configure(text=f"Latest FRP version: {info.version}")

    def _load_gif(self) -> None:
        if not self.settings.get_bool("load_gif"):
            return
        if self._gif_player is not None and self._gif_player.has_frames:
            return
        if self._gif_player is None:
            self._gif_player = GifPlayer(self.gif_label)
        self.gif_label.configure(text="Loading...")

        def worker() -> None:
            try:
                raw = fetch_bytes(GIF_URL)
            except Exception as exc:  # network errors must not crash the worker
                self.dispatcher.post(self._on_gif_failed, str(exc))
                return
            self.dispatcher.post(self._on_gif_bytes, raw)

        threading.Thread(target=worker, name="gif", daemon=True).start()

    def _on_gif_bytes(self, raw: bytes) -> None:
        assert self._gif_player is not None
        count = self._gif_player.load_bytes(raw)
        if count:
            self._gif_player.show_text("")
            self._gif_player.start()
        else:
            self._gif_player.show_text("Could not decode the GIF")

    def _on_gif_failed(self, message: str) -> None:
        self.log.info("GIF not loaded: %s", message)
        if self._gif_player is not None:
            self._gif_player.show_text("Could not load the GIF (offline?)")

    # ----------------------------------------------------------------- tray
    def setup_tray(self, *, enabled: bool = True) -> None:
        if self.tray is not None or not enabled:
            return
        tray = TrayIcon(
            self.root,
            self.dispatcher.post,
            on_restore=self.show_window,
            on_start=self.start_frpc,
            on_stop=self.stop_frpc,
            on_quit=self.request_quit,
        )
        if tray.start():
            self.tray = tray
            self.log.info("Tray icon started")
        else:
            self.tray = None

    def show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.attributes("-topmost", True)
            self.root.after(150, lambda: self.root.attributes("-topmost", False))
        except tk.TclError:
            pass

    def _hide_to_tray(self) -> None:
        if self.tray is None:
            self.setup_tray(enabled=True)
        if self.tray is None:
            # No tray backend available: do not trap the user in a window they
            # cannot close. Minimizing still works through the taskbar.
            self.root.iconify()
            return
        self.root.withdraw()

    def on_minimize(self, event: tk.Event) -> None:
        if event.widget is self.root and self.root.state() == "iconic":
            if self.settings.get_bool("minimize_to_tray") and self.tray is not None:
                self.root.after(10, self._hide_to_tray)

    def on_close_request(self) -> None:
        if self.settings.get_bool("close_to_tray"):
            if self.tray is None:
                self.setup_tray(enabled=True)
            if self.tray is not None:
                self.root.withdraw()
                return
            # Tray is unavailable: fall through and quit instead of hiding.
        self.request_quit()

    def request_quit(self) -> None:
        if self._closing:
            return
        self._closing = True
        self.root.withdraw()
        try:
            self._save_settings_quietly()
        finally:
            self.root.after(10, self._finish_exit)

    def _finish_exit(self) -> None:
        self.dispatcher.close()
        self._cancel_scheduled()
        if self._gif_player is not None:
            self._gif_player.stop()
        if self.tray is not None:
            self.tray.stop()
            self.tray = None
        try:
            self.manager.shutdown()
        except Exception:
            self.log.exception("Error while stopping frpc")
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def report_callback_exception(self, exc_type, exc, tb) -> None:
        self.log.error("Unhandled UI error", exc_info=(exc_type, exc, tb))
        try:
            messagebox.showerror("Unexpected error", f"{exc_type.__name__}: {exc}", parent=self.root)
        except tk.TclError:
            pass
