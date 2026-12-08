# -*- mode: python ; coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
#
# PyInstaller recipe for the packaged app. From the project root:
#   pip install pyinstaller
#   pyinstaller --noconfirm packaging/screen-hub.spec
# Result: dist/screen-hub/ (folder with screen-hub.exe on Windows), used by the installer script.

import sys
from pathlib import Path

from PIL import Image
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
PNG_ICON = ROOT / "res" / "icons" / "app" / "64.png"

icon = str(PNG_ICON)
if sys.platform == "win32":
    # Windows needs a .ico (also used by the installer): generate it from the PNG
    ico = ROOT / "build" / "icon.ico"
    ico.parent.mkdir(exist_ok=True)
    Image.open(PNG_ICON).save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64)])
    icon = str(ico)

a = Analysis(
    [str(ROOT / "screen-hub.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "res"), "res"), (str(ROOT / "LICENSE"), ".")] + collect_data_files("sv_ttk"),
    # pystray picks its backend at runtime
    hiddenimports=collect_submodules("pystray"),
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name="screen-hub",
    console=False,
    icon=icon,
)
coll = COLLECT(exe, a.binaries, a.datas, name="screen-hub")
