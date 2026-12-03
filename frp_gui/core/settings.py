"""Persistent application settings (v1.4).

Settings live in a per-user directory (``%APPDATA%/FRP-Gui/settings.json`` on
Windows) so they survive a changed working directory and a PyInstaller launch.
The legacy ``frp_gui_config.json`` from 1.3 is imported once, never deleted.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..utils.atomic import atomic_write_text, quarantine_corrupt
from ..utils import paths

SCHEMA_VERSION = 2

DEFAULT_THEME = "system"

DEFAULTS: dict[str, Any] = {
    "schema_version": SCHEMA_VERSION,
    # General
    "confirm_delete": True,
    "check_updates": True,
    "load_gif": True,
    "minimize_to_tray": True,
    "close_to_tray": True,
    "start_minimized": False,
    # Paths
    "toml_path": "frpc.toml",
    "exe_path": "frpc.exe" if os.name == "nt" else "./frpc",
    "server_addr": "127.0.0.1:7000",
    "auto_detect_on_start": True,
    # Appearance
    "theme": DEFAULT_THEME,
    "font_size": 10,
    "log_max_lines": 5000,
    # Startup / process
    "windows_run": False,
    "autostart_frp": False,
    "working_dir": "",
    # Advanced
    "frpc_extra_args": "",
    "config_check_on_start": True,
    "log_level": "info",
    "backup_keep": 15,
    "poll_interval_ms": 250,
}

KNOWN_KEYS = frozenset(DEFAULTS)


class SettingsError(Exception):
    pass


@dataclass
class Settings:
    values: dict[str, Any] = field(default_factory=lambda: dict(DEFAULTS))
    unknown: dict[str, Any] = field(default_factory=dict)
    path: Path | None = None
    migrated_from: str | None = None
    loaded_from: str | None = None
    warnings: list[str] = field(default_factory=list)

    # ------------------------------------------------------------- accessors
    def get(self, key: str, default: Any = None) -> Any:
        if key in self.values:
            return self.values[key]
        if key in self.unknown:
            return self.unknown[key]
        return DEFAULTS.get(key, default)

    def get_bool(self, key: str) -> bool:
        return bool(self.get(key))

    def get_int(self, key: str, minimum: int | None = None, maximum: int | None = None) -> int:
        try:
            value = int(self.get(key))
        except (TypeError, ValueError):
            value = int(DEFAULTS.get(key, 0))
        if minimum is not None:
            value = max(minimum, value)
        if maximum is not None:
            value = min(maximum, value)
        return value

    def get_str(self, key: str) -> str:
        value = self.get(key)
        return "" if value is None else str(value)

    def set(self, key: str, value: Any) -> None:
        if key in self.unknown:
            del self.unknown[key]
        self.values[key] = value

    def update(self, mapping: dict[str, Any]) -> None:
        for key, value in mapping.items():
            self.set(key, value)

    def to_mapping(self) -> dict[str, Any]:
        merged: dict[str, Any] = dict(self.unknown)
        merged.update(self.values)
        return merged

    # ------------------------------------------------------------- persistence
    @property
    def file(self) -> Path:
        return self.path or paths.default_settings_path()

    def save(self, *, create_backup: bool = True) -> Path | None:
        payload = json.dumps(self.to_mapping(), indent=2, ensure_ascii=False, sort_keys=True)
        target = self.file
        self.path = target
        backup = atomic_write_text(
            target,
            payload + "\n",
            create_backup=create_backup,
            backups_dir=paths.backups_dir(),
            keep_backups=10,
        )
        return backup

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Settings":
        settings = cls(path=Path(path) if path else paths.default_settings_path())
        target = settings.file
        if target.is_file():
            settings._load_file(target)
            settings._normalize()
            return settings

        legacy = paths.legacy_settings_candidates()
        if legacy:
            settings._load_legacy(legacy[0])
            settings._normalize()
            settings.migrated_from = str(legacy[0])
            try:
                settings.save(create_backup=False)
            except OSError as exc:
                settings.warnings.append(f"Migrated settings could not be written: {exc}")
            return settings

        settings._normalize()
        return settings

    def _load_file(self, target: Path) -> None:
        try:
            raw = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            self.warnings.append(f"Settings file is unreadable ({exc}); using defaults.")
            moved = quarantine_corrupt(target, paths.backups_dir())
            if moved:
                self.warnings.append(f"Unreadable settings moved to {moved}")
            return
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            self.warnings.append(f"Settings file is not valid JSON ({exc}); using defaults.")
            moved = quarantine_corrupt(target, paths.backups_dir())
            if moved:
                self.warnings.append(f"Corrupt settings moved to {moved}")
            return
        if not isinstance(data, dict):
            self.warnings.append("Settings file must contain a JSON object; using defaults.")
            return
        self.loaded_from = str(target)
        self._merge(data)

    def _load_legacy(self, target: Path) -> None:
        mapping = {
            "toml_path": "toml_path",
            "exe_path": "exe_path",
            "server_addr": "server_addr",
            "autostart_frp": "autostart_frp",
            "windows_run": "windows_run",
        }
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.warnings.append(f"Legacy settings could not be imported ({exc}); using defaults.")
            return
        if not isinstance(data, dict):
            self.warnings.append("Legacy settings are not a JSON object; using defaults.")
            return
        self.loaded_from = str(target)
        for old_key, new_key in mapping.items():
            if old_key in data:
                self.values[new_key] = data[old_key]
        for key, value in data.items():
            if key not in mapping:
                self.unknown[key] = value

    def _merge(self, data: dict[str, Any]) -> None:
        for key, value in data.items():
            if key in KNOWN_KEYS:
                self.values[key] = value
            else:
                # Preserve settings written by future/unknown versions.
                self.unknown[key] = value

    def _normalize(self) -> None:
        for key, default in DEFAULTS.items():
            if key not in self.values:
                self.values[key] = default
        version = self.values.get("schema_version")
        try:
            version_int = int(version)
        except (TypeError, ValueError):
            version_int = 0
        self.values["schema_version"] = SCHEMA_VERSION
        if version_int < SCHEMA_VERSION and self.migrated_from:
            self.warnings.append("Settings were migrated from FRP-Gui 1.3 format.")
        # Coerce primitive types so a hand-edited file cannot crash the UI.
        for key in ("confirm_delete", "check_updates", "load_gif", "minimize_to_tray",
                    "close_to_tray", "start_minimized", "windows_run", "autostart_frp",
                    "auto_detect_on_start", "config_check_on_start"):
            self.values[key] = bool(self.values.get(key))
        for key, low, high in (
            ("font_size", 7, 24),
            ("log_max_lines", 500, 200_000),
            ("backup_keep", 1, 100),
            ("poll_interval_ms", 50, 5000),
        ):
            try:
                number = int(self.values.get(key, DEFAULTS[key]))
            except (TypeError, ValueError):
                number = int(DEFAULTS[key])
            self.values[key] = max(low, min(high, number))
        for key in ("toml_path", "exe_path", "server_addr", "theme", "working_dir",
                    "frpc_extra_args", "log_level"):
            value = self.values.get(key, DEFAULTS[key])
            self.values[key] = DEFAULTS[key] if value is None else str(value)
        if self.values["theme"] not in {"system", "light", "dark"}:
            self.values["theme"] = DEFAULT_THEME
        if self.values["log_level"] not in {"debug", "info", "warning", "error"}:
            self.values["log_level"] = "info"
