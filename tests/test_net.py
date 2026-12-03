from __future__ import annotations

import pytest

from frp_gui.utils.net import (
    AddressError,
    format_host_port,
    is_valid_host,
    is_valid_ipv4,
    is_valid_ipv6,
    normalize_server,
    parse_host_port,
    validate_port,
)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("example.com:7000", ("example.com", 7000)),
        ("1.2.3.4:7500", ("1.2.3.4", 7500)),
        ("1.2.3.4", ("1.2.3.4", 7000)),
        ("example.com", ("example.com", 7000)),
        ("[fd00::1]:6000", ("fd00::1", 6000)),
        ("fd00::1", ("fd00::1", 7000)),
        ("  host.example:1234  ", ("host.example", 1234)),
    ],
)
def test_parse_host_port(value, expected):
    assert parse_host_port(value) == expected


@pytest.mark.parametrize(
    "value",
    ["", "   ", "host:0", "host:70000", "host:abc", "[fd00::1", "host:7000:1", ":7000"],
)
def test_parse_host_port_rejects(value):
    with pytest.raises(AddressError):
        parse_host_port(value)


def test_ipv6_is_not_split_by_naive_colon_parsing():
    # 1.3 used split(":", 1) which produced host "fd00", port ":1".
    host, port = parse_host_port("fd00::1")
    assert host == "fd00::1"
    assert port == 7000


def test_format_host_port_brackets_ipv6():
    assert format_host_port("fd00::1", 7000) == "[fd00::1]:7000"
    assert format_host_port("example.com", 7000) == "example.com:7000"
    assert normalize_server("fd00::1:7000".replace(":7000", "")) == "[fd00::1]:7000"


@pytest.mark.parametrize("port", [1, 80, 7000, 65535])
def test_validate_port_ok(port):
    assert validate_port(port) == port
    assert validate_port(str(port)) == port


@pytest.mark.parametrize("port", [0, -1, 65536, 99999, "abc", "", None, True, 7000.5])
def test_validate_port_rejects(port):
    with pytest.raises(AddressError):
        validate_port(port)


def test_ip_helpers():
    assert is_valid_ipv4("127.0.0.1")
    assert not is_valid_ipv4("fd00::1")
    assert is_valid_ipv6("fd00::1")
    assert not is_valid_ipv6("127.0.0.1")
    assert is_valid_host("proxy.example.com")
    assert is_valid_host("fd00::1")
    assert not is_valid_host("not a host")
