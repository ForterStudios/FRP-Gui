"""Value objects shared by core and UI. No Tkinter imports allowed here."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

PROXY_TYPES = ("tcp", "udp", "http", "https", "tcpmux", "stcp", "xtcp", "sudp")


@dataclass(frozen=True)
class ProxyInput:
    """User-editable proxy fields.

    ``local_ip`` is optional so an edit can leave an existing custom value
    untouched instead of silently forcing 127.0.0.1.
    """

    name: str
    type: str = "tcp"
    local_port: int | str | None = None
    remote_port: int | str | None = None
    local_ip: str | None = None


@dataclass(frozen=True)
class ProxyRecord:
    uid: str
    name: str
    type: str
    local_port: str
    remote_port: str
    local_ip: str
    extra_keys: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        return self.name or self.uid


@dataclass(frozen=True)
class ValidationIssue:
    level: str  # "error" | "warning"
    message: str
    uid: str | None = None
    proxy_name: str | None = None

    @property
    def is_error(self) -> bool:
        return self.level == "error"


@dataclass
class ValidationResult:
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.is_error]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [i for i in self.issues if not i.is_error]

    @property
    def ok(self) -> bool:
        return not self.errors

    def add(self, level: str, message: str, uid: str | None = None, proxy_name: str | None = None) -> None:
        self.issues.append(ValidationIssue(level, message, uid, proxy_name))

    def error(self, message: str, uid: str | None = None, proxy_name: str | None = None) -> None:
        self.add("error", message, uid, proxy_name)

    def warning(self, message: str, uid: str | None = None, proxy_name: str | None = None) -> None:
        self.add("warning", message, uid, proxy_name)


@dataclass
class ProcessEvent:
    kind: str  # "log" | "state" | "exit"
    run_id: int
    text: str = ""
    state: str = ""
    exit_code: int | None = None
    detail: str = ""


@dataclass
class AppPaths:
    data: str
    logs: str
    backups: str
    settings: str


@dataclass
class SettingsData:
    values: dict[str, Any] = field(default_factory=dict)
    unknown: dict[str, Any] = field(default_factory=dict)
    source: str | None = None
    migrated_from: str | None = None

    def to_mapping(self) -> Mapping[str, Any]:
        merged: dict[str, Any] = dict(self.unknown)
        merged.update(self.values)
        return merged
