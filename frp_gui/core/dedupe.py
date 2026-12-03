"""Small shared helpers for naming proxies."""

from __future__ import annotations


def unique_name(base: str, existing: set[str]) -> str:
    name = (base or "proxy").strip() or "proxy"
    if name not in existing:
        return name
    counter = 2
    while f"{name}-{counter}" in existing:
        counter += 1
    return f"{name}-{counter}"
