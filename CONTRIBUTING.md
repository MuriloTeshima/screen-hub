# Contributing to Screen Hub

Thanks for your interest! This guide covers how to run the project, test without hardware, build the
installer and what is expected from a contribution.

## Setup

```bash
git clone https://github.com/MuriloTeshima/screen-hub.git
cd screen-hub
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python screen-hub.py
```

## Testing without the display

- In the **Display** page, choose the **SIMU** revision: the window preview shows what would be sent.
- To check how a single screen looks:

  ```python
  from hub.screens.clock import ClockScreen

  screen = ClockScreen()
  screen.configure({"city": "São Paulo"})
  screen.update()                      # calls fetch()
  screen.render(480, 320).save("clock.png")
  ```

- Also test portrait (`render(320, 480)`) and a larger size (`render(800, 480)`).
- `python screen-hub.py --self-test` renders every screen without data and exits with 0 on success.
- Automated tests: `pip install -r requirements-dev.txt`, then `python -m pytest`. They use a temporary
  data folder and a fake serial port, so they never touch your settings or a real display. Add tests for
  what you change; CI runs them on Windows and Linux.

## Creating a new screen

The steps are in the [README](README.md#create-a-new-screen). In short: a `Screen` subclass in
`hub/screens/`, registered in `SCREENS`.

## Conventions

- Header `# SPDX-License-Identifier: GPL-3.0-or-later` in every `.py` file.
- Everything in English: interface and screen texts, comments, names, docs and commit messages.
- Screens draw at any size: scale with `s = w / 480` (or `min(w / 480, h / 320)`).
- The Roboto font has no glyphs for arrows or currency symbols: draw shapes with PIL or use text.
- Network and any slow work only in `fetch()` (background thread), never in `render()`.
- The code must work on Windows, macOS and Linux.
- Files written at runtime go to `hub.paths.DATA_DIRECTORY`; bundled files are read from
  `hub.paths.RESOURCE_DIRECTORY`. Never write next to the source files: the installed app cannot.
- Avoid changing `library/` (drivers copied from turing-smart-screen-python); if you must, keep the
  original behavior.
- Never commit `hub-config.yaml`, `spotify-token.json`, `discord-token.json`, tokens or keys.

## Pull requests

1. Create a branch from `main`.
2. Keep commits small, with an imperative message (e.g. `Add weather forecast screen`).
3. For visual changes, attach a capture of the screen (`render(480, 320).save(...)`).
4. Check that CI passes.

## Building the Windows app and installer

```powershell
pip install pyinstaller
pyinstaller --noconfirm packaging/screen-hub.spec     # -> dist\screen-hub\screen-hub.exe
ISCC /DAppVersion=0.15.0 packaging\screen-hub.iss      # -> dist\screen-hub-0.15.0-windows-setup.exe
```

The second step needs [Inno Setup 6](https://jrsoftware.org/isinfo.php). To try a build without touching
your real settings, point `SCREEN_HUB_DATA_DIR` at an empty folder before starting it.

## Publishing a release

1. Update `__version__` in `hub/__init__.py` and commit.
2. Tag and push: `git tag v0.16.0 && git push origin main v0.16.0`.

The **Release** workflow builds the installer and the portable zip, self-tests the packaged app and
publishes them as a GitHub release with generated notes. The tag must match `__version__`. Running the
workflow manually (without a tag) only uploads the files as workflow artifacts.

## Bugs and ideas

Open an [issue](https://github.com/MuriloTeshima/screen-hub/issues) using one of the templates. For bugs,
include the operating system, the display revision and the relevant part of `log.log`.

## License

By contributing, you agree to license your code under GPL-3.0-or-later, the same as the project.
