"""TOML configuration access built on tomlkit.

Rules that keep user data safe:

* the document is parsed once and mutated in place, so unrelated sections,
  comments, key order and provider-specific keys survive every edit;
* a proxy is addressed by a ``uid`` computed from its position and content,
  never by the visible Treeview text;
* saving is atomic and creates a timestamped backup.
"""

from __future__ import annotations

import copy
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import tomlkit
from tomlkit.items import AoT, Table

from ..utils.atomic import atomic_write_text
from ..utils.net import AddressError, validate_port
from .models import ProxyInput, ProxyRecord


class ConfigError(Exception):
    """Configuration could not be read, parsed or written."""


class ProxyNotFoundError(ConfigError):
    """The requested proxy uid no longer exists."""


@dataclass
class ConfigSnapshot:
    mtime: float
    size: int


def _uid_for(index: int, table: Table) -> str:
    payload = "|".join(
        str(table.get(key, "")) for key in ("name", "type", "localIP", "localPort", "remotePort")
    )
    digest = hashlib.sha1(payload.encode("utf-8", "replace")).hexdigest()[:10]
    return f"{index}-{digest}"


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _int_or_text(value: Any) -> str:
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    return _text(value)


class FrpcConfig:
    """In-place editor for a single frpc TOML file."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._doc: tomlkit.TOMLDocument | None = None
        self._snapshot: ConfigSnapshot | None = None
        self.dirty = False
        self.last_backup: Path | None = None

    # ------------------------------------------------------------------ load
    @property
    def loaded(self) -> bool:
        return self._doc is not None

    def exists(self) -> bool:
        return self.path.is_file()

    def load(self) -> None:
        """Parse the file. A missing file yields an empty document."""
        if not self.exists():
            self._doc = tomlkit.document()
            self._snapshot = None
            self.dirty = False
            return
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ConfigError(f"Cannot read {self.path}: {exc}") from exc
        except UnicodeDecodeError as exc:
            raise ConfigError(f"{self.path} is not valid UTF-8: {exc}") from exc
        try:
            doc = tomlkit.parse(raw)
        except Exception as exc:  # tomlkit raises several parse error types
            raise ConfigError(f"Invalid TOML in {self.path}: {exc}") from exc
        if not isinstance(doc, tomlkit.TOMLDocument):
            raise ConfigError(f"Unexpected document type in {self.path}")
        self._doc = doc
        stat = self.path.stat()
        self._snapshot = ConfigSnapshot(stat.st_mtime, stat.st_size)
        self.dirty = False

    def reload_if_changed(self) -> bool:
        """Re-read when the file changed on disk. Returns True if reloaded."""
        if not self.exists():
            if self._doc is not None and len(self._doc) == 0 and not self.dirty:
                return False
            self.load()
            return True
        stat = self.path.stat()
        current = ConfigSnapshot(stat.st_mtime, stat.st_size)
        if self._snapshot == current:
            return False
        self.load()
        return True

    def _ensure_loaded(self) -> tomlkit.TOMLDocument:
        if self._doc is None:
            self.load()
        assert self._doc is not None
        return self._doc

    # ------------------------------------------------------------- server keys
    @property
    def server_addr(self) -> str | None:
        value = self._ensure_loaded().get("serverAddr")
        return None if value is None else str(value)

    @property
    def server_port(self) -> int | None:
        value = self._ensure_loaded().get("serverPort")
        try:
            return int(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None

    def set_server(self, host: str, port: int) -> None:
        doc = self._ensure_loaded()
        doc["serverAddr"] = host
        doc["serverPort"] = int(port)
        self.dirty = True

    def has_server(self) -> bool:
        return bool(self.server_addr)

    # ----------------------------------------------------------------- proxies
    def _proxies_aot(self, create: bool = False) -> AoT | None:
        doc = self._ensure_loaded()
        if "proxies" not in doc:
            if not create:
                return None
            aot = tomlkit.aot()
            doc["proxies"] = aot
            return aot
        value = doc["proxies"]
        if not isinstance(value, AoT):
            if create:
                raise ConfigError("'proxies' exists but is not an array of tables; refusing to overwrite it")
            return None
        return value

    def _find_index(self, uid: str) -> int:
        for index, record in enumerate(self.proxies()):
            if record.uid == uid:
                return index
        raise ProxyNotFoundError(f"Proxy {uid!r} no longer exists")

    def proxies(self) -> list[ProxyRecord]:
        aot = self._proxies_aot()
        if aot is None:
            return []
        records: list[ProxyRecord] = []
        for index, table in enumerate(aot):
            if not isinstance(table, Table):
                continue
            known = {"name", "type", "localPort", "remotePort", "localIP"}
            extra = tuple(str(k) for k in table.keys() if str(k) not in known)
            records.append(
                ProxyRecord(
                    uid=_uid_for(index, table),
                    name=_text(table.get("name")),
                    type=_text(table.get("type")) or "tcp",
                    local_port=_int_or_text(table.get("localPort")),
                    remote_port=_int_or_text(table.get("remotePort")),
                    local_ip=_text(table.get("localIP")) or "127.0.0.1",
                    extra_keys=extra,
                )
            )
        return records

    def get_proxy_table(self, uid: str) -> Table:
        index = self._find_index(uid)
        aot = self._proxies_aot()
        assert aot is not None
        table = aot[index]
        if not isinstance(table, Table):
            raise ConfigError(f"Proxy {uid!r} is not a table")
        return table

    def _build_proxy(self, proxy: ProxyInput, *, local_ip: str | None) -> Table:
        table = tomlkit.table()
        table["name"] = proxy.name.strip()
        table["type"] = (proxy.type or "tcp").strip()
        table["localIP"] = (local_ip or "127.0.0.1")
        table["localPort"] = validate_port(proxy.local_port, name="Local port")
        table["remotePort"] = validate_port(proxy.remote_port, name="Remote port")
        return table

    def add_proxy(self, proxy: ProxyInput) -> str:
        if not proxy.name.strip():
            raise AddressError("Proxy name is required")
        aot = self._proxies_aot(create=True)
        assert aot is not None
        table = self._build_proxy(proxy, local_ip=proxy.local_ip)
        aot.append(table)
        self.dirty = True
        return _uid_for(len(aot) - 1, table)

    def update_proxy(self, uid: str, proxy: ProxyInput) -> str:
        if not proxy.name.strip():
            raise AddressError("Proxy name is required")
        index = self._find_index(uid)
        table = self.get_proxy_table(uid)
        table["name"] = proxy.name.strip()
        table["type"] = (proxy.type or "tcp").strip()
        if proxy.local_ip is not None and str(proxy.local_ip).strip():
            table["localIP"] = str(proxy.local_ip).strip()
        table["localPort"] = validate_port(proxy.local_port, name="Local port")
        table["remotePort"] = validate_port(proxy.remote_port, name="Remote port")
        self.dirty = True
        return _uid_for(index, table)

    def delete_proxy(self, uid: str) -> None:
        index = self._find_index(uid)
        aot = self._proxies_aot()
        assert aot is not None
        del aot[index]
        self.dirty = True

    def delete_proxies(self, uids: Iterable[str]) -> int:
        """Delete several proxies safely.

        uids embed a positional index, so resolving them one by one after each
        removal could delete the wrong entry. Resolve every uid to its table
        first, then remove those exact tables by identity.
        """
        aot = self._proxies_aot()
        if aot is None:
            return 0
        wanted = set(uids)
        targets = []
        for index, table in enumerate(aot):
            if not isinstance(table, Table):
                continue
            if _uid_for(index, table) in wanted:
                targets.append(table)
        for table in targets:
            for index, candidate in enumerate(aot):
                if candidate is table:
                    del aot[index]
                    break
        if targets:
            self.dirty = True
        return len(targets)

    def duplicate_proxy(self, uid: str, *, new_name: str | None = None) -> str:
        """Deep-copy a proxy including nested tables (healthCheck, transport...)."""
        table = self.get_proxy_table(uid)
        clone = copy.deepcopy(table)
        base = new_name or f"{_text(table.get('name'))}-copy"
        name = base
        existing = {p.name for p in self.proxies()}
        counter = 2
        while name in existing:
            name = f"{base}{counter}"
            counter += 1
        clone["name"] = name
        aot = self._proxies_aot(create=True)
        assert aot is not None
        aot.append(clone)
        self.dirty = True
        return _uid_for(len(aot) - 1, clone)

    # ------------------------------------------------------------------- save
    def dumps(self) -> str:
        doc = self._ensure_loaded()
        return tomlkit.dumps(doc)

    def save(self, *, backups_dir: str | Path | None = None, create_backup: bool = True) -> Path | None:
        doc = self._ensure_loaded()
        text = tomlkit.dumps(doc)
        destination = self.path
        if str(destination) == "-":
            raise ConfigError("No configuration file selected")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.last_backup = atomic_write_text(
            destination,
            text,
            create_backup=create_backup,
            backups_dir=backups_dir,
            keep_backups=15,
        )
        stat = destination.stat()
        self._snapshot = ConfigSnapshot(stat.st_mtime, stat.st_size)
        self.dirty = False
        return self.last_backup

    def ensure_exists(self) -> None:
        """Create a minimal valid file if the path does not exist yet."""
        if self.exists():
            return
        self.load()
        self.save(create_backup=False)
