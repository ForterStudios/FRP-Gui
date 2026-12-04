# Changelog

## [1.4.1] — 2026-12-04

### Fixed

- Configs created by FRP-Gui 1.3 with a glued table header (for example
  `remotePort = 48010[[proxies]]`) now load again instead of failing with
  `Invalid TOML: Invalid number`.
  - **Write side:** the document is parsed from a newline-terminated copy and every
    save is newline-terminated, so adding a proxy can no longer append a header onto
    the previous value. This was the original cause of the corruption.
  - **Read side:** when `tomlkit` rejects a file, glued headers of the form
    `<value>[[proxies]]` / `<value>[section]` are detected, the text is repaired in
    memory and re-validated, and you are asked once whether to fix the file.
  - Repair keeps the damaged original as `frpc.toml.corrupt` plus a timestamped
    backup, never rewrites the file without consent, and leaves unrelated TOML
    errors reported as errors instead of "repairing" them.
  - The proxy list is usable from the repaired document even if you decline, and the
    repair prompt is deferred so it can never block application startup.
  - Comment lines such as `# see [[proxies]]` are never rewritten.
- Repairs that would still leave the file unparseable fall back to the normal error
  path, so a broken config is never silently rewritten with data loss.

### Added

- One-click `frpc` download and update directly from Settings -> Paths: resolves the
  latest `fatedier/frp` release, picks the archive for the current OS/CPU
  (`windows|linux|darwin` x `amd64|arm64|386|arm`), downloads it with live progress,
  verifies the published SHA-256 and installs only `frpc.exe`/`frpc` into
  `%APPDATA%\FRP-Gui\bin` (or `<app>/data/bin` in portable mode).
- The installed binary path is selected and saved automatically, `chmod +x` is applied
  on Unix, a running `frpc` is stopped before replacement, and `frpc.exe.previous` is
  kept as a rollback.
- Archive extraction is hardened against Zip Slip, absolute paths, symbolic links and
  oversized downloads; only the requested binary is ever written.
- Edit and duplicate proxies; duplicates deep-copy nested tables and receive a unique name.
- Auto-detection of `frpc`/`frpc.exe` (including `PATH`) and TOML configuration files,
  bounded by depth, entry count and time budget, running off the UI thread.
- Settings tab with General, Paths, Appearance, Startup and Advanced sections.
- Pre-start configuration validation with a readable list of errors and warnings.
- FRPC monitoring: pid, uptime, exit code and crash reporting in the status line, plus
  rotating application and frpc log files.
- Optional light/dark/system theme, configurable font size and log buffer size.
- `--startup`, `--minimized`, `--config` and `--version` command line flags, and a
  PyInstaller build spec.

### Fixed (1.4 baseline)

- Adding or deleting a proxy no longer loses proxies hidden by the search filter; the
  list is a view over the parsed document, never the data source.
- Deleting one of several same-named proxies no longer deletes all of them; every proxy
  has a stable, content-derived ID and is addressed by it.
- TOML is read and written with `tomlkit` instead of regular expressions. Unknown keys
  and sections (`auth`, `webServer`, `transport`, `log`, `includes`, per-proxy
  `healthCheck`, `customDomains`), comments and ordering are preserved on every edit.
- `localIP` is no longer silently reset to `127.0.0.1`, and proxy names are escaped
  correctly instead of being interpolated into TOML.
- Configuration writes are atomic (temp file plus `os.replace`) with pruned timestamped
  backups, and external edits made while the app is open are detected before saving.
- Corrupt settings are quarantined in `backups/` with a warning instead of being
  silently discarded, and unknown setting keys survive a save.
- frpc lifecycle: duplicate starts are rejected, late exits from an old process cannot
  clobber a new one, stopping terminates the whole process tree, restart works,
  crashes are reported, and frpc runs in the configuration's directory.
- Log reading handles encoding errors and stream closure without hanging, and both the
  live log view and log files are bounded.
- All Tkinter access happens on the main thread, including GIF frames and tray menu
  callbacks; timers and animations are cancelled on exit.
- Closing the window no longer traps the application when no tray backend is available;
  tray Exit performs a clean shutdown.
- Windows autostart now registers a complete, quoted command line
  (`pythonw.exe script.py --startup`, or the frozen `FRPGui.exe --startup`) and is only
  rewritten when the setting changes.
- IPv4, IPv6 (`[fd00::1]:7000`) and port handling is correct everywhere, with port
  values range-checked to 1-65535 instead of failing silently.
- Settings moved to `%APPDATA%\FRP-Gui\settings.json`, independent of the working
  directory; FRP-Gui 1.3 settings are imported automatically and the old file is left
  in place.
