# SPDX-License-Identifier: GPL-3.0-or-later
#
# Where the app finds its bundled resources and where it writes the user's files.
# Keep this module free of other hub / library imports: screen-hub.py uses it to change the working
# directory before library.log opens log.log there.

import os
import platform
import sys
from pathlib import Path

APP_NAME = "Screen Hub"
FROZEN = bool(getattr(sys, "frozen", False))  # True in the packaged app (PyInstaller)

# Read-only files shipped with the app (res/): project folder, or the bundle folder when packaged
RESOURCE_DIRECTORY = Path(getattr(sys, "_MEIPASS", Path(__file__).parent.parent)).resolve()


def _data_directory() -> Path:
    override = os.environ.get("SCREEN_HUB_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    if not FROZEN:
        return RESOURCE_DIRECTORY  # running from source: keep everything in the project folder
    system = platform.system()
    if system == "Windows":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_NAME
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "screen-hub"


# Files written at runtime: hub-config.yaml, spotify-token.json, discord-token.json, log.log, simulated display captures
DATA_DIRECTORY = _data_directory()
