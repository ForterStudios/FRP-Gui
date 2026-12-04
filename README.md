# FRP-Gui

A lightweight Python GUI for managing [FRP](https://github.com/fatedier/frp) (Fast Reverse Proxy) clients and proxies.

Create, edit, duplicate and remove FRP tunnel definitions without hand-editing TOML, run `frpc` with live logs and status monitoring, and keep your own TOML sections and comments intact.

**Version 1.4**

## Features

* Proxy manager: add, edit, duplicate and delete TCP/UDP/HTTP/etc. tunnels.
* Filtering and sorting never modifies hidden proxies — the list is a view over the parsed config, not the data source.
* Configuration is edited **in place** with `tomlkit`: unknown sections (`auth`, `webServer`, `transport`, `log`, …), nested tables and comments are preserved.
* Every save is atomic (temp file + `os.replace`) and creates a timestamped backup.
* Unique IDs per proxy, so proxies with the same name can be edited or removed independently.
* Start / stop / restart `frpc` with crash detection, exit codes, uptime and a status line.
* Live log view (main-thread safe) plus a rotating log file on disk.
* Automatic detection of `frpc`/`frpc.exe` and `frpc.toml`.
* Settings tab with **General, Paths, Appearance, Startup, Advanced** sections.
* IPv4, IPv6 (`[fd00::1]:7000`) and port validation everywhere.
* Optional tray icon (`pystray` + `Pillow`), optional Windows autostart that works for both script and packaged runs.
* Settings are stored per user in `%APPDATA%\FRP-Gui\settings.json`, independent of the working directory.

## Requirements

* Python 3.9+ with `tkinter`
* `tomlkit` (required)
* `pystray` + `Pillow` (optional, tray only)

```bash
pip install -r requirements.txt
```

## Usage

1. Install the dependencies.
2. Put `frpc`/`frpc.exe` and your `frpc.toml` anywhere; the app can auto-detect them.
3. Run:

```bash
python FRPGui.py
```

Options: `--startup` (login launch, starts minimized), `--minimized`, `--config <path>`, `--version`.

### Settings tab

| Section | What it controls |
|---------|------------------|
| General | delete confirmation, update check, GIF, tray behaviour, data folder |
| Paths | frpc executable, TOML path, server `host:port`, auto-detection, **Download / Update frpc** |
| Appearance | system/light/dark theme, font size, log buffer size |
| Startup | Windows Run key, autostart frpc, registry status |
| Advanced | working directory, extra frpc args, log level, pre-start validation, backup retention |

### Downloading and updating frpc

**Settings → Paths → Download / Update frpc** fetches the latest release from
`fatedier/frp`, picks the archive for your OS and CPU (`windows_amd64`,
`linux_arm64`, `darwin_arm64`, …), verifies its SHA-256 and installs only
`frpc.exe`/`frpc` into the data folder's `bin/` directory. The path is selected
automatically and saved. If `frpc` is running you are offered to stop it before
the binary is replaced; the previous binary is kept as `frpc.exe.previous`.

Download and extraction run on a worker thread, all UI updates go through the
main-thread dispatcher, and archive entries are validated against Zip Slip,
absolute paths and symlinks.

### Where files live

| Item | Location |
|------|----------|
| Settings | `%APPDATA%\FRP-Gui\settings.json` |
| frpc binary (downloaded) | `%APPDATA%\FRP-Gui\bin\` |
| App log | `%APPDATA%\FRP-Gui\logs\frp-gui.log` |
| frpc log | `%APPDATA%\FRP-Gui\logs\frpc.log` |
| Config backups | `%APPDATA%\FRP-Gui\backups\` |

Override with `FRP_GUI_DATA_DIR`; create `portable.txt` next to the app for portable mode.
Settings from 1.3 (`frp_gui_config.json`) are imported automatically on first start and left in place.

## Project layout

```
FRPGui.py            compatibility entry point
frp_gui/__main__.py  CLI/bootstrap
frp_gui/core/        config, settings, validation, processes, discovery, autostart
frp_gui/ui/          Tkinter widgets, dispatcher, tray, theme
frp_gui/utils/       paths, atomic IO, networking
tests/               pytest suite
docs/AUDIT_1.3.md    audit, plan and risk register
```

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

UI and process integration tests need a desktop session; they skip automatically on headless hosts.

## Building an executable

```bash
pip install pyinstaller
pyinstaller FRPGui.spec --noconfirm
```

The exe writes user data to `%APPDATA%\FRP-Gui`, so it works from a read-only folder.

## License

Shared as-is. Feel free to modify it for your own FRP setup.
