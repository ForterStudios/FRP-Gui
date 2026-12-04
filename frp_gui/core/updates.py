"""GitHub release lookup plus verified frpc download/update.

Two layers live here:

* release metadata (used by the About tab and by the updater);
* the frpc installer: pick the right asset for this OS/arch, download it with
  progress, verify its SHA-256 and extract only the binary into a safe folder.

Everything in this module is presentation-free. It performs blocking network
and filesystem work, so callers must run it on a worker thread and marshal
progress/results back to Tk themselves.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import stat
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Callable, Iterable

REPO = "fatedier/frp"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
USER_AGENT = "FRP-Gui/1.4.1 (+https://github.com/ForterStudios/FRP-Gui)"

BINARY_NAME = "frpc.exe" if os.name == "nt" else "frpc"
CHUNK_SIZE = 256 * 1024
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024

# frp publishes Go-style GOOS/GOARCH tokens in asset names.
_OS_TOKENS = {
    "win32": "windows",
    "cygwin": "windows",
    "linux": "linux",
    "darwin": "darwin",
    "freebsd": "freebsd",
    "openbsd": "openbsd",
}
_ARCH_TOKENS = {
    "amd64": "amd64",
    "x86_64": "amd64",
    "x64": "amd64",
    "arm64": "arm64",
    "aarch64": "arm64",
    "armv7l": "arm",
    "armv6l": "arm",
    "arm": "arm",
    "i386": "386",
    "i686": "386",
    "386": "386",
    "x86": "386",
}


class UpdateError(Exception):
    """Release lookup or download failed."""


class AssetNotFoundError(UpdateError):
    """No release asset matches the current platform."""


class ExtractionError(UpdateError):
    """The archive was unsafe or did not contain the expected binary."""


class BinaryInstallError(UpdateError):
    """The downloaded binary could not be put in place."""


@dataclass
class UpdateInfo:
    version: str
    url: str = ""
    error: str = ""


@dataclass
class Asset:
    name: str
    url: str
    size: int = 0
    digest: str = ""

    @property
    def sha256(self) -> str:
        """``sha256:<hex>`` as published by GitHub, or an empty string."""
        value = (self.digest or "").strip().lower()
        if value.startswith("sha256:"):
            return value[len("sha256:"):]
        return ""


@dataclass
class Release:
    tag: str
    assets: list[Asset] = field(default_factory=list)
    checksums_url: str = ""

    @property
    def version(self) -> str:
        return self.tag.lstrip("vV")

    @property
    def page_url(self) -> str:
        return f"{RELEASES_PAGE}/tag/{self.tag}"


@dataclass
class InstallResult:
    path: Path
    version: str
    replaced: bool
    backup: Path | None = None


# --------------------------------------------------------------------- release
def _get_json(url: str, timeout: float) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read()
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise UpdateError(f"Cannot reach GitHub: {exc}") from exc
    import json

    try:
        data = json.loads(payload)
    except (ValueError, UnicodeDecodeError) as exc:
        raise UpdateError(f"Invalid response from GitHub: {exc}") from exc
    if not isinstance(data, dict):
        raise UpdateError("Unexpected response format from GitHub")
    return data


def fetch_latest(timeout: float = 5.0) -> UpdateInfo:
    """Backwards-compatible lookup used by the About tab."""
    try:
        data = _get_json(RELEASES_API, timeout)
    except UpdateError as exc:
        return UpdateInfo(version="", error=str(exc))
    return UpdateInfo(
        version=str(data.get("tag_name") or "Unknown"),
        url=str(data.get("html_url") or ""),
    )


def fetch_release(timeout: float = 20.0) -> Release:
    data = _get_json(RELEASES_API, timeout)
    assets: list[Asset] = []
    checksums_url = ""
    for item in data.get("assets") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        url = str(item.get("browser_download_url") or "")
        if not name or not url:
            continue
        asset = Asset(
            name=name,
            url=url,
            size=int(item.get("size") or 0),
            digest=str(item.get("digest") or ""),
        )
        assets.append(asset)
        if name == "frp_sha256_checksums.txt":
            checksums_url = url
    tag = str(data.get("tag_name") or "")
    if not tag:
        raise UpdateError("GitHub returned a release without a tag")
    return Release(tag=tag, assets=assets, checksums_url=checksums_url)


# ------------------------------------------------------------------ selection
def platform_tokens(
    system: str | None = None, machine: str | None = None
) -> tuple[str, str]:
    """Map ``sys.platform``/``platform.machine()`` to frp's GOOS/GOARCH."""
    raw_system = (system if system is not None else sys.platform).lower()
    raw_machine = (machine if machine is not None else platform.machine()).lower()

    if raw_system.startswith("win"):
        os_token = "windows"
    else:
        os_token = _OS_TOKENS.get(raw_system, raw_system)
    arch_token = _ARCH_TOKENS.get(raw_machine)
    if arch_token is None:
        raise AssetNotFoundError(
            f"Unsupported CPU architecture: {raw_machine or 'unknown'}"
        )
    return os_token, arch_token


def asset_candidates(
    system: str | None = None, machine: str | None = None
) -> list[str]:
    """Ordered archive suffixes to try, most specific first."""
    os_token, arch_token = platform_tokens(system, machine)
    extension = "zip" if os_token == "windows" else "tar.gz"
    candidates = [f"_{os_token}_{arch_token}.{extension}"]
    # 32-bit x86 is no longer published for every OS; 64-bit runs it via WoW64.
    if arch_token == "386" and os_token in {"windows", "darwin"}:
        candidates.append(f"_{os_token}_amd64.{extension}")
    if arch_token == "arm":
        candidates.append(f"_{os_token}_arm_hf.{extension}")
    return candidates


def select_asset(
    assets: Iterable[Asset], system: str | None = None, machine: str | None = None
) -> Asset:
    items = list(assets)
    candidates = asset_candidates(system, machine)
    for suffix in candidates:
        for asset in items:
            if asset.name.startswith("frp_") and asset.name.endswith(suffix):
                return asset
    os_token, arch_token = platform_tokens(system, machine)
    available = sorted(
        a.name
        for a in items
        if a.name.startswith("frp_") and not a.name.endswith(".txt")
    )
    raise AssetNotFoundError(
        f"No frp build for {os_token}/{arch_token} in this release. "
        f"Available: {', '.join(available) or 'none'}"
    )


# ------------------------------------------------------------------- download
class _Progress:
    """Throttled progress reporting so the UI is not flooded."""

    def __init__(self, callback: Callable[[int, int], None] | None, step: int):
        self.callback = callback
        self.step = max(1, step)
        self.last = -1

    def __call__(self, done: int, total: int) -> None:
        if self.callback is None:
            return
        if done == total or done - self.last >= self.step or self.last < 0:
            self.last = done
            self.callback(done, total)


def download_asset(
    asset: Asset,
    destination: str | Path,
    *,
    progress: Callable[[int, int], None] | None = None,
    cancel: "object | None" = None,
    timeout: float = 30.0,
    chunk_size: int = CHUNK_SIZE,
) -> Path:
    """Stream ``asset`` to ``destination``. Never loads the archive in memory."""
    dest = Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(asset.url, headers={"User-Agent": USER_AGENT})
    report = _Progress(progress, max(chunk_size, 64 * 1024))
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise UpdateError(f"Cannot download {asset.name}: {exc}") from exc

    total = int(response.headers.get("Content-Length") or asset.size or 0)
    if total > MAX_ARCHIVE_BYTES:
        response.close()
        raise UpdateError(f"Archive is unexpectedly large ({total} bytes)")
    written = 0
    try:
        with dest.open("wb") as handle:
            while True:
                if cancel is not None and getattr(cancel, "is_set", lambda: False)():
                    raise UpdateError("Download cancelled")
                chunk = response.read(chunk_size)
                if not chunk:
                    break
                handle.write(chunk)
                written += len(chunk)
                if written > MAX_ARCHIVE_BYTES:
                    raise UpdateError("Archive exceeded the size limit while downloading")
                report(written, total)
    except (OSError, ValueError) as exc:
        raise UpdateError(f"Download failed: {exc}") from exc
    finally:
        response.close()

    if total and written != total:
        raise UpdateError(f"Incomplete download ({written} of {total} bytes)")
    if written == 0:
        raise UpdateError("Downloaded archive is empty")
    return dest


def file_sha256(path: str | Path, chunk_size: int = CHUNK_SIZE) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def fetch_checksums(url: str, timeout: float = 20.0) -> dict[str, str]:
    if not url:
        return {}
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = response.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise UpdateError(f"Cannot fetch checksums: {exc}") from exc
    result: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and len(parts[0]) == 64:
            result[parts[1].lstrip("*")] = parts[0].lower()
    return result


def verify_sha256(path: str | Path, expected: str) -> None:
    expected = (expected or "").strip().lower()
    if expected.startswith("sha256:"):
        expected = expected[len("sha256:"):]
    if not expected:
        return
    actual = file_sha256(path)
    if actual != expected:
        raise UpdateError(
            f"Checksum mismatch for {Path(path).name}: expected {expected}, got {actual}"
        )


# ------------------------------------------------------------------ extraction
def _safe_join(root: Path, member_name: str) -> Path:
    """Resolve an archive member inside ``root`` or raise (Zip Slip guard)."""
    if not member_name or member_name in {".", ".."}:
        raise ExtractionError(f"Unsafe archive entry: {member_name!r}")
    normalised = member_name.replace("\\", "/")
    if normalised.startswith("/") or (len(normalised) > 1 and normalised[1] == ":"):
        raise ExtractionError(f"Absolute path in archive: {member_name!r}")
    parts = [part for part in normalised.split("/") if part not in {"", "."}]
    if not parts or any(part == ".." for part in parts):
        raise ExtractionError(f"Path traversal in archive: {member_name!r}")
    target = root.joinpath(*parts).resolve()
    root_resolved = root.resolve()
    try:
        if os.path.commonpath([str(root_resolved), str(target)]) != str(root_resolved):
            raise ExtractionError(f"Path traversal in archive: {member_name!r}")
    except ValueError as exc:  # different drives on Windows
        raise ExtractionError(f"Path traversal in archive: {member_name!r}") from exc
    return target


def _iter_zip(path: Path) -> Iterable[tuple[str, bool, BinaryIO | None]]:
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if info.is_dir():
                yield info.filename, True, None
                continue
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                raise ExtractionError(f"Symlink in archive: {info.filename!r}")
            with archive.open(info) as handle:
                yield info.filename, False, handle


def _iter_tar(path: Path) -> Iterable[tuple[str, bool, BinaryIO | None]]:
    with tarfile.open(path, "r:*") as archive:
        for member in archive.getmembers():
            if member.issym() or member.islnk():
                raise ExtractionError(f"Link in archive: {member.name!r}")
            if member.isdir():
                yield member.name, True, None
                continue
            if not member.isfile():
                continue
            handle = archive.extractfile(member)
            if handle is None:
                continue
            yield member.name, False, handle


def extract_binary(
    archive_path: str | Path,
    destination_dir: str | Path,
    *,
    binary_name: str = BINARY_NAME,
) -> Path:
    """Extract exactly one file named ``binary_name`` into ``destination_dir``.

    Every entry is validated against ``destination_dir`` before use, entries
    with ``..``, absolute paths or links are rejected outright, and only the
    requested basename is written. The archive is never extracted wholesale.
    """
    archive = Path(archive_path)
    if not archive.is_file():
        raise ExtractionError(f"Archive not found: {archive}")
    dest_root = Path(destination_dir).resolve()
    dest_root.mkdir(parents=True, exist_ok=True)

    is_zip = zipfile.is_zipfile(archive)
    if not is_zip and not tarfile.is_tarfile(archive):
        raise ExtractionError(f"Unsupported or corrupt archive: {archive.name}")

    writer = _iter_zip if is_zip else _iter_tar
    found = False
    fd, temp_name = tempfile.mkstemp(prefix=".frpc-", suffix=".part", dir=str(dest_root))
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as out:
            for member_name, is_dir, handle in writer(archive):
                safe_path = _safe_join(dest_root, member_name)
                if is_dir:
                    continue
                # Only the requested basename is materialised; anything else is
                # validated then skipped, so a malicious archive cannot drop
                # files elsewhere.
                if safe_path.name != binary_name:
                    if handle is not None:
                        handle.close()
                    continue
                if found:
                    if handle is not None:
                        handle.close()
                    raise ExtractionError(
                        f"Archive contains more than one {binary_name}"
                    )
                if handle is None:
                    continue
                try:
                    shutil.copyfileobj(handle, out, CHUNK_SIZE)
                finally:
                    handle.close()
                found = True
            out.flush()
            os.fsync(out.fileno())
        if not found:
            raise ExtractionError(f"{binary_name} was not found in {archive.name}")
    except BaseException:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise
    return temp_path


def _make_executable(path: Path) -> None:
    if os.name == "nt":
        return
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


# -------------------------------------------------------------------- install
def install_binary(
    extracted: str | Path,
    destination: str | Path,
    *,
    backup: bool = True,
) -> tuple[Path, Path | None]:
    """Move the extracted file into place, atomically where possible."""
    source = Path(extracted)
    dest = Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True)
    backup_path = None
    if dest.exists() and backup:
        backup_path = dest.with_name(f"{dest.name}.previous")
        try:
            shutil.copy2(dest, backup_path)
        except OSError:
            backup_path = None
    try:
        os.replace(source, dest)
    except PermissionError as exc:
        raise BinaryInstallError(
            f"Cannot replace {dest} because it is in use. "
            "Stop frpc and try again."
        ) from exc
    except OSError as exc:
        # Cross-device replace (temp on another volume): fall back to a copy.
        try:
            shutil.copy2(source, dest)
            source.unlink(missing_ok=True)
        except OSError:
            raise BinaryInstallError(f"Cannot install {dest}: {exc}") from exc
    _make_executable(dest)
    return dest, backup_path


def install_frpc(
    release: Release,
    asset: Asset,
    bin_dir: str | Path,
    *,
    progress: Callable[[int, int], None] | None = None,
    cancel: "object | None" = None,
    expected_sha256: str = "",
    workdir: str | Path | None = None,
) -> InstallResult:
    """Download, verify and install ``frpc`` from a release asset."""
    target_dir = Path(bin_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    staging_parent = Path(workdir) if workdir else target_dir
    staging_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="frpc-update-", dir=str(staging_parent)) as tmp:
        tmp_path = Path(tmp)
        archive_path = tmp_path / asset.name
        download_asset(asset, archive_path, progress=progress, cancel=cancel)
        checksum = expected_sha256 or asset.sha256
        verify_sha256(archive_path, checksum)
        extracted = extract_binary(archive_path, tmp_path)
        destination = target_dir / BINARY_NAME
        replaced = destination.exists()
        path, backup = install_binary(extracted, destination)
    return InstallResult(path=path, version=release.version, replaced=replaced, backup=backup)


def detect_local_version(exe: str | Path, timeout: float = 3.0) -> str | None:
    """Ask an installed frpc for its version. Returns None if unavailable."""
    import subprocess

    binary = Path(str(exe))
    if not binary.is_file():
        return None
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    for args in ([str(binary), "--version"], [str(binary), "-v"]):
        try:
            completed = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=flags,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        output = f"{completed.stdout or ''} {completed.stderr or ''}"
        for token in output.split():
            cleaned = token.strip().lstrip("vV")
            if cleaned and cleaned[0].isdigit() and "." in cleaned:
                return cleaned
        return None
    return None
