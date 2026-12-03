"""IPv4 / IPv6 host:port handling and port validation."""

from __future__ import annotations

import ipaddress
import re

DEFAULT_SERVER_PORT = 7000
MIN_PORT = 1
MAX_PORT = 65535

_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)[A-Za-z0-9_-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9_-]{1,63}(?<!-))*\.?$"
)

_NUMERIC_LABEL_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")


class AddressError(ValueError):
    """Raised when a host, IP or port is not usable."""


def validate_port(value, *, name: str = "port", allow_zero: bool = False) -> int:
    """Convert a port to int and enforce the TCP/UDP range."""
    if isinstance(value, bool):
        raise AddressError(f"{name} must be a number")
    text = str(value).strip()
    if not text:
        raise AddressError(f"{name} is required")
    if not text.isdigit():
        raise AddressError(f"{name} must contain digits only: {value!r}")
    port = int(text)
    lower = 0 if allow_zero else MIN_PORT
    if not (lower <= port <= MAX_PORT):
        if allow_zero:
            raise AddressError(f"{name} must be between 0 and {MAX_PORT}")
        raise AddressError(f"{name} must be between {MIN_PORT} and {MAX_PORT}")
    return port


def is_valid_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(str(value).strip())
    except (ValueError, TypeError):
        return False
    return True


def is_valid_ipv4(value: str) -> bool:
    try:
        ipaddress.IPv4Address(str(value).strip())
    except (ValueError, TypeError):
        return False
    return True


def is_valid_ipv6(value: str) -> bool:
    try:
        ipaddress.IPv6Address(str(value).strip())
    except (ValueError, TypeError):
        return False
    return True


def is_valid_hostname(value: str) -> bool:
    return bool(_HOSTNAME_RE.match(str(value).strip()))


def is_valid_host(value: str) -> bool:
    text = str(value).strip()
    if not text:
        return False
    if is_valid_ip(text):
        return True
    # A dotted-quad / colon-looking value that failed IP parsing is a typo,
    # not a hostname (prevents "999.1.1.1" or "fd00::zz" passing validation).
    if _NUMERIC_LABEL_RE.match(text) or ":" in text:
        return False
    return is_valid_hostname(text)


def parse_host_port(value: str, default_port: int = DEFAULT_SERVER_PORT) -> tuple[str, int]:
    """Parse ``host:port`` with full IPv6 support.

    Accepted forms:
      * ``example.com:7000``
      * ``1.2.3.4:7000``
      * ``[fd00::1]:7000``
      * ``fd00::1``              (bare IPv6, default port)
      * ``example.com``          (default port)

    A bare IPv6 address can never carry a port; the bracketed form is required
    for that, which is exactly what frpc's syntax expects too.
    """
    if value is None:
        raise AddressError("Server address is empty")
    text = str(value).strip()
    if not text:
        raise AddressError("Server address is empty")

    host: str
    port_text: str | None
    if text.startswith("["):
        end = text.find("]")
        if end == -1:
            raise AddressError(f"Unclosed '[' in address: {value!r}")
        host = text[1:end]
        rest = text[end + 1 :]
        if rest.startswith(":"):
            port_text = rest[1:]
        elif rest == "":
            port_text = None
        else:
            raise AddressError(f"Unexpected text after ']': {rest!r}")
        if not is_valid_ipv6(host):
            raise AddressError(f"Invalid IPv6 address inside brackets: {host!r}")
    else:
        colons = text.count(":")
        if colons == 0:
            host, port_text = text, None
        elif colons == 1:
            host, port_text = text.split(":", 1)
        else:
            # Bare IPv6 without a port. If the last group is all digits it is
            # still ambiguous (e.g. fd00::7000); never guess, treat as host.
            host, port_text = text, None

    host = host.strip()
    if not host:
        raise AddressError("Server host is empty")
    if not is_valid_host(host):
        raise AddressError(f"Server host is invalid: {host!r}")
    if port_text is None or str(port_text).strip() == "":
        return host, validate_port(default_port)
    return host, validate_port(port_text, name="Server port")


def format_host_port(host: str, port) -> str:
    host = str(host).strip()
    port_i = validate_port(port, name="Server port")
    if ":" in host and not host.startswith("["):
        return f"[{host}]:{port_i}"
    return f"{host}:{port_i}"


def normalize_server(value: str, default_port: int = DEFAULT_SERVER_PORT) -> str:
    host, port = parse_host_port(value, default_port)
    return format_host_port(host, port)
