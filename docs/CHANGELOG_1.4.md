# FRP-Gui release notes

## [1.4.1] — frpc downloader

### Added

* **One-click `frpc` download and update** from **Settings → Paths**
  (`frp_gui/core/updates.py`, `frp_gui/ui/updater_dialog.py`):
  * resolves the latest `fatedier/frp` GitHub release;
  * picks the correct asset for OS/CPU (`windows|linux|darwin` ×
    `amd64|arm64|386|arm`), including fallbacks;
  * streams the download with live progress on a worker thread;
  * verifies the published SHA-256 (asset `digest`, or the release checksum file);
  * extracts only `frpc.exe`/`frpc` into `%APPDATA%\FRP-Gui\bin\` (or
    `<app>/data/bin` in portable mode), sets `chmod +x` on Unix, selects the path
    in Settings and saves it;
  * offers to stop a running `frpc` before replacing the binary and keeps
    `frpc.exe.previous` as a rollback;
  * rejects Zip Slip / absolute paths / symlinks and never extracts the whole
    archive.
* `FrpcManager.wait_stopped()` so binary replacement waits for a real process exit.
* `tests/test_updates.py` (41 tests): platform/asset selection, Zip Slip,
  traversal, symlinks, truncated downloads, checksum mismatch, mocked end-to-end
  install, locked-file handling.
* `tests/test_updater_ui.py`: dialog wiring, main-thread progress, auto-adoption
  of the installed path. `tests/test_updates_live.py` is an opt-in live test.

---

## [1.4] — initial 1.4 release

### Added

* **Auto-detection** of `frpc`/`frpc.exe` (including `PATH`) and TOML configs,
  bounded by depth/entry/time budget and run off the UI thread.
* **Settings tab** with General, Paths, Appearance, Startup and Advanced
  sections.

## Fixed

### Data loss / configuration
* **Proxies disappeared when a search filter was active.** Add/delete rebuilt the
  whole TOML file from the visible `Treeview` rows. The list is now a view over
  the parsed document; hidden proxies are never dropped (`ui/app.py`,
  `core/config.py`).
* **Deleting one of several same-named proxies deleted all of them.** Every proxy
  now has a content-derived `uid` and is addressed by it, never by its name.
* **TOML parsing by regex replaced with `tomlkit`.** Comments, quoted keys,
  multi-line strings, nested tables and section order now parse correctly.
* **Unknown keys and sections were erased on every edit.** Edits mutate the
  document in place: `auth`, `webServer`, `transport`, `log`, `includes`,
  per-proxy `healthCheck`, `customDomains`, comments and ordering survive.
* **`localIP` was silently reset to 127.0.0.1.** Edits leave it untouched unless
  the user changes it.
* **Config writes were not crash-safe and had no backups.** All writes are atomic
  (temp file, `fsync`, `os.replace`) and create timestamped, pruned backups.
* **External edits were silently overwritten.** The file is re-checked before
  every mutation; a changed file is reloaded first.
* **Corrupt settings were replaced silently.** They are now quarantined in
  `backups/` with a warning instead of being deleted.
* **Names were interpolated into TOML unescaped.** `tomlkit` now handles quoting
  and escaping.

### Processes and threads
* **Double-clicking Start launched duplicate frpc processes.** A running-instance
  guard plus per-run IDs were added; a late exit from an old process can no
  longer clobber the state of a new one.
* **Stop could hang or leave child processes alive.** Stop now terminates the
  process tree (`taskkill /T /F` on Windows), waits, and escalates to kill.
* **The log reader could hang or crash on bad bytes.** UTF-8 with replacement,
  explicit stream close, generational filtering, and no `None` line crashes.
* **Start before a proper stop was impossible.** State machine
  (`stopped/starting/running/stopping/crashed`) plus working restart.
* **Exit codes were ignored.** Crashes are detected and reported in the status
  line, tray notification and log.
* **frpc ran in the wrong directory.** The config's folder (or the configured
  working directory) is used as `cwd`.
* **Tkinter was called from worker threads** (GIF frames, tray menu callbacks).
  Everything now goes through `UiDispatcher` onto the main thread.
* **`after` callbacks fired after destroy.** All timers are tracked, cancelled
  and the GIF animation is stopped on exit.
* **Closing the window could make the app unclosable.** Close-to-tray falls back
  to a real exit when no tray backend is available; tray Exit performs a clean
  shutdown (`FrpcManager.shutdown`, `destroy`).

### Windows integration
* **Autostart registered a bare `python.exe`.** The full quoted command line is
  used (`pythonw.exe script.py --startup`, or `FRPGui.exe --startup` if frozen),
  with a verifier that reports missing targets.
* **Autostart was rewritten on every settings save.** It is now applied only when
  the checkbox changes, with errors surfaced to the user.

### Networking / input
* **IPv6 addresses were mangled** (`split(":", 1)`). `[fd00::1]:7000`, bare IPv6
  and hostnames are all handled; ports are range-checked (1–65535).
* **Invalid input failed silently.** The proxy dialog validates and explains the
  problem; the config can be validated before starting.

### Settings
* **Settings lived next to the CWD/CWD-dependent.** Moved to
  `%APPDATA%/FRP-Gui/settings.json` (override `FRP_GUI_DATA_DIR`, or portable
  mode). FRP-Gui 1.3 settings are imported automatically and the old file is
  left in place. Unknown setting keys are preserved.

## Refactor

* Split the 544-line monolith into `frp_gui/core`, `frp_gui/ui`, `frp_gui/utils`
  and `tests`. Tkinter is still the UI toolkit; `tomlkit` is the only new
  required dependency.
* `FRPGui.py` remains a working entry point (`python FRPGui.py`).

## New features

* **Auto-detection** of `frpc`/`frpc.exe` (including `PATH`) and TOML configs,
  bounded by depth/entry/time budget and run off the UI thread.
* **Settings tab** with General, Paths, Appearance, Startup and Advanced
  sections.
* **Edit and duplicate** proxies (duplicates deep-copy nested tables and get a
  unique name).
* **Pre-start validation** with a readable issue list (errors and warnings).
* **Monitoring**: status line with pid and uptime, crash/exit reporting, rotating
  app log and frpc log file, "open log folder" actions.
* Light/dark/system theme, configurable font size and log buffer size.
* `--startup`, `--minimized`, `--config`, `--version` CLI flags.
* PyInstaller spec (`FRPGui.spec`).

## Tests

`python -m pytest` — 109 tests covering TOML round-trips, atomic writes,
settings migration, IPv6, process lifecycle with real child processes, discovery,
autostart, the UI data flows (filter + delete, duplicate names, external edits)
and lifecycle/exit behaviour.
