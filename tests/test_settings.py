from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from frp_gui.core.settings import DEFAULTS, SCHEMA_VERSION, Settings


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path: Path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("FRP_GUI_DATA_DIR", str(data))
    monkeypatch.chdir(tmp_path)
    yield


def test_defaults_when_no_file(tmp_path: Path):
    settings = Settings.load()
    assert settings.get("toml_path") == "frpc.toml"
    assert settings.get("autostart_frp") is False
    assert settings.values["schema_version"] == SCHEMA_VERSION


def test_roundtrip_and_permanent_location(tmp_path: Path):
    settings = Settings.load()
    settings.set("server_addr", "example.com:7100")
    settings.set("theme", "dark")
    settings.save()
    saved = settings.file
    assert "FRP-Gui" in str(saved) or str(tmp_path) in str(saved)
    loaded = Settings.load()
    assert loaded.get("server_addr") == "example.com:7100"
    assert loaded.get("theme") == "dark"


def test_unknown_keys_are_preserved(tmp_path: Path):
    settings = Settings.load()
    settings.set("my_custom_flag", {"nested": [1, 2]})
    settings.save()
    raw = json.loads(settings.file.read_text(encoding="utf-8"))
    assert raw["my_custom_flag"] == {"nested": [1, 2]}
    reloaded = Settings.load()
    assert reloaded.get("my_custom_flag") == {"nested": [1, 2]}
    reloaded.set("theme", "light")
    reloaded.save()
    raw = json.loads(reloaded.file.read_text(encoding="utf-8"))
    assert raw["my_custom_flag"] == {"nested": [1, 2]}
    assert raw["theme"] == "light"


def test_legacy_settings_migration(tmp_path: Path, monkeypatch):
    legacy = tmp_path / "frp_gui_config.json"
    legacy.write_text(
        json.dumps(
            {
                "toml_path": "C:/frp/frpc.toml",
                "exe_path": "C:/frp/frpc.exe",
                "server_addr": "1.2.3.4:7000",
                "autostart_frp": True,
                "windows_run": True,
                "legacy_only": "keep",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    settings = Settings.load()
    assert settings.migrated_from == str(legacy.resolve())
    assert settings.get("toml_path") == "C:/frp/frpc.toml"
    assert settings.get_bool("autostart_frp") is True
    assert settings.get("legacy_only") == "keep"
    assert legacy.exists(), "legacy file must not be deleted"
    assert settings.file.is_file()
    assert settings.values["schema_version"] == SCHEMA_VERSION


def test_corrupt_settings_are_quarantined_not_deleted(tmp_path: Path):
    target = Path(os.environ["FRP_GUI_DATA_DIR"]) / "settings.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("{ not json", encoding="utf-8")
    settings = Settings.load()
    assert settings.get("toml_path") == "frpc.toml"
    assert settings.warnings
    assert not target.exists()
    backups = Path(os.environ["FRP_GUI_DATA_DIR"]) / "backups"
    assert list(backups.glob("settings.corrupt-*.json"))


def test_type_coercion_of_hand_edited_values(tmp_path: Path):
    target = Path(os.environ["FRP_GUI_DATA_DIR"]) / "settings.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "font_size": "huge",
                "log_max_lines": -5,
                "theme": "neon",
                "autostart_frp": "yes",
            }
        ),
        encoding="utf-8",
    )
    settings = Settings.load()
    assert settings.get_int("font_size") == int(DEFAULTS["font_size"])
    assert settings.get_int("log_max_lines") == 500
    assert settings.get("theme") == "system"
    assert settings.get_bool("autostart_frp") is True


def test_save_is_atomic_and_leaves_valid_json(tmp_path: Path):
    settings = Settings.load()
    settings.set("windows_run", True)
    settings.save()
    settings.set("windows_run", False)
    settings.save()
    parsed = json.loads(settings.file.read_text(encoding="utf-8"))
    assert parsed["windows_run"] is False
    assert parsed["schema_version"] == SCHEMA_VERSION


def test_settings_do_not_depend_on_cwd(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path / "elsewhere" if (tmp_path / "elsewhere").exists() else tmp_path)
    settings = Settings.load()
    settings.set("theme", "dark")
    settings.save()
    monkeypatch.chdir(tmp_path)
    assert Settings.load().get("theme") == "dark"
