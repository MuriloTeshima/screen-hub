#!/usr/bin/env python
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Screen Hub - custom screens for USB-C smart displays (Turing Smart Screen, XuanFang, ...)
# Display drivers (library/) come from turing-smart-screen-python by Matthieu Houdebine (mathoudebine):
# https://github.com/mathoudebine/turing-smart-screen-python/
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

# Screen Hub: choose what the smart screen shows (clock, markets, GitHub, PC monitor, Spotify, Pomodoro...,
# fixed or in rotation) from a window and a tray icon. Settings are saved in hub-config.yaml.
#
# Usage: python screen-hub.py [--tray]   (--tray: start hidden in the tray icon)

import argparse
import os
import platform
import signal
import sys

from hub import __version__, paths

# The packaged app has no console: give argparse and logging somewhere to write
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

# Work in the data folder before importing the rest: the display library writes log.log and the simulated
# display captures in the current directory
paths.DATA_DIRECTORY.mkdir(parents=True, exist_ok=True)
os.chdir(paths.DATA_DIRECTORY)

from hub import config as hub_config, instance  # noqa: E402
from hub.engine import Engine  # noqa: E402
from hub.gui import HubWindow, ICON_PATH  # noqa: E402
from hub.plugins import load_plugins  # noqa: E402
from hub.screens import SCREENS  # noqa: E402
from hub.update import UpdateChecker  # noqa: E402


def self_test() -> int:
    """Check that every screen draws with the bundled resources (used to validate packaged builds)."""
    if not ICON_PATH.exists():
        return 1
    for cls in SCREENS:
        screen = cls()
        screen.configure({})
        for size in ((480, 320), (320, 480)):
            if screen.render(*size).size != size:
                return 1
    # Libraries that are only imported when a screen fetches its data
    from datetime import datetime
    from hub.screens.calendar import parse_events
    sample = "\n".join((
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//screen-hub//self-test//EN", "BEGIN:VEVENT", "UID:1",
        "DTSTART;TZID=America/Sao_Paulo:20260105T090000", "DTEND;TZID=America/Sao_Paulo:20260105T093000",
        "RRULE:FREQ=DAILY;COUNT=3", "SUMMARY:Self-test", "END:VEVENT", "END:VCALENDAR", "")).encode()
    if len(parse_events(sample, datetime(2026, 1, 1), datetime(2026, 2, 1))) != 3:
        return 1
    if platform.system() == "Windows":
        import winrt.windows.media.control  # noqa: F401
        import winrt.windows.storage.streams  # noqa: F401
    return 0


def main():
    parser = argparse.ArgumentParser(description="Screen Hub for smart screens")
    parser.add_argument("--tray", action="store_true", help="Start hidden in the tray icon")
    parser.add_argument("--version", action="version", version=f"Screen Hub {__version__}")
    parser.add_argument("--self-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.self_test:
        sys.exit(self_test())

    # Only one hub can own the display: a second start just brings the running window to the front
    # (or does nothing when started hidden, e.g. at sign-in)
    running = {}

    def show_window():
        window = running.get("window")
        if window is not None:
            window.actions.put(window.show)

    if not instance.acquire(show_window, show_existing=not args.tray):
        sys.exit(0)

    SCREENS.extend(load_plugins([cls.id for cls in SCREENS]))  # before the settings: plugins have settings too
    cfg = hub_config.load(SCREENS)
    engine = Engine(cfg)
    engine.start()
    updates = UpdateChecker(enabled=cfg["check_updates"])
    updates.start()
    window = HubWindow(engine, start_hidden=args.tray, updates=updates)
    running["window"] = window

    # Ctrl+C in the terminal: same clean exit as the "Sair" menu entry
    signal.signal(signal.SIGINT, lambda *a: window.actions.put(window.quit))

    window.run()
    os._exit(0)  # do not wait for library threads (e.g. simulated display web server)


if __name__ == "__main__":
    main()
