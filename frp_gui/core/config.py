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
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import tomlkit
from tomlkit.items import AoT, Table

from ..utils.atomic import atomic_write_text
from ..utils.net import AddressError, validate_port
from .models import ProxyInput, ProxyRecord

# FRP-Gui <= 1.3 appended a section header without a preceding newline when the
# file did not end with one, producing text such as ``remotePort = 48010[[proxies]]``
# or ``"value"[section]``. That is not valid TOML, so old files fail to load.
_GLUED_HEADER_RE = re.compile(
    r"""([^\s\[])(\[\[?[A-Za-z0-9_.\"'\-]+\]?\])(?=\s|$)""",
    re.MULTILINE,
)


class ConfigError(Exception):
    """Configuration could not be read, parsed or written."""


class ProxyNotFoundError(ConfigError):
    """The requested proxy uid no longer exists."""


class ConfigRepairedInMemoryError(ConfigError):
    """The file is corrupt but recoverable; a repaired copy is offered.

    Raised instead of a plain :class:`ConfigError` when glued table headers were
    detected and the repaired text parses cleanly. The caller decides whether
    to persist the repair via :meth:`FrpcConfig.apply_repair`.
    """

    def __init__(
        self,
        path: str | Path,
        original_error: object,
        info: "RepairInfo",
    ):
        super().__init__(f"Invalid TOML in {path}: {original_error}")
        self.path = Path(path)
        self.original_error = original_error
        self.info = info

    @property
    def count(self) -> int:
        return self.info.count

    @property
    def lines(self) -> tuple[int, ...]:
        return self.info.lines


@dataclass(frozen=True)
class RepairInfo:
    """Result of repairing glued table headers in an unparseable file."""

    text: str
    count: int
    lines: tuple[int, ...] = ()

    @property
    def summary(self) -> str:
        plural = "header" if self.count == 1 else "headers"
        where = ", ".join(str(n) for n in self.lines[:8])
        if len(self.lines) > 8:
            where += ", ..."
        return f"{self.count} glued table {plural} on line(s) {where}"


def repair_glued_headers(text: str) -> RepairInfo:
    """Insert a blank line before table headers glued to a previous token.

    Only used for files that already fail to parse; the result is re-validated
    by the caller before it is ever written to disk.
    """
    lines = text.splitlines()
    repaired: list[str] = []
    hits: list[int] = []
    count = 0
    for number, line in enumerate(lines, start=1):
        # A header inside a comment is text, not a section. Rewriting it would
        # turn e.g. "# see [[proxies]]" into a real table.
        if line.lstrip().startswith("#"):
            repaired.append(line)
            continue

        def _split(match: re.Match[str]) -> str:
            return f"{match.group(1)}\n\n{match.group(2)}"

        new_line, replaced = _GLUED_HEADER_RE.subn(_split, line)
        if replaced:
            count += replaced
            hits.append(number)
        repaired.append(new_line)
    if not count:
        return RepairInfo(text=text, count=0, lines=())
    result = "\n".join(repaired)
    if not result.endswith("\n"):
        result += "\n"
    return RepairInfo(text=result, count=count, lines=tuple(hits))


def normalize_toml_text(text: str) -> str:
    """Guarantee a trailing newline so a later append cannot glue to the last line."""
    if not text:
        return text
    if not text.endswith("\n"):
        return text + "\n"
    return text


@dataclass
class ConfigSnapshot:
    mtime: float
    size: int


@dataclass
class _PendingRepair:
    info: RepairInfo
    original_error: str = ""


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
        self.pending_repair: RepairInfo | None = None

    # ------------------------------------------------------------------ load
    @property
    def loaded(self) -> bool:
        return self._doc is not None

    def exists(self) -> bool:
        return self.path.is_file()

    def _parse(self, text: str) -> tomlkit.TOMLDocument:
        doc = tomlkit.parse(text)
        if not isinstance(doc, tomlkit.TOMLDocument):
            raise ConfigError(f"Unexpected document type in {self.path}")
        return doc

    def load(self, *, allow_repair: bool = True) -> None:
        """Parse the file. A missing file yields an empty document.

        If parsing fails because FRP-Gui 1.3 glued a table header to the previous
        value, the damage is repaired in memory and
        :class:`ConfigRepairedInMemoryError` is raised so the caller can offer to
        save the fix. Nothing is written until :meth:`apply_repair` is called.
        """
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
            # Parse a newline-terminated copy: tomlkit preserves "no trailing
            # newline" and then appends a section header directly onto the last
            # value, which is exactly how 1.3 corrupted files.
            raw = normalize_toml_text(raw)
            doc = self._parse(raw)
        except Exception as exc:  # tomlkit raises several parse error types
            if allow_repair:
                repaired = self._attempt_repair(raw, exc)
                if repaired is not None:
                    raise repaired from exc
            raise ConfigError(f"Invalid TOML in {self.path}: {exc}") from exc
        self._doc = doc
        stat = self.path.stat()
        self._snapshot = ConfigSnapshot(stat.st_mtime, stat.st_size)
        self.dirty = False
        self.pending_repair = None

    def _attempt_repair(self, raw: str, error: Exception) -> ConfigRepairedInMemoryError | None:
        """Build and validate a repaired document, or return None."""
        info = repair_glued_headers(raw)
        if not info.count:
            return None
        try:
            doc = self._parse(info.text)
        except Exception:
            # The glued headers were not the only problem; do not pretend otherwise.
            return None
        self._doc = doc
        self.pending_repair = info
        self._snapshot = None
        self.dirty = True
        return ConfigRepairedInMemoryError(self.path, error, info)

    def apply_repair(self, *, backups_dir: str | Path | None = None) -> Path | None:
        """Persist the repaired text, after backing up the damaged original."""
        if self.pending_repair is None:
            raise ConfigError("There is no pending repair for this configuration")
        if self._doc is None:
            raise ConfigError("The repaired document is not loaded")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Back up the corrupt original under its own name so it stays recoverable
        # even though it cannot be parsed.
        original = self.path.read_text(encoding="utf-8", errors="replace")
        atomic_write_text(
            self.path.with_name(f"{self.path.name}.corrupt"),
            original,
            create_backup=False,
        )
        backup = atomic_write_text(
            self.path,
            tomlkit.dumps(self._doc),
            create_backup=True,
            backups_dir=backups_dir,
            keep_backups=15,
        )
        self.last_backup = backup
        stat = self.path.stat()
        self._snapshot = ConfigSnapshot(stat.st_mtime, stat.st_size)
        self.pending_repair = None
        self.dirty = False
        return backup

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
        return normalize_toml_text(tomlkit.dumps(doc))

    def save(self, *, backups_dir: str | Path | None = None, create_backup: bool = True) -> Path | None:
        doc = self._ensure_loaded()
        text = normalize_toml_text(tomlkit.dumps(doc))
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
