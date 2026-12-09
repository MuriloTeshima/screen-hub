# CLAUDE.md

Screen Hub: Python app that shows custom screens (clock + weather, calendar, markets, GitHub, PC monitor, network, Spotify, now playing, Steam, Discord, slideshow, timer,
Pomodoro) on a USB-C smart screen, fixed or in rotation, controlled from a tkinter window and a tray icon.
See `README.md` for usage and the list of screens.

## Architecture

- `screen-hub.py`: entry point. Changes the working directory to `hub.paths.DATA_DIRECTORY` **before**
  importing the rest (the library writes `log.log` and the simulated display captures in the current
  directory).
- `hub/paths.py`: `RESOURCE_DIRECTORY` (bundled `res/`, read-only) and `DATA_DIRECTORY` (config, Spotify
  token, log). From source both are the project folder; in the packaged app the data goes to
  `%APPDATA%\Screen Hub` (or the platform equivalent). `SCREEN_HUB_DATA_DIR` overrides it. No hub/library
  imports in this module.
- `hub/engine.py`: **sole owner of the serial port**. One thread per screen calls `fetch()` while the
  screen is active (fixed, in the rotation or in `takeover()`); a display thread picks the screen, calls
  `render()` and sends it with `DisplayPILImage`. Redraws when `screen.version` or `screen.frame_key()`
  change. Partial updates: `dirty_regions()` compares the new frame with the last one sent (`Engine.sent`)
  and only the changed boxes are sent; a full frame goes out after (re)connecting, when settings are
  applied or when `display.partial_updates` is off.
  `guarded()` wraps the serial display classes so a serial error or a missing port raises `LcdError` instead of
  the library's own reopen-in-place / program exit; the display loop also polls the port, so an unplugged
  display is noticed and started again from scratch (reset, brightness, orientation, full frame).
- `hub/instance.py`: single instance through a loopback TCP port (47821). A second start asks the
  running one to show its window and exits. Tests that start the app twice will hit this.
- `hub/gui.py`: window (navigation list beside the settings: General pages Screens / Display / About, then one page
  per screen built from its `fields`/`actions`; never horizontal tabs, the window size must stay fixed: every page lives in a `ScrollFrame` of the same size,
  `PAGE_HEIGHT` tall, and a taller page scrolls) and tray
  icon (pystray, in another thread: callbacks go to the `self.actions` queue, processed in the Tk `_tick`).
- `hub/update.py`: `UpdateChecker` thread asks the GitHub API for the latest release once a day
  (`check_updates` in the config, About page) and exposes `available` / `url` / `status`, which the window
  polls in `_tick`. It never downloads anything.
- `hub/prefs.py`: temperature unit, clock format and accent color (`prefs.temp()`, `prefs.clock()`, `prefs.hour()`,
  `prefs.accent(default)`); screens keep Celsius / 24 h data and convert only when drawing, and pass their own
  highlight color to `prefs.accent()` (colors with a meaning, such as red / green, are not replaced). `hub/notify.py`: `notify.send()` from any thread, the
  window shows it through the tray icon and the sound uses what the system has. `hub/idle.py` and
  `hub/hotkeys.py` are Windows only (ctypes) and report "unsupported" elsewhere.
- `hub/remote.py`: optional HTTP server on 127.0.0.1 (`remote` in the config, port 47822) for scripts and
  shortcuts. Commands run in the Tk thread through the `self.actions` queue (`HubWindow._remote_command`).
  `allowed()` refuses what a web page could send (Origin, cross-site, foreign Host); keep that check.
- `hub/plugins.py`: imports every `.py` of `DATA_DIRECTORY/screens` at startup (`screen-hub.py` extends `SCREENS`
  before loading the settings) and keeps the load errors for the Preferences page. A failing `render()` of any
  screen is caught by the engine, which shows an error frame instead.
- Rotation: with `skip_empty`, `_pick_screen()` leaves out screens whose `has_content()` is False. Brightness:
  `target_brightness()` (idle PC > night period > setting) is applied by the display loop.
- `hub/config.py`: `hub-config.yaml` (`RENAMED_SCREENS` migrates the ids of renamed screens; `fixed` / `rotate` modes, rotation, display, `screens.<id>` with each
  screen's settings).
- `hub/screens/`: one screen per file, subclass of `Screen` (`base.py`), registered in `SCREENS`
  (`hub/screens/__init__.py`). `nowplaying.py` is the shared layout of the Spotify and system media
  (`media.py`) screens: subclasses only fetch. `media.py` reads the Windows media session through the
  `winrt-*` packages (imported inside `fetch()`, Windows only) and `playerctl` on Linux.
- `hub/screens/forecast.py` reuses the icons and `geocode()` of `clock.py`; with no city of its own it
  follows the clock's city through `clock.shared`.
- `hub/screens/pc.py` has two pages (`page()`, also the `frame_key()`): the overview and disks + top
  processes. Processes are only read while that page can be shown (`ProcessSampler`, every 4 s, ~0.25 s
  each time on Windows), added up per program name, CPU as a share of all cores.
- `hub/screens/network.py` times TCP connections for the latency (no ping subprocess, no admin) and runs
  the speed test in its own thread, started from `fetch()` or the page button; the server refuses downloads
  above ~50 MB per request, so it fetches several smaller files.
- `hub/screens/slideshow.py` reads and scales the files in `fetch()` (every second: it is what advances the
  slides) so `render()` only returns a ready frame; GIF frames are picked by elapsed time in `frame_key()`.
- `hub/screens/calendar.py` reads iCal addresses, which are secrets: its errors are raised as
  `CalendarError` with a message that never contains the address, because `Screen.update()` logs the
  exception text.
- `hub/screens/steam.py` sends the Web API key in the address of every request, so it is a secret like the
  calendar address: `_get()` turns request errors into `SteamError` (message without the address). Friends,
  recent games and achievements are cached for minutes and answer "refused" on private profiles, which is
  not an error (`optional=True`). The session time only counts when the hub saw the game start.
  What it shows is chosen in its page (lists, friends listed, large cover, details, ignored games); only a new
  key or profile throws the cached data away.
- `hub/screens/discord.py` talks to the Discord desktop client through its local RPC pipe (`discord-ipc-N`). Its own
  thread (`discord-rpc`) is the only user of the pipe: it logs in (AUTHORIZE in Discord, code exchanged at
  discord.com with the Client Secret, tokens in `discord-token.json`), follows the voice events and publishes the
  data itself, so `update()` only keeps it alive. Events never send commands (they may arrive while a command waits
  for its answer): they set `resync`. Discord undoes voice settings changed by an app when the pipe closes, hence
  `hold`. Errors have fixed messages (secrets). Tests use a fake pipe and run `_safe_step()` without the thread.
- `library/`: display drivers copied from the turing-smart-screen-python project (mathoudebine). Avoid
  changing them; if needed, keep the original behavior.
- `packaging/`: PyInstaller recipe (`screen-hub.spec`) and Inno Setup script (`screen-hub.iss`) for the
  Windows installer. `make_assets.py` rebuilds the icons (`res/icons/app/`) and `docs/banner.png` from
  the artwork in `res/artwork/`; rerun it after changing the artwork or the screenshots.

## Conventions

- Header `# SPDX-License-Identifier: GPL-3.0-or-later` in every `.py` (project derived from GPL code).
- **Everything in English**: interface and screen texts, comments, names, docs, commit messages.
- Screens draw at any size: use the factor `s = w / 480` (or `min(w/480, h/320)`) to scale.
- The Roboto font has no glyphs such as ▲▼↑↓₿: draw shapes with PIL or use text.
- Network/slow work only inside `fetch()` (background thread), never in `render()`.
- Must work on Windows, macOS and Linux (platform-specific code only when necessary).
- Runtime files go to `DATA_DIRECTORY`, never next to the source (the installed app cannot write there).
- Subprocesses on Windows need `creationflags=subprocess.CREATE_NO_WINDOW` (the packaged app has no
  console, so a console window would flash).
- Never commit `hub-config.yaml`, `spotify-token.json` or `discord-token.json` (local settings and logins; `hub-config.yaml` may also
  hold the GitHub token, the Steam key and the Discord Client Secret typed in the window). `pomodoro-history.json` and `screens/` (plugins) are also local.

## Releases

- The version is `__version__` in `hub/__init__.py`. Pushing a tag `vX.Y.Z` that matches it runs
  `.github/workflows/release.yml`: builds the Windows installer and portable zip, self-tests the packaged
  app (`screen-hub.exe --self-test`) and publishes a GitHub release.
- Only Windows is packaged; macOS and Linux run from source.

## The user's hardware

- Revision **A** display (Turing 3.5"), landscape 480×320. On revision A, brightness above 50% heats the
  display.
- Revision A is slow for full frames (~1 s): screens that redraw every second (Pomodoro, Spotify) are the
  heaviest.
- NVIDIA RTX 3070 Ti GPU (read with `nvidia-smi`). CPU temperature on Windows requires admin, so the hub
  never reads it itself: `hub/screens/pc.py` takes it (and AMD / Intel GPUs) from LibreHardwareMonitor's
  local web server (`data.json`, port 8085) when the user runs it; on Linux it reads psutil and sysfs.
  The AMD / Intel and Linux paths were only tested with sample data.

## How to test

- Use the `SIMU` revision (no hardware). The user's hub may be running and holding the serial port:
  **do not open the real display in tests**.
- To test the window without overwriting the user's settings, replace `hub.config.save` before creating
  the window (e.g. `hc.save = lambda cfg: None`), or run with `SCREEN_HUB_DATA_DIR` pointing at a
  temporary folder containing a `hub-config.yaml` with `revision: SIMU`.
- To check how a screen looks: instantiate the class, `configure({...})`, `update()`, then
  `render(480, 320).save(...)` and open the image.
- One-off test scripts go to a temporary folder, not into the project. Lasting tests go in `tests/` (pytest,
  `python -m pytest`): `conftest.py` points the hub at a temporary data folder before it is imported, and the
  reconnection test replaces `serial.Serial` with a fake. Window (tkinter) behavior is not covered there.
