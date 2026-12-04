from __future__ import annotations

import hashlib
import io
import os
import stat
import tarfile
import zipfile
from pathlib import Path

import pytest

from frp_gui.core import updates
from frp_gui.core.updates import (
    Asset,
    AssetNotFoundError,
    ExtractionError,
    Release,
    UpdateError,
    asset_candidates,
    extract_binary,
    install_frpc,
    platform_tokens,
    select_asset,
)

WINDOWS_ASSETS = [
    Asset("frp_0.72.0_windows_amd64.zip", "https://example/win-amd64.zip", 100),
    Asset("frp_0.72.0_windows_arm64.zip", "https://example/win-arm64.zip", 100),
    Asset("frp_0.72.0_linux_amd64.tar.gz", "https://example/linux-amd64.tar.gz", 100),
    Asset("frp_0.72.0_linux_arm64.tar.gz", "https://example/linux-arm64.tar.gz", 100),
    Asset("frp_0.72.0_darwin_amd64.tar.gz", "https://example/darwin-amd64.tar.gz", 100),
    Asset("frp_0.72.0_darwin_arm64.tar.gz", "https://example/darwin-arm64.tar.gz", 100),
    Asset("frp_sha256_checksums.txt", "https://example/sums.txt", 100),
]


# ------------------------------------------------------------------ platform
@pytest.mark.parametrize(
    "system,machine,expected",
    [
        ("win32", "AMD64", ("windows", "amd64")),
        ("win32", "ARM64", ("windows", "arm64")),
        ("win32", "x86", ("windows", "386")),
        ("linux", "x86_64", ("linux", "amd64")),
        ("linux", "aarch64", ("linux", "arm64")),
        ("darwin", "arm64", ("darwin", "arm64")),
        ("darwin", "x86_64", ("darwin", "amd64")),
    ],
)
def test_platform_tokens(system, machine, expected):
    assert platform_tokens(system, machine) == expected


def test_unknown_architecture_is_rejected():
    with pytest.raises(AssetNotFoundError):
        platform_tokens("linux", "sparc64")


def test_asset_candidates_prefers_exact_then_fallbacks():
    assert asset_candidates("win32", "AMD64") == ["_windows_amd64.zip"]
    assert asset_candidates("linux", "x86_64") == ["_linux_amd64.tar.gz"]
    assert asset_candidates("win32", "x86")[0] == "_windows_386.zip"
    assert asset_candidates("win32", "x86")[-1] == "_windows_amd64.zip"


@pytest.mark.parametrize(
    "system,machine,asset_name",
    [
        ("win32", "AMD64", "frp_0.72.0_windows_amd64.zip"),
        ("win32", "ARM64", "frp_0.72.0_windows_arm64.zip"),
        ("linux", "x86_64", "frp_0.72.0_linux_amd64.tar.gz"),
        ("linux", "aarch64", "frp_0.72.0_linux_arm64.tar.gz"),
        ("darwin", "arm64", "frp_0.72.0_darwin_arm64.tar.gz"),
    ],
)
def test_select_asset_per_platform(system, machine, asset_name):
    assert select_asset(WINDOWS_ASSETS, system, machine).name == asset_name


def test_select_asset_never_picks_checksum_file():
    asset = select_asset(WINDOWS_ASSETS, "linux", "x86_64")
    assert asset.name.endswith(".tar.gz")


def test_select_asset_reports_available_builds():
    with pytest.raises(AssetNotFoundError) as excinfo:
        select_asset(WINDOWS_ASSETS, "freebsd", "386")
    assert "freebsd" in str(excinfo.value)


def test_asset_sha256_parsing():
    assert Asset("a", "u", 1, "sha256:ABCdef").sha256 == "abcdef"
    assert Asset("a", "u", 1, "").sha256 == ""


# ------------------------------------------------------------------ archives
def make_zip(path: Path, entries: dict[str, bytes] | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in (entries or {}).items():
            archive.writestr(name, data)
    return path


def test_extract_binary_from_nested_folder(tmp_path: Path):
    archive = make_zip(
        tmp_path / "frp.zip",
        {
            "frp_0.72.0_windows_amd64/": b"",
            "frp_0.72.0_windows_amd64/LICENSE": b"license",
            "frp_0.72.0_windows_amd64/frps.exe": b"server",
            "frp_0.72.0_windows_amd64/frpc.exe": b"client-binary",
        },
    )
    out = extract_binary(archive, tmp_path / "bin", binary_name="frpc.exe")
    assert out.read_bytes() == b"client-binary"


def test_extract_binary_tar_gz(tmp_path: Path):
    archive = tmp_path / "frp.tar.gz"
    payload = b"unix-client"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("frp_0.72.0_linux_amd64/frpc")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
    out = extract_binary(archive, tmp_path / "bin", binary_name="frpc")
    assert out.read_bytes() == payload


def test_extract_binary_missing_member(tmp_path: Path):
    archive = make_zip(tmp_path / "frp.zip", {"frp/frps.exe": b"x"})
    with pytest.raises(ExtractionError):
        extract_binary(archive, tmp_path / "bin", binary_name="frpc.exe")


def test_missing_frpc_does_not_leave_partial_file(tmp_path: Path):
    archive = make_zip(tmp_path / "frp.zip", {"frp/README": b"x"})
    out_dir = tmp_path / "bin"
    with pytest.raises(ExtractionError):
        extract_binary(archive, out_dir, binary_name="frpc.exe")
    assert list(out_dir.glob("*")) == []


def test_rejects_duplicate_binaries(tmp_path: Path):
    archive = make_zip(
        tmp_path / "frp.zip",
        {"a/frpc.exe": b"one", "b/frpc.exe": b"two"},
    )
    with pytest.raises(ExtractionError):
        extract_binary(archive, tmp_path / "bin", binary_name="frpc.exe")


@pytest.mark.parametrize(
    "entry",
    [
        "../evil.exe",
        "../../evil.exe",
        "frp/../../../evil.exe",
        "/etc/cron.d/evil",
        "..\\..\\windows\\system32\\evil.exe",
    ],
)
def test_zip_slip_is_blocked(tmp_path: Path, entry: str):
    archive = make_zip(tmp_path / "evil.zip", {entry: b"malicious"})
    out_dir = tmp_path / "bin"
    with pytest.raises(ExtractionError):
        extract_binary(archive, out_dir, binary_name="frpc.exe")
    # Nothing may be written outside (or inside) the destination.
    assert not (tmp_path / "evil.exe").exists()
    assert not (tmp_path.parent / "evil.exe").exists()
    assert list(out_dir.glob("*")) == []


def test_tar_traversal_is_blocked(tmp_path: Path):
    archive = tmp_path / "evil.tar.gz"
    payload = b"malicious"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("../../evil-frpc")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
    with pytest.raises(ExtractionError):
        extract_binary(archive, tmp_path / "bin", binary_name="frpc")


def test_symlink_member_is_rejected(tmp_path: Path):
    archive = tmp_path / "link.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("frp/frpc")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tar.addfile(info)
    with pytest.raises(ExtractionError):
        extract_binary(archive, tmp_path / "bin", binary_name="frpc")


def test_zip_symlink_is_rejected(tmp_path: Path):
    archive = tmp_path / "link.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        info = zipfile.ZipInfo("frp/frpc.exe")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(ExtractionError):
        extract_binary(archive, tmp_path / "bin", binary_name="frpc.exe")


def test_corrupt_archive_is_rejected(tmp_path: Path):
    archive = tmp_path / "junk.zip"
    archive.write_bytes(b"this is not an archive")
    with pytest.raises(ExtractionError):
        extract_binary(archive, tmp_path / "bin", binary_name="frpc.exe")


# -------------------------------------------------------------- downloads
def test_download_asset_streams_and_reports_progress(tmp_path: Path, monkeypatch):
    payload = b"x" * 5000
    asset = Asset("frp_0.72.0_windows_amd64.zip", "https://example/a.zip", len(payload))
    seen: list[tuple[int, int]] = []

    def fake_urlopen(request, timeout=None):
        return make_response(payload)

    monkeypatch.setattr(updates.urllib.request, "urlopen", fake_urlopen)
    dest = tmp_path / "a.zip"
    updates.download_asset(asset, dest, progress=lambda d, t: seen.append((d, t)), chunk_size=1024)
    assert dest.read_bytes() == payload
    assert seen[-1] == (len(payload), len(payload))
    assert seen == sorted(seen)


def test_download_asset_rejects_truncated_body(tmp_path: Path, monkeypatch):
    payload = b"short"
    asset = Asset("a.zip", "https://example/a.zip", 999)

    monkeypatch.setattr(
        updates.urllib.request,
        "urlopen",
        lambda request, timeout=None: make_response(payload, content_length=999),
    )
    with pytest.raises(UpdateError):
        updates.download_asset(asset, tmp_path / "a.zip")


def test_download_asset_cancellation(tmp_path: Path, monkeypatch):
    import threading

    cancel = threading.Event()
    cancel.set()
    asset = Asset("a.zip", "https://example/a.zip", 10)
    monkeypatch.setattr(
        updates.urllib.request,
        "urlopen",
        lambda request, timeout=None: make_response(b"0123456789"),
    )
    with pytest.raises(UpdateError):
        updates.download_asset(asset, tmp_path / "a.zip", cancel=cancel)


def test_verify_sha256_detects_mismatch(tmp_path: Path):
    target = tmp_path / "f.bin"
    target.write_bytes(b"data")
    good = hashlib.sha256(b"data").hexdigest()
    updates.verify_sha256(target, good)
    updates.verify_sha256(target, f"sha256:{good}")
    with pytest.raises(UpdateError):
        updates.verify_sha256(target, "0" * 64)


def test_fetch_checksums_parses_release_file(monkeypatch):
    first = "5197c1b6" + "0" * 56
    text = (
        f"{first}  frp_0.72.0_windows_amd64.zip\n"
        "# comment\n"
        "short-hash  frp_ignored.zip\n"
        "a" * 64 + "  frp_0.72.0_linux_amd64.tar.gz\n"
    )
    monkeypatch.setattr(
        updates.urllib.request,
        "urlopen",
        lambda request, timeout=None: make_response(text.encode()),
    )
    checksums = updates.fetch_checksums("https://example/sums.txt")
    assert checksums["frp_0.72.0_windows_amd64.zip"] == first
    assert "frp_ignored.zip" not in checksums


# ---------------------------------------------------------- end-to-end (mocked)
class FakeResponse:
    def __init__(self, payload: bytes, content_length: int | None = None):
        self._stream = io.BytesIO(payload)
        self.headers = {
            "Content-Length": str(content_length if content_length is not None else len(payload))
        }

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()


def make_response(payload: bytes, content_length: int | None = None) -> FakeResponse:
    return FakeResponse(payload, content_length)


def build_windows_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("frp_0.72.0_windows_amd64/frpc.exe", b"MZ-fake-binary")
        archive.writestr("frp_0.72.0_windows_amd64/frps.exe", b"MZ-fake-server")
        archive.writestr("frp_0.72.0_windows_amd64/frpc.toml", b"serverAddr = '1.2.3.4'")
    return buffer.getvalue()


def test_install_frpc_end_to_end_with_mock_network(tmp_path: Path, monkeypatch):
    payload = build_windows_zip()
    digest = hashlib.sha256(payload).hexdigest()
    asset = Asset(
        "frp_0.72.0_windows_amd64.zip", "https://example/frp.zip", len(payload),
        digest=f"sha256:{digest}",
    )
    release = Release(tag="v0.72.0", assets=[asset])

    monkeypatch.setattr(
        updates.urllib.request,
        "urlopen",
        lambda request, timeout=None: make_response(payload),
    )
    events: list[tuple[int, int]] = []
    result = install_frpc(
        release, asset, tmp_path / "bin", progress=lambda d, t: events.append((d, t))
    )

    assert result.version == "0.72.0"
    assert result.path == tmp_path / "bin" / updates.BINARY_NAME
    assert result.path.read_bytes() == b"MZ-fake-binary"
    assert result.replaced is False
    assert events and events[-1][0] == events[-1][1]
    # Only the client binary is installed; frps and configs are not.
    installed = sorted(p.name for p in (tmp_path / "bin").iterdir())
    assert installed == [updates.BINARY_NAME]


def test_install_frpc_checksum_mismatch_aborts(tmp_path: Path, monkeypatch):
    payload = build_windows_zip()
    asset = Asset(
        "frp_0.72.0_windows_amd64.zip", "https://example/frp.zip", len(payload),
        digest="sha256:" + "0" * 64,
    )
    monkeypatch.setattr(
        updates.urllib.request,
        "urlopen",
        lambda request, timeout=None: make_response(payload),
    )
    bin_dir = tmp_path / "bin"
    with pytest.raises(UpdateError):
        install_frpc(Release(tag="v0.72.0", assets=[asset]), asset, bin_dir)
    assert not (bin_dir / updates.BINARY_NAME).exists()


def test_install_frpc_replaces_existing_and_keeps_backup(tmp_path: Path, monkeypatch):
    payload = build_windows_zip()
    asset = Asset(
        "frp_0.72.0_windows_amd64.zip", "https://example/frp.zip", len(payload),
        digest=hashlib.sha256(payload).hexdigest(),
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    old = bin_dir / updates.BINARY_NAME
    old.write_bytes(b"old-version")
    monkeypatch.setattr(
        updates.urllib.request,
        "urlopen",
        lambda request, timeout=None: make_response(payload),
    )
    result = install_frpc(Release(tag="v0.72.0", assets=[asset]), asset, bin_dir)
    assert result.replaced is True
    assert result.backup is not None and result.backup.read_bytes() == b"old-version"
    assert old.read_bytes() == b"MZ-fake-binary"


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_install_sets_executable_bit(tmp_path: Path):
    source = tmp_path / "frpc"
    source.write_bytes(b"#!/bin/sh\n")
    dest, _ = updates.install_binary(source, tmp_path / "bin" / "frpc", backup=False)
    assert dest.stat().st_mode & stat.S_IXUSR


def test_install_binary_reports_locked_file(tmp_path: Path, monkeypatch):
    source = tmp_path / "frpc"
    source.write_bytes(b"new")
    dest = tmp_path / "bin" / "frpc"
    dest.parent.mkdir()
    dest.write_bytes(b"old")

    def locked(src, dst):
        raise PermissionError("file in use")

    monkeypatch.setattr(updates.os, "replace", locked)
    with pytest.raises(updates.BinaryInstallError) as excinfo:
        updates.install_binary(source, dest, backup=False)
    assert "in use" in str(excinfo.value)


def test_fetch_release_parses_assets(monkeypatch):
    import json

    body = json.dumps(
        {
            "tag_name": "v0.72.0",
            "html_url": "https://github.com/fatedier/frp/releases/tag/v0.72.0",
            "assets": [
                {
                    "name": "frp_0.72.0_windows_amd64.zip",
                    "browser_download_url": "https://example/win.zip",
                    "size": 123,
                    "digest": "sha256:abc",
                },
                {
                    "name": "frp_sha256_checksums.txt",
                    "browser_download_url": "https://example/sums.txt",
                    "size": 10,
                    "digest": "",
                },
            ],
        }
    ).encode()
    monkeypatch.setattr(
        updates.urllib.request, "urlopen", lambda request, timeout=None: make_response(body)
    )
    release = updates.fetch_release()
    assert release.tag == "v0.72.0"
    assert release.version == "0.72.0"
    assert release.checksums_url == "https://example/sums.txt"
    assert select_asset(release.assets, "win32", "AMD64").name.endswith("windows_amd64.zip")
