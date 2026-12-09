# SPDX-License-Identifier: GPL-3.0-or-later
#
# Base class for Screen Hub screens: a screen fetches its data in the background (fetch) and draws itself
# into a PIL image of any size (render). To add a new screen, subclass Screen and register it in __init__.py.

from dataclasses import dataclass
from datetime import datetime
from typing import Any, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from hub.config import MAIN_DIRECTORY
from library.log import logger

FONT_BOLD = str(MAIN_DIRECTORY / "res/fonts/roboto/Roboto-Bold.ttf")
FONT_REGULAR = str(MAIN_DIRECTORY / "res/fonts/roboto/Roboto-Regular.ttf")
FONT_MONO = str(MAIN_DIRECTORY / "res/fonts/jetbrains-mono/JetBrainsMono-Bold.ttf")

_font_cache = {}


def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    key = (path, size)
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(path, max(1, size))
    return _font_cache[key]


def ellipsize(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: float) -> str:
    if draw.textlength(text, font=fnt) <= max_width:
        return text
    while text and draw.textlength(text + "…", font=fnt) > max_width:
        text = text[:-1]
    return text + "…"


def fit_font(draw: ImageDraw.ImageDraw, text: str, path: str, max_size: int, max_width: float):
    size = max_size
    while size > 8 and draw.textlength(text, font=font(path, size)) > max_width:
        size -= 2
    return font(path, size)


@dataclass
class Field:
    """A user setting of a screen, edited in the screen's page of the window."""
    key: str
    label: str
    kind: str = "str"  # str / int / bool / choice / secret (hidden text) / folder / datetime ("YYYY-MM-DD HH:MM") / duration (seconds)
    default: Any = ""
    choices: Optional[List[Tuple[str, str]]] = None  # choice: (value, label shown in the list)
    custom: bool = False  # choice: the user may also type a value that is not in the list
    when: Optional[Tuple[str, Tuple]] = None  # (other field key, its values that show this field in the window)


class Screen:
    id = ""  # unique key used in hub-config.yaml
    name = ""  # name shown in the window / tray menu
    refresh_s = 60  # seconds between two fetch() calls while the screen is active
    rotation_default = True  # enabled in the rotation when first added
    fields: List[Field] = []  # user settings (tab in the window)
    actions: List[Tuple[str, str]] = []  # (action id, label): buttons in the window + tray submenu
    help_text = ""  # help shown in the screen's page

    def __init__(self):
        self.data = None  # last data successfully fetched
        self.error: Optional[str] = None  # short message shown on screen when the last fetch failed
        self.last_ok: Optional[datetime] = None
        self.version = 0  # incremented after each change so the hub knows when to redraw
        self.settings = {f.key: f.default for f in self.fields}

    # ------------------------------------------------------------ to implement
    def fetch(self):
        """Get fresh data (runs in a background thread). Raise an exception on failure."""
        raise NotImplementedError

    def render(self, width: int, height: int) -> Image.Image:
        """Draw the screen with the current data/error."""
        raise NotImplementedError

    # ------------------------------------------------------------ optional
    def led_color(self) -> Optional[Tuple[int, int, int]]:
        """Backplate LED color (supported hardware only), or None to leave it unchanged."""
        return None

    def describe_error(self, e: Exception) -> str:
        return "No connection"

    def frame_key(self):
        """Value that changes when the screen must be redrawn without new data (e.g. the clock minute)."""
        return None

    def takeover(self) -> bool:
        """True to be shown whatever the selected mode (e.g. a running timer)."""
        return False

    def run_action(self, action_id: str):
        """Called when an action button / tray entry is clicked."""
        pass

    def status_line(self) -> str:
        """Short status shown in the screen's page of the window."""
        return ""

    def has_content(self) -> bool:
        """False when the screen has nothing worth showing right now (nothing playing, no events, never
        managed to fetch...): the rotation can skip it."""
        return not (self.data is None and self.error)

    def on_settings_changed(self, old: dict):
        """Called after the settings changed (e.g. to invalidate a cache)."""
        pass

    # ------------------------------------------------------------ used by the engine
    def configure(self, settings: dict):
        new = {f.key: f.default for f in self.fields}
        new.update({k: v for k, v in (settings or {}).items() if k in new})
        if new != self.settings:
            old, self.settings = self.settings, new
            self.on_settings_changed(old)
            self.version += 1

    def update(self):
        try:
            data = self.fetch()
            self.data, self.error, self.last_ok = data, None, datetime.now()
        except Exception as e:
            logger.warning(f"[{self.name}] fetch failed: {e}")
            self.error = self.describe_error(e)
        self.version += 1
