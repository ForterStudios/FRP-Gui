"""Validation of frpc configuration before starting or saving."""

from __future__ import annotations

from pathlib import Path

from ..utils.net import AddressError, is_valid_host, parse_host_port, validate_port
from .config import ConfigError, FrpcConfig
from .models import PROXY_TYPES, ProxyInput, ValidationResult


def validate_proxy_input(proxy: ProxyInput, *, existing_names: set[str] | None = None) -> ValidationResult:
    result = ValidationResult()
    name = (proxy.name or "").strip()
    if not name:
        result.error("Proxy name is required")
    elif len(name) > 128:
        result.error("Proxy name is longer than 128 characters")
    elif existing_names and name in existing_names:
        result.warning(f"A proxy named {name!r} already exists")
    if (proxy.type or "").strip().lower() not in PROXY_TYPES:
        result.error(f"Unsupported proxy type: {proxy.type!r}")
    try:
        validate_port(proxy.local_port, name="Local port")
    except AddressError as exc:
        result.error(str(exc))
    try:
        validate_port(proxy.remote_port, name="Remote port")
    except AddressError as exc:
        result.error(str(exc))
    local_ip = (proxy.local_ip or "").strip()
    if local_ip:
        from ..utils.net import is_valid_ip

        if not is_valid_ip(local_ip) and not is_valid_host(local_ip):
            result.error(f"Local IP/host is invalid: {local_ip!r}")
    return result


def validate_config_file(path: str | Path) -> ValidationResult:
    result = ValidationResult()
    target = Path(path)
    if not target.is_file():
        result.error(f"Configuration file not found: {target}")
        return result
    try:
        config = FrpcConfig(target)
        config.load()
    except ConfigError as exc:
        result.error(str(exc))
        return result
    if not config.has_server():
        result.warning("serverAddr is not set in the configuration")
    port = config.server_port
    if port is not None:
        try:
            validate_port(port, name="serverPort")
        except AddressError as exc:
            result.error(str(exc))
    records = config.proxies()
    if not records:
        result.warning("The configuration contains no proxies")
    names: dict[str, int] = {}
    remote_ports: dict[str, str] = {}
    for record in records:
        label = record.name or record.uid
        if not record.name:
            result.error("A proxy has no name", uid=record.uid)
        names[record.name] = names.get(record.name, 0) + 1
        if record.type not in PROXY_TYPES:
            result.error(f"Unsupported proxy type {record.type!r}", uid=record.uid, proxy_name=label)
        if record.type in {"tcp", "udp"}:
            for field_name, value in (("localPort", record.local_port), ("remotePort", record.remote_port)):
                if value == "":
                    result.error(f"{field_name} is missing", uid=record.uid, proxy_name=label)
                    continue
                try:
                    validate_port(value, name=field_name)
                except AddressError as exc:
                    result.error(str(exc), uid=record.uid, proxy_name=label)
            if record.remote_port:
                other = remote_ports.get(record.remote_port)
                if other is not None:
                    result.warning(
                        f"remotePort {record.remote_port} is used by both {other!r} and {label!r}",
                        uid=record.uid,
                        proxy_name=label,
                    )
                else:
                    remote_ports[record.remote_port] = label
    for name, count in names.items():
        if name and count > 1:
            result.warning(f"Duplicate proxy name {name!r} ({count} entries)")
    return result


def validate_server_address(value: str) -> tuple[str, int] | None:
    try:
        return parse_host_port(value)
    except AddressError:
        return None
