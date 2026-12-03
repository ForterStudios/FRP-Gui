# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build spec for FRP-Gui 1.4.

Build with:
    pyinstaller FRPGui.spec --noconfirm

One-file layout, no console window, icon bundled and resolved at runtime via
``sys._MEIPASS``. Settings/logs stay in %APPDATA%/FRP-Gui, never next to the exe.
"""

from PyInstaller.utils.hooks import collect_submodules

block_cipher = None

hiddenimports = ["tomlkit"] + collect_submodules("pystray") + collect_submodules("PIL")

a = Analysis(
    ["FRPGui.py"],
    pathex=[],
    binaries=[],
    datas=[("frp_gui_icon.ico", ".")],
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["pytest", "pyflakes", "_pytest"],
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="FRPGui",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    icon="frp_gui_icon.ico",
)
