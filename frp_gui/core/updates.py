"""GitHub release lookup. Network only; the UI marshals results itself."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

RELEASES_API = "https://api.github.com/repos/fatedier/frp/releases/latest"
USER_AGENT = "FRP-Gui/1.4 (+https://github.com/ForterGames)"


@dataclass
class UpdateInfo:
    version: str
    url: str = ""
    error: str = ""


def fetch_latest(timeout: float = 5.0) -> UpdateInfo:
    request = urllib.request.Request(RELEASES_API, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read()
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return UpdateInfo(version="", error=str(exc))
    try:
        data = json.loads(payload)
    except (ValueError, UnicodeDecodeError) as exc:
        return UpdateInfo(version="", error=f"Invalid response: {exc}")
    if not isinstance(data, dict):
        return UpdateInfo(version="", error="Unexpected response format")
    return UpdateInfo(version=str(data.get("tag_name") or "Unknown"), url=str(data.get("html_url") or ""))
