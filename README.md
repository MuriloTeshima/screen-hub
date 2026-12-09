![Screen Hub](docs/banner.png)

# Screen Hub

![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![Windows, macOS and Linux](https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-555)

Custom screens for USB-C smart screens (Turing Smart Screen, XuanFang, Kipye, WeAct): clock and weather,
7-day forecast, calendar, markets, GitHub, PC monitor, network, Spotify, now playing, Steam, Discord, slideshow, Pomodoro and timer, fixed or in rotation. Controlled from a window with a
live preview and from a system tray icon.

| | | |
|:-:|:-:|:-:|
| ![Clock and weather](docs/screenshots/clock.png) | ![Markets](docs/screenshots/markets.png) | ![GitHub](docs/screenshots/github.png) |
| Clock + weather | Markets | GitHub |
| ![PC monitor](docs/screenshots/pc.png) | ![Spotify](docs/screenshots/spotify.png) | ![Pomodoro](docs/screenshots/pomodoro.png) |
| PC monitor | Spotify | Pomodoro |
| ![Forecast](docs/screenshots/forecast.png) | ![Calendar](docs/screenshots/calendar.png) | ![Network](docs/screenshots/network.png) |
| Forecast | Calendar | Network |
| ![Now playing](docs/screenshots/nowplaying.png) | ![Slideshow](docs/screenshots/slideshow.png) | ![Timer](docs/screenshots/timer.png) |
| Now playing | Slideshow | Timer |
| ![Steam](docs/screenshots/steam.png) | ![Discord](docs/screenshots/discord.png) | |
| Steam | Discord | |

## Features

- Fourteen ready-made screens, drawn for any resolution and orientation.
- Fixed mode (one screen) or rotation, with per-screen time and order. The rotation can skip screens with
  nothing to show (nothing playing, no events, timer stopped).
- Window with a live preview and a side list with one settings page per screen; tray icon for everyday use.
- The Pomodoro takes over the display while it runs and gives it back when it ends.
- Partial updates: only the parts of the image that changed are sent, so timers and progress bars stay
  smooth even on slow displays.
- Automatic reconnection if the display is unplugged.
- Landscape or portrait, each also turned 180° for a display mounted the other way up.
- Lower brightness at night, and backlight off while the PC is idle (Windows).
- Notification and sound when a Pomodoro phase or a timer ends.
- Celsius or Fahrenheit, 24-hour or 12-hour clock, and an accent color shared by the screens.
- Optional global keyboard shortcuts (Windows): next screen, start / pause the Pomodoro and the timer.
- Optional control from scripts, shortcuts or a Stream Deck through a local address (see
  [Local control](#local-control)).
- Your own screens as plugins: drop a Python file in a folder (see [Plugin screens](#plugin-screens)).
- New version notice in the window and the tray menu (checks the latest GitHub release once a day).
- `SIMU` revision to use and develop without hardware.
- Adding a screen takes a single file (see [Create a new screen](#create-a-new-screen)).

## Install

### Windows (installer)

Download `screen-hub-<version>-windows-setup.exe` from the
[latest release](https://github.com/MuriloTeshima/screen-hub/releases/latest) and run it. It installs for
the current user (no administrator rights needed) and can start Screen Hub in the tray when you sign in.
Python is not required.

- The installer is not code-signed, so Windows SmartScreen may warn: choose **More info** > **Run anyway**.
- Prefer no installer? Download `screen-hub-<version>-windows-portable.zip`, extract it and run
  `screen-hub.exe`.
- Settings, the Spotify login and the log live in `%APPDATA%\Screen Hub` and are kept when you update or
  uninstall.

### From source (Windows, macOS, Linux)

Requires Python 3.10 or newer with tkinter (included in the standard Windows and macOS installers; on
Linux it may be the `python3-tk` package).

```bash
git clone https://github.com/MuriloTeshima/screen-hub.git
cd screen-hub
pip install -r requirements.txt
python screen-hub.py          # opens the window
python screen-hub.py --tray   # starts hidden in the tray
```

When running from source, settings are stored in `hub-config.yaml` in the project folder (local, not
versioned).

## Usage

- Closing the window with X only hides it; to exit, use **Quit** in the tray icon menu.
- Only one Screen Hub runs at a time: starting it again brings the running window to the front.
- Changes in the **Screens** page apply immediately; the other pages use the **Apply** button.
- If the image shows glitches on your display, turn off **Send only the parts of the image that changed**
  in the Display page.
- **Display** page: choose a period of the day with a lower brightness, and (Windows) after how many minutes
  without keyboard or mouse the backlight goes off.
- **Preferences** page: temperature unit, clock format, accent color (one of the presets or any color; it
  replaces the highlight color of each screen, while colors with a meaning such as red and green stay),
  global shortcuts, local control and the plugin folder.
- The **About** page shows the version and lets you turn off the daily check for a new version. The check
  only asks GitHub for the latest release; nothing is downloaded or installed automatically.
- Without a display connected, choose the **SIMU** revision in the Display page: the window preview keeps
  working.
- Set the `SCREEN_HUB_DATA_DIR` environment variable to keep settings, login and log in another folder.

## Local control

Turn on **Control from other programs of this computer** in the Preferences page and Screen Hub answers at
`http://127.0.0.1:47822` (the port can be changed). Open an address to run a command, for example from a
script, a desktop shortcut or a Stream Deck "website" button:

| Address | What it does |
|---------|--------------|
| `/status` | What is showing, the screens and the actions of each one (JSON) |
| `/next` | Next screen of the rotation |
| `/screen/<id>` | Show one screen, e.g. `/screen/clock` |
| `/rotate` | Back to the automatic rotation |
| `/action/<id>/<action>` | Press a button of a screen, e.g. `/action/pomodoro/toggle` or `/action/timer/toggle` |
| `/reconnect` | Start the display again |

```sh
curl http://127.0.0.1:47822/action/pomodoro/toggle
```

It is off by default, only listens on this computer and refuses requests made by web pages. Any program
running on your computer can use it while it is on.

## Screens

| Screen          | Data source                    | Refresh                      | Requirements |
|-----------------|--------------------------------|------------------------------|--------------|
| Clock + weather | Open-Meteo (no key)            | 15 min (clock every minute)  | City in the screen's page |
| Forecast        | Open-Meteo (no key)            | 30 min                       | Optional city in the screen's page (empty = the clock's city) |
| Calendar        | iCal (.ics) address            | 5 min (countdown every minute) | Calendar address in the screen's page (Google: *Secret address in iCal format*; Outlook and iCloud also work) |
| Markets         | Binance (crypto) + Yahoo Finance (stocks, currencies, indexes) | 5 s crypto, 60 s the rest | Up to 6 markets picked in the screen's page: presets or any Yahoo Finance symbol (default `BTC-USD`) |
| GitHub          | GitHub API (GraphQL + REST)    | 60 s                         | Classic token (scopes `notifications`, and `repo` for private repos) pasted in the screen's page, or the `GITHUB_TOKEN` variable |
| PC monitor      | psutil, `nvidia-smi`, LibreHardwareMonitor | 2 s              | Two pages, one or both taking turns: the overview, and the disks with the programs that use the most CPU and memory. NVIDIA GPUs are read directly. CPU temperature and AMD / Intel GPUs on Windows need [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) running with its Remote Web Server on; on Linux they come from the kernel (AMD GPUs only) |
| Network         | TCP latency + speed.cloudflare.com | 3 s (speed test: 60 min) | Optional extra host; the speed test uses up to 150 MB each time and can be turned off |
| Spotify         | Spotify Web API                | 3 s                          | App at developer.spotify.com with redirect `http://127.0.0.1:8888/callback` + Client ID in the screen's page |
| Now playing     | System media session           | 2 s                          | Windows: nothing to set up (any player or browser). Linux: `playerctl`. Not available on macOS |
| Steam           | Steam Web API                  | 30 s                         | Web API key from steamcommunity.com/dev/apikey and your SteamID or profile address in the screen's page; games and playtime need *Game details* set to public in your Steam privacy settings. The page also chooses the lists (friends, recent games, both or taking turns), which friends are listed, a large cover while playing, the details of the game (session time, total hours, achievements) and games to ignore |
| Discord         | Discord desktop app (local RPC) | live                        | The voice channel you are in: who is there, who is speaking or muted, and your microphone, with mute / deafen buttons; it can take over the display while you are in a channel. Needs an app of your own at discord.com/developers/applications (redirect `http://127.0.0.1`), its Client ID and Client Secret in the screen's page and one approval inside Discord. Discord only allows this for the owner of the app; not available with Discord in the browser |
| Slideshow       | A folder on your PC            | Seconds per slide (15)       | Images, animated GIFs and `.txt` files as text slides; choose the folder in the screen's page |
| Pomodoro        | local                          | 1 s                          | Takes over the display while running (optional); notification and sound when a phase ends; counts the focus sessions per day |
| Timer           | local                          | 1 s                          | Countdown to a date (or days since it), a timer or a stopwatch; the timer and stopwatch can take over the display while running |

The Spotify login is stored in `spotify-token.json` and the Discord login in `discord-token.json` (local, not versioned). On Windows, a `GITHUB_TOKEN`
saved with `setx` is read even without restarting the terminal. The GitHub token, the Steam key and the Discord Client Secret typed in
the window are saved in `hub-config.yaml`, only on your computer.

## Supported displays (revision)

| Revision        | Models |
|-----------------|--------|
| A               | Turing Smart Screen 3.5" and UsbPCMonitor 3.5"/5" |
| B               | XuanFang 3.5" (rev. B / flagship) |
| C               | Turing Smart Screen 5" |
| D               | Kipye Qiye 3.5" |
| TUR_USB         | Turing 4.6"/5.2"/8"/8.8"/9.2" (on Windows needs `libusb-1.0.dll`) |
| WEACT_A/WEACT_B | WeAct Studio 3.5" / 0.96" |
| SIMU            | Simulated display, to test without hardware |

## Project layout

```text
screen-hub.py        entry point
hub/paths.py         where resources are read and user files are written
hub/config.py        reads/writes hub-config.yaml
hub/instance.py      single-instance guard
hub/update.py        new version notice (latest GitHub release)
hub/prefs.py         temperature unit and clock format shared by the screens
hub/notify.py        notifications and sound
hub/idle.py          time since the last keyboard / mouse input (Windows)
hub/hotkeys.py       global keyboard shortcuts (Windows)
hub/remote.py        local control over HTTP
hub/plugins.py       loads the user's own screens
hub/engine.py        sole owner of the display: fetches data, picks the screen, draws and sends
hub/gui.py           window (tkinter + sv-ttk) and tray icon (pystray)
hub/screens/         one screen per file
library/             display drivers (from the turing-smart-screen-python project)
res/                 fonts, icons and source artwork
packaging/           PyInstaller recipe, Windows installer script and image asset builder
docs/screenshots/    screen captures used in this README
docs/examples/       example of a plugin screen
tests/               automated tests (pytest)
```

- One thread per screen fetches its data (`fetch()`) only while the screen is in use.
- A display thread picks the screen (fixed/rotation), draws it (`render()`) and sends it to the display.
- If the display is unplugged, the hub tries to reconnect every 5 s.

## Create a new screen

1. Create `hub/screens/my_screen.py` with a subclass of `Screen` (see `hub/screens/base.py`):
   - `id`, `name`, `refresh_s`
   - `fetch()`: gets the data and returns it (raise an exception on failure)
   - `render(width, height)`: draws `self.data` into a PIL image of the requested size
   - optional: `led_color()`, `describe_error()`, `frame_key()` (redraw without new data, e.g. a clock),
     `takeover()` (take over the display, e.g. a running timer), `has_content()` (False when there is
     nothing to show, so the rotation can skip it)
   - settings: `fields = [Field(...)]` become fields in a page of the window (saved in `hub-config.yaml`);
     kinds: `str`, `secret`, `int`, `bool`, `choice` (a selector, optionally with a custom value), `folder`,
     `datetime` and `duration`; `when=` shows a field only for some values of another one
   - actions: `actions = [(id, label)]` become buttons in the page and a tray submenu (`run_action()`)
2. Add the class to the `SCREENS` list in `hub/screens/__init__.py`.

Use `hub.prefs.temp()` and `hub.prefs.clock()` to show temperatures and times in the user's units, and
`hub.notify.send()` to show a notification.

## Plugin screens

You can add screens without changing Screen Hub, including to the installed app:

1. Open **Preferences > Open the plugin folder** (the `screens` folder next to the settings).
2. Put a Python file there with a `Screen` subclass:
   [docs/examples/hello_screen.py](docs/examples/hello_screen.py) is a commented starting point.
3. Restart Screen Hub. The screen appears in the list with its own settings page; a file that fails to load
   is listed in the Preferences page with the reason.

A plugin is ordinary Python code that runs with the same rights as Screen Hub: only use files you trust.
In the installed app a plugin can use what the app ships with (Pillow, requests, psutil and the `hub`
package), not other packages.

## Contributing

Ideas, bug reports and new screens are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md), which also covers
building the installer and publishing a release.

## Credits and license

The display drivers in `library/` come from
[turing-smart-screen-python](https://github.com/mathoudebine/turing-smart-screen-python) by Matthieu Houdebine
and contributors. License GPL-3.0-or-later (see `LICENSE`). Fonts: Roboto (Apache 2.0) and JetBrains Mono
(OFL 1.1). Icon and banner: original artwork for this project (`res/artwork/`).
