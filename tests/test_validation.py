from __future__ import annotations

from pathlib import Path

import pytest

from frp_gui.core.dedupe import unique_name
from frp_gui.core.models import ProxyInput
from frp_gui.core.validation import validate_config_file, validate_proxy_input


def test_proxy_input_ok():
    result = validate_proxy_input(ProxyInput(name="web", type="tcp", local_port=80, remote_port=8080))
    assert result.ok


@pytest.mark.parametrize(
    "proxy,needle",
    [
        (ProxyInput(name="", type="tcp", local_port=80, remote_port=8080), "name"),
        (ProxyInput(name="x", type="bogus", local_port=80, remote_port=8080), "type"),
        (ProxyInput(name="x", type="tcp", local_port=0, remote_port=8080), "Local port"),
        (ProxyInput(name="x", type="tcp", local_port=80, remote_port=99999), "Remote port"),
        (ProxyInput(name="x", type="tcp", local_port="abc", remote_port=1), "Local port"),
        (ProxyInput(name="x", type="tcp", local_port=1, remote_port=2, local_ip="999.1.1.1"), "Local IP"),
    ],
)
def test_proxy_input_errors(proxy, needle):
    result = validate_proxy_input(proxy)
    assert not result.ok
    assert any(needle.lower() in issue.message.lower() for issue in result.errors)


def test_duplicate_name_warning():
    result = validate_proxy_input(
        ProxyInput(name="web", type="tcp", local_port=1, remote_port=2), existing_names={"web"}
    )
    assert result.ok
    assert result.warnings


def test_validate_config_file_missing(tmp_path: Path):
    result = validate_config_file(tmp_path / "nope.toml")
    assert not result.ok


def test_validate_config_file_issues(tmp_path: Path):
    path = tmp_path / "frpc.toml"
    path.write_text(
        "serverAddr = \"127.0.0.1\"\n"
        "serverPort = 99999\n"
        "[[proxies]]\n"
        "name = \"a\"\n"
        "type = \"tcp\"\n"
        "localPort = 0\n"
        "remotePort = 1000\n"
        "[[proxies]]\n"
        "name = \"a\"\n"
        "type = \"tcp\"\n"
        "localPort = 10\n"
        "remotePort = 1000\n",
        encoding="utf-8",
    )
    result = validate_config_file(path)
    assert not result.ok
    messages = " | ".join(i.message for i in result.issues)
    assert "serverPort" in messages
    assert "Local port" in messages.lower() or "localPort" in messages
    assert "Duplicate" in messages


def test_unique_name():
    assert unique_name("web", set()) == "web"
    assert unique_name("web", {"web"}) == "web-2"
    assert unique_name("web", {"web", "web-2"}) == "web-3"
    assert unique_name("", set()) == "proxy"
