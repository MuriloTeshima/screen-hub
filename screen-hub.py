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

# Screen Hub: choose what the smart screen shows (clock, Bitcoin, GitHub, PC monitor, Spotify, Pomodoro...,
# fixed or in rotation) from a window and a tray icon. Settings are saved in hub-config.yaml.
#
# Usage: python screen-hub.py [--tray]   (--tray: start hidden in the tray icon)

import argparse
import os
import signal

from hub import config as hub_config
from hub.engine import Engine
from hub.gui import HubWindow
from hub.screens import SCREENS


def main():
    parser = argparse.ArgumentParser(description="Screen Hub for smart screens")
    parser.add_argument("--tray", action="store_true", help="Start hidden in the tray icon")
    args = parser.parse_args()

    os.chdir(hub_config.MAIN_DIRECTORY)  # the display library uses paths relative to the project folder

    engine = Engine(hub_config.load(SCREENS))
    engine.start()
    window = HubWindow(engine, start_hidden=args.tray)

    # Ctrl+C in the terminal: same clean exit as the "Sair" menu entry
    signal.signal(signal.SIGINT, lambda *a: window.actions.put(window.quit))

    window.run()
    os._exit(0)  # do not wait for library threads (e.g. simulated display web server)


if __name__ == "__main__":
    main()
