# FRP-Gui 1.3 — audit, plan and risk register

Baseline: `FRPGui.py` (544 lines, commit `c3c1ca3`), README, `requirements.txt`.
Platform audited: Windows 10/11, Python 3.14, Tk 8.6, optional `pystray`/`Pillow`.

## 1. Confirmed defects (with impact)

### Data integrity / configuration
| # | Defect | Impact |
|---|--------|--------|
| D1 | `add_proxy()` / `delete_proxy()` rebuild the entire TOML from `Treeview` rows. The tree contains only rows matching the search filter. | **Silent loss of every hidden proxy** whenever a filter is active. Critical. |
| D2 | Deletion is by proxy `name`; all rows with the same name are removed. Treeview values are the only source of truth. | Cannot delete one of several identically named proxies; no stable identity. |
| D3 | TOML is parsed with `re.search` / `content.split("[[proxies]]")`. | Breaks on comments, single quotes, multi-line strings, nested tables, quoted keys, inline tables, section order. Values can be mis-attributed to the wrong proxy. |
| D4 | Every edit rewrites the file from scratch with 6 hardcoded keys. | Drops `auth`, `transport`, `webServer`, `log`, `includes`, per-proxy `healthCheck`/`customDomains`/`transport`, comments, ordering. `localIP` reset to `127.0.0.1`. Values are interpolated without escaping. |
| D5 | Plain `open(path, "w")` write. | Truncation window: power loss / crash destroys the user config. No backups. |
| D6 | Config is re-read only on explicit add/delete/browse; external edits are never picked up. | GUI silently saves stale data over an external `frpc.toml` edit. |
| D7 | `except: pass` around settings/config load. | Corrupt settings are discarded and silently replaced by defaults; decode errors look like "no proxies". |
| D8 | Settings stored as `frp_gui_config.json` relative to the current working directory. | Launching from another directory (shortcut, autostart, PyInstaller) loses all settings. In a read-only install dir saving fails silently. |
| D9 | Ports accepted as `.isdigit()` strings only; no range check; local IP not editable/validated; `server_addr.split(":", 1)` cuts IPv6 addresses. | Invalid `0`/`70000` ports and broken IPv6 (`fd00::1` -> host `fd00`, port `:1`) can be written to the config. |

### Process / threads / lifecycle
| # | Defect | Impact |
|---|--------|--------|
| P1 | `start_frpc()` has no "already running" guard. | Double-click spawns duplicate frpc processes; only the last is tracked. |
| P2 | `stop_frpc()` only `terminate()`s and never waits/kills. | Process may survive shutdown; no restart until reader thread notices EOF. |
| P3 | `on_frpc_exit()` always clears `self.frpc_process`. A late exit from an old process can clobber a newly started one. | Start button re-enabled while a new process is running; state corruption. |
| P4 | Reader thread loop `iter(stdout.readline, '')` without encoding/error handling; `readline` may return `None` on stop. | Thread can hang forever; `UnicodeDecodeError` kills logging with a traceback. |
| P5 | stdout/stderr merged, no encoding specified, no timestamps, unbounded `Text` widget. | Garbled Cyrillic logs on Windows, memory growth on long sessions, no log file. |
| P6 | No exit-code / crash distinction, no status, no uptime, no restart. | User cannot tell "stopped by me" from "crashed". |
| P7 | No working directory set for frpc. | Relative paths in config (`includes`, TLS files) resolve against the GUI's CWD. |
| P8 | `on_closing()` only withdraws/iconifies; second window close does not exit. Tray exit calls `root.destroy()` straight from the pystray thread. | App can become unclosable; Tk calls from non-main threads crash on Windows/Tcl builds. |

### Tkinter thread safety
| # | Defect | Impact |
|---|--------|--------|
| T1 | `tk.PhotoImage(...)` is created in the network worker thread (`fetch_about_data`). Tcl objects are created off the main thread. | Random Tcl crashes / "out of stack space", especially on Windows. |
| T2 | pystray menu callbacks call `root.after(...)`, i.e. Tk API from the tray thread. | Not Tk-thread-safe by contract; can deadlock during shutdown. |
| T3 | Animation/`after` loops are never cancelled. | Callbacks fire after `destroy()` -> `TclError` tracebacks on exit. |
| T4 | GitHub/GIF HTTP requests are fired unconditionally at startup. | Startup blocks privacy/network-wise, errors leak to stdout, no opt-out. |

### Windows integration
| # | Defect | Impact |
|---|--------|--------|
| W1 | `toggle_windows_autostart()` registers only `"{sys.executable}"` for Python runs. | Registry entry starts bare `python.exe` without the script — broken autostart. Missing `pythonw.exe`, no `--minimized`, no quoting of the script path. |
| W2 | Registry is toggled on every settings save (including every server-address keystroke). Registry errors swallowed. | Redundant writes, silent autostart failures, `CloseKey` leaks on exception. |
| W3 | `sys.argv[0]` may be relative; PyInstaller one-file path not handled distinctly. | Wrong executable in registry. |

### UX / input
| # | Defect | Impact |
|---|--------|--------|
| U1 | `add_proxy()` silently returns on invalid input; no feedback. | Button appears broken. |
| U2 | Duplicate names allowed; only the first selected row is deleted though the tree supports multi-select. | Ambiguous configs, tedious deletion. |
| U3 | Search filters only the tree; sorting re-reads headings; no edit, no duplicate, no reload. | Core workflow gaps. |
| U4 | Client-side `name` interpolation into TOML without escaping. | A quote/newline in a name produces corrupt TOML. |
| U5 | No validation before `frpc` start. | Opaque frpc errors in the log only. |
| U6 | No auto-detection of `frpc` / TOML. | Manual path hunting after every install. |

## 2. Target structure

```
FRPGui.py                  # compatibility entry point (same `python FRPGui.py`)
frp_gui/
  __init__.py              # VERSION = "1.4.0"
  core/
    config.py              # tomlkit document manager, in-place CRUD, atomic save + backups
    models.py              # ProxyInput / ProxyRecord / issue types
    settings.py            # permanent settings store, migration, atomic save
    validation.py          # pre-start / pre-save config validation
    process.py             # supervised frpc process + event queue
    discovery.py           # bounded frpc / config auto-discovery
    autostart.py           # Windows Run key, Python and frozen commands
    logging_setup.py       # rotating app log + frpc log file
    updates.py             # GitHub release check (no UI)
  ui/
    app.py                 # main window / controller
    dispatcher.py          # thread -> Tk main-thread queue
    manage_tab.py          # proxy list, add/edit/duplicate/delete, search
    logs_tab.py            # frpc controls, live logs, status
    settings_tab.py        # General / Paths / Appearance / Startup / Advanced
    about_tab.py
    dialogs.py             # proxy editor + validation result
    gifplayer.py           # main-thread GIF frames + animation
    tray.py                # pystray wrapper, queue-only callbacks
    theme.py               # light/dark ttk styles
  utils/
    paths.py               # app/data/resource dirs, portable mode
    atomic.py              # atomic write, backups, safe read
    net.py                 # IPv4/IPv6 host:port parsing, port/ip validation
tests/
  test_net.py test_config.py test_settings.py test_validation.py
  test_process.py test_discovery.py test_autostart.py test_ui_smoke.py
```

No stack change: Tkinter stays, `tomlkit` is the only new required runtime dependency,
`pystray`/`Pillow` remain optional.

## 3. Implementation order

1. **Stage 1 (fixes):** utils + core config/settings/process/autostart; new UI wired on top.
   Fixes D1–D9, P1–P8, T1–T4, W1–W3, U1–U5. Tests after each module group.
2. **Stage 2 (refactor):** the package split above, thin `FRPGui.py`, README update,
   `requirements.txt` / `requirements-dev.txt`. No functional removals; legacy settings
   and TOML files keep working. UI smoke test.
3. **Stage 3 (features):** auto-discovery, Settings tab with 5 sections, proxy edit +
   duplicate, pre-start validation dialog, process status/monitoring and log files.
   Full test run + manual launch check.

Each stage is committed separately only after its tests pass.

## 4. Risks and mitigations

| Risk | Mitigation |
|------|-----------|
| tomlkit reformats unaffected parts | In-place item mutation only; golden tests assert untouched sections/comments survive; never `parse(dumps())` round-trips for edits. |
| In-memory IDs break after reload | UID = index + content hash, always resolved against the current document; UI never passes tree text, only UIDs. Reload/refresh after every mutation. |
| Tk from worker threads (existing bug) | All Tk access through `UiDispatcher` queue; GIF frames built in the main thread; tray callbacks enqueue. |
| kill/restart races | Per-run `run_id` on every event; manager owns state; stop = terminate -> wait -> kill; generational event filtering. |
| Settings migration loses data | Merge over defaults, preserve unknown keys, write migration backup, never overwrite an existing v2 file. |
| Autostart registry damage | Only touch `HKCU\...\Run\FRP_GUI`; quote paths; verify command; errors surfaced. |
| Blocking UI on scanning/network | Bounded scans and HTTP in worker threads with timeouts, results marshalled to main thread. |
| PyInstaller data files | Data lives in `%APPDATA%`, resources resolved via `_MEIPASS`; frozen command built from `sys.executable`. |
