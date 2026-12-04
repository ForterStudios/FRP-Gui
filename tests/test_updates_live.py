"""Live download of the real frpc binary from GitHub.

Opt-in because it downloads ~15 MB:
    FRP_GUI_LIVE_TESTS=1 python -m pytest tests/test_updates_live.py
"""

from __future__ import annotations

import os
import subprocess

import pytest

from frp_gui.core import updates

pytestmark = pytest.mark.skipif(
    os.environ.get("FRP_GUI_LIVE_TESTS", "") not in {"1", "true", "yes"},
    reason="set FRP_GUI_LIVE_TESTS=1 to download the real frpc release",
)


def test_live_release_matches_platform_and_installs(tmp_path):
    release = updates.fetch_release(timeout=40)
    assert release.version
    asset = updates.select_asset(release.assets)
    assert asset.size > 1_000_000
    if os.name == "nt":
        assert asset.name.endswith(".zip")
    else:
        assert asset.name.endswith(".tar.gz")

    checksums = updates.fetch_checksums(release.checksums_url)
    expected = asset.sha256 or checksums.get(asset.name, "")
    assert expected, "no checksum available to verify the download"

    seen: list[tuple[int, int]] = []
    result = updates.install_frpc(
        release,
        asset,
        tmp_path / "bin",
        progress=lambda done, total: seen.append((done, total)),
        expected_sha256=expected,
        workdir=tmp_path,
    )
    assert result.path.is_file()
    assert result.path.stat().st_size > 1_000_000
    assert seen and seen[-1][0] == seen[-1][1]
    if os.name != "nt":
        assert os.access(result.path, os.X_OK)

    version = updates.detect_local_version(result.path, timeout=20)
    assert version and version.startswith(release.version.rsplit(".", 1)[0].split(".")[0])

    # The installed binary must actually run.
    completed = subprocess.run(
        [str(result.path), "--version"],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert completed.returncode == 0
    assert release.version.lstrip("v") in completed.stdout
