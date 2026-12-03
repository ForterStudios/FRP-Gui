from __future__ import annotations

from pathlib import Path

import pytest

from frp_gui.core.config import ConfigError, FrpcConfig, ProxyNotFoundError
from frp_gui.core.models import ProxyInput

FULL_TOML = """\
# Managed by hand — keep this comment
serverAddr = "203.0.113.9"
serverPort = 7000
auth.method = "token"
auth.token = "s3cret"
log.level = "info"

[transport]
tls.enable = true

# First tunnel
[[proxies]]
name = "web"
type = "tcp"
localIP = "192.168.1.50"
localPort = 8080
remotePort = 18080

[proxies.healthCheck]
type = "http"
path = "/health"

[[proxies]]
name = "game"
type = "udp"
localPort = 27015
remotePort = 27015

[proxies.transport]
useEncryption = true
"""


@pytest.fixture()
def config(tmp_path: Path) -> FrpcConfig:
    path = tmp_path / "frpc.toml"
    path.write_text(FULL_TOML, encoding="utf-8")
    cfg = FrpcConfig(path)
    cfg.load()
    return cfg


def test_parse_proxies(config: FrpcConfig):
    records = config.proxies()
    assert [r.name for r in records] == ["web", "game"]
    assert records[0].local_ip == "192.168.1.50"
    assert records[0].type == "tcp"
    assert records[1].type == "udp"
    assert config.server_addr == "203.0.113.9"
    assert config.server_port == 7000


def test_unknown_sections_and_comments_survive_edit(config: FrpcConfig, tmp_path: Path):
    uid = config.proxies()[0].uid
    config.update_proxy(
        uid,
        ProxyInput(name="web", type="tcp", local_port=8081, remote_port=18081, local_ip=None),
    )
    config.save(create_backup=False)
    text = (tmp_path / "frpc.toml").read_text(encoding="utf-8")
    assert "# Managed by hand" in text
    assert "# First tunnel" in text
    assert 'auth.token = "s3cret"' in text or 'token = "s3cret"' in text
    assert "[transport]" in text
    assert "tls.enable = true" in text
    assert "useEncryption = true" in text
    assert 'localIP = "192.168.1.50"' in text  # untouched by an edit with local_ip=None
    assert "localPort = 8081" in text


def test_edit_preserves_other_proxy(config: FrpcConfig, tmp_path: Path):
    game = config.proxies()[1]
    config.delete_proxy(config.proxies()[0].uid)
    config.save(create_backup=False)
    text = (tmp_path / "frpc.toml").read_text(encoding="utf-8")
    assert 'name = "game"' in text
    assert 'name = "web"' not in text
    assert "[proxies.transport]" in text or "useEncryption = true" in text
    assert config.proxies()[0].name == "game"
    # Deleting the same uid twice is a no-op rather than a wrong removal.
    with pytest.raises(ProxyNotFoundError):
        config.delete_proxy(game.uid)


def test_duplicate_proxy_copies_nested_tables(config: FrpcConfig, tmp_path: Path):
    uid = config.proxies()[0].uid
    new_uid = config.duplicate_proxy(uid)
    config.save(create_backup=False)
    text = (tmp_path / "frpc.toml").read_text(encoding="utf-8")
    assert text.count("[[proxies]]") == 3
    names = [r.name for r in config.proxies()]
    assert names[0] == "web" and names[1] == "game"
    assert names[2].startswith("web")
    assert text.count("[proxies.healthCheck]") == 2
    assert new_uid in {r.uid for r in config.proxies()}


def test_duplicate_name_is_uniquified(config: FrpcConfig):
    uid = config.proxies()[0].uid
    config.duplicate_proxy(uid)
    uid2 = config.proxies()[2].uid
    config.duplicate_proxy(uid2)
    names = [r.name for r in config.proxies()]
    assert len(names) == len(set(names))


def test_delete_multiple_same_name_removes(
    config: FrpcConfig,
):
    uid_a = config.add_proxy(ProxyInput(name="dup", type="tcp", local_port=1, remote_port=1001))
    uid_b = config.add_proxy(ProxyInput(name="dup", type="tcp", local_port=2, remote_port=1002))
    removed = config.delete_proxies([uid_b])
    assert removed == 1
    names = [r.name for r in config.proxies()]
    assert names.count("dup") == 1
    # The remaining dup is the first one.
    remaining = [r for r in config.proxies() if r.name == "dup"][0]
    assert remaining.local_port == "1"
    removed = config.delete_proxies([uid_a])
    assert removed == 1


def test_delete_multiple_uids_in_one_document(config: FrpcConfig, tmp_path: Path):
    first = config.proxies()[0]
    game = config.proxies()[1]
    removed = config.delete_proxies([first.uid, game.uid])
    assert removed == 2
    config.save(create_backup=False)
    text = (tmp_path / "frpc.toml").read_text(encoding="utf-8")
    assert "[[proxies]]" not in text
    assert "serverAddr" in text


def test_set_server_uses_tomlkit_types(config: FrpcConfig, tmp_path: Path):
    config.set_server("fd00::1", 7001)
    config.save(create_backup=False)
    text = (tmp_path / "frpc.toml").read_text(encoding="utf-8")
    assert 'serverAddr = "fd00::1"' in text
    assert "serverPort = 7001" in text


def test_add_proxy_escapes_names(config: FrpcConfig, tmp_path: Path):
    config.add_proxy(ProxyInput(name='quote"and\nnewline', type="tcp", local_port=10, remote_port=20))
    config.save(create_backup=False)
    text = (tmp_path / "frpc.toml").read_text(encoding="utf-8")
    assert "quote\\\"and" in text
    from frp_gui.core.config import FrpcConfig as C

    reparsed = C(tmp_path / "frpc.toml")
    reparsed.load()
    assert reparsed.proxies()[2].name == 'quote"and\nnewline'


def test_proxies_not_array_of_tables_refuses_write(tmp_path: Path):
    path = tmp_path / "bad.toml"
    path.write_text('proxies = "oops"\n', encoding="utf-8")
    cfg = FrpcConfig(path)
    cfg.load()
    with pytest.raises(ConfigError):
        cfg.add_proxy(ProxyInput(name="x", type="tcp", local_port=1, remote_port=2))


def test_invalid_toml_raises(tmp_path: Path):
    path = tmp_path / "bad.toml"
    path.write_text("this is [[not toml", encoding="utf-8")
    cfg = FrpcConfig(path)
    with pytest.raises(ConfigError):
        cfg.load()


def test_missing_file_loads_empty_document(tmp_path: Path):
    cfg = FrpcConfig(tmp_path / "new.toml")
    cfg.load()
    assert cfg.proxies() == []
    assert not cfg.exists()


def test_reload_if_changed_detects_external_edit(config: FrpcConfig, tmp_path: Path):
    path = tmp_path / "frpc.toml"
    assert config.reload_if_changed() is False
    path.write_text(FULL_TOML.replace('"web"', '"renamed"'), encoding="utf-8")
    assert config.reload_if_changed() is True
    assert config.proxies()[0].name == "renamed"
