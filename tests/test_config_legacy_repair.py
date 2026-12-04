"""Compatibility with configs damaged by FRP-Gui 1.3.

1.3 appended ``[[proxies]]`` without a preceding newline when the file did not
end with one, producing lines like ``remotePort = 48010[[proxies]]``. tomlkit
then fails with "Invalid number". 1.4 must (a) never produce such a file and
(b) recover an existing one without data loss.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import tomlkit

from frp_gui.core.config import (
    ConfigError,
    ConfigRepairedInMemoryError,
    FrpcConfig,
    normalize_toml_text,
    repair_glued_headers,
)


def write(tmp_path: Path, text: str, name: str = "frpc.toml") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


# The exact shape reported by users: the last line of a proxy glued to the next
# section header, which tomlkit rejects as an invalid number.
GLUED = """\
serverAddr = "203.0.113.5"
serverPort = 7000

[[proxies]]
name = "apollo-tcp-48002"
type = "tcp"
localIP = "127.0.0.1"
localPort = 48002
remotePort = 48002

[[proxies]]
name = "apollo-udp-48010"
type = "udp"
localIP = "127.0.0.1"
localPort = 48010
remotePort = 48010[[proxies]]
name = "OpenCode"
type = "tcp"
localIP = "127.0.0.1"
localPort = 28894
remotePort = 28894
"""


def test_glued_file_is_rejected_by_raw_tomlkit():
    """Documents the bug: this is exactly what 1.3 produced."""
    with pytest.raises(Exception) as excinfo:
        tomlkit.parse(GLUED)
    assert "number" in str(excinfo.value).lower()


def test_glued_file_is_recovered_without_data_loss(tmp_path: Path):
    path = write(tmp_path, GLUED)
    config = FrpcConfig(path)
    with pytest.raises(ConfigRepairedInMemoryError) as excinfo:
        config.load()

    error = excinfo.value
    assert error.count == 1
    assert error.lines == (16,)

    names = [record.name for record in config.proxies()]
    assert names == ["apollo-tcp-48002", "apollo-udp-48010", "OpenCode"]
    ports = [(r.local_port, r.remote_port) for r in config.proxies()]
    assert ("48010", "48010") in ports
    assert ("28894", "28894") in ports

    # Nothing is written until the user accepts the repair.
    assert "48010[[proxies]]" in path.read_text(encoding="utf-8")


def test_apply_repair_writes_valid_file_and_keeps_original(tmp_path: Path):
    path = write(tmp_path, GLUED)
    backups = tmp_path / "backups"
    config = FrpcConfig(path)
    with pytest.raises(ConfigRepairedInMemoryError):
        config.load()

    backup = config.apply_repair(backups_dir=backups)

    repaired = path.read_text(encoding="utf-8")
    assert "[[proxies]]" in repaired
    assert "48010[[proxies]]" not in repaired
    assert repaired.endswith("\n")
    # Re-parses cleanly and keeps every proxy.
    again = FrpcConfig(path)
    again.load()
    assert [r.name for r in again.proxies()] == [
        "apollo-tcp-48002",
        "apollo-udp-48010",
        "OpenCode",
    ]
    # Damaged original preserved verbatim, plus a timestamped backup.
    corrupt = path.with_name("frpc.toml.corrupt")
    assert corrupt.is_file()
    assert "48010[[proxies]]" in corrupt.read_text(encoding="utf-8")
    assert backup is not None and backup.is_file()
    assert "48010[[proxies]]" in backup.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "line,expected_count",
    [
        ("remotePort = 48010[[proxies]]", 1),
        ('customDomains = "a.example"[[proxies]]', 1),
        ('x = "value"[webServer]', 1),
        ("ports = [1, 2][[proxies]]", 1),
        ("# comment[[proxies]]", 0),
        ("[[proxies]]", 0),
        ("remotePort = 48010 [[proxies]]", 0),
        ("clean = true", 0),
    ],
)
def test_repair_only_touches_glued_headers(line, expected_count):
    info = repair_glued_headers(line + "\n")
    assert info.count == expected_count


def test_repaired_text_always_terminates_with_newline():
    info = repair_glued_headers("remotePort = 1[[proxies]]\nname = \"x\"")
    assert info.text.endswith("\n")
    parsed = tomlkit.parse(info.text)
    assert len(parsed["proxies"]) == 1


def test_unrelated_corruption_is_not_reported_as_recoverable(tmp_path: Path):
    path = write(tmp_path, "this is [[not valid toml\n")
    config = FrpcConfig(path)
    with pytest.raises(ConfigError) as excinfo:
        config.load()
    assert not isinstance(excinfo.value, ConfigRepairedInMemoryError)
    assert config.pending_repair is None


def test_repair_that_does_not_fix_parsing_falls_back_to_error(tmp_path: Path):
    # Glued header, but also a duplicate key that still breaks parsing.
    path = write(tmp_path, 'remotePort = 1[[proxies]]\nname = "a"\nname = "b"\n')
    config = FrpcConfig(path)
    with pytest.raises(ConfigError) as excinfo:
        config.load()
    assert not isinstance(excinfo.value, ConfigRepairedInMemoryError)


def test_allow_repair_false_raises_plain_error(tmp_path: Path):
    path = write(tmp_path, GLUED)
    config = FrpcConfig(path)
    with pytest.raises(ConfigError) as excinfo:
        config.load(allow_repair=False)
    assert not isinstance(excinfo.value, ConfigRepairedInMemoryError)


# --------------------------------------------------------------- write safety
def test_save_always_ends_with_newline(tmp_path: Path):
    path = write(tmp_path, 'serverAddr = "1.2.3.4"')  # no trailing newline
    config = FrpcConfig(path)
    config.load()
    config.save(create_backup=False)
    assert path.read_text(encoding="utf-8").endswith("\n")


def test_adding_proxy_to_file_without_trailing_newline_does_not_glue(tmp_path: Path):
    """Direct regression for the 1.3 corruption mechanism."""
    from frp_gui.core.models import ProxyInput

    path = write(
        tmp_path,
        'serverAddr = "1.2.3.4"\nserverPort = 7000\n\n[[proxies]]\n'
        'name = "first"\ntype = "tcp"\nlocalPort = 1\nremotePort = 2',
    )
    config = FrpcConfig(path)
    config.load()
    config.add_proxy(ProxyInput(name="second", type="tcp", local_port=3, remote_port=4))
    config.save(create_backup=False)

    text = path.read_text(encoding="utf-8")
    assert "2[[proxies]]" not in text
    assert text.endswith("\n")
    reloaded = FrpcConfig(path)
    reloaded.load()  # must not raise
    assert [r.name for r in reloaded.proxies()] == ["first", "second"]


def test_new_config_file_ends_with_newline(tmp_path: Path):
    from frp_gui.core.models import ProxyInput

    path = tmp_path / "new.toml"
    config = FrpcConfig(path)
    config.load()
    config.add_proxy(ProxyInput(name="only", type="tcp", local_port=1, remote_port=2))
    config.save(create_backup=False)
    assert path.read_text(encoding="utf-8").endswith("\n")


def test_dumps_is_newline_terminated(tmp_path: Path):
    path = write(tmp_path, 'serverAddr = "1.2.3.4"')
    config = FrpcConfig(path)
    config.load()
    assert config.dumps().endswith("\n")


def test_normalize_toml_text():
    assert normalize_toml_text("a = 1") == "a = 1\n"
    assert normalize_toml_text("a = 1\n") == "a = 1\n"
    assert normalize_toml_text("") == ""


def test_saved_file_never_contains_glued_headers(tmp_path: Path):
    """Property check across several mutations."""
    from frp_gui.core.models import ProxyInput

    path = write(tmp_path, GLUED)
    config = FrpcConfig(path)
    with pytest.raises(ConfigRepairedInMemoryError):
        config.load()
    config.apply_repair(backups_dir=tmp_path / "b")
    config.add_proxy(ProxyInput(name="third", type="udp", local_port=5, remote_port=6))
    config.duplicate_proxy(config.proxies()[0].uid)
    config.save(create_backup=False)

    text = path.read_text(encoding="utf-8")
    assert repair_glued_headers(text).count == 0
    tomlkit.parse(text)
