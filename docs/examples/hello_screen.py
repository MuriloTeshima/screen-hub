# SPDX-License-Identifier: GPL-3.0-or-later
#
# Example of a plugin screen. Copy this file to the plugin folder (Preferences > Open the plugin folder),
# restart Screen Hub and the "Hello" screen shows up in the list, with its own settings page.

from datetime import datetime

from PIL import Image, ImageDraw

from hub.screens.base import Screen, Field, font, fit_font, FONT_BOLD, FONT_REGULAR


class HelloScreen(Screen):
    id = "hello"  # unique: it is the key of the screen in the settings file
    name = "Hello"
    refresh_s = 60  # seconds between two fetch() calls while the screen is shown
    fields = [Field("text", "Text", "str", "Hello, world"),
              Field("show_date", "Show the date", "bool", True)]

    def fetch(self):
        # Slow work (network, files) goes here: it runs in a background thread.
        # What it returns is kept in self.data; raise an exception when it fails.
        return {"fetched": datetime.now()}

    def frame_key(self):
        return datetime.now().strftime("%Y-%m-%d")  # redraw when the day changes, even without new data

    def render(self, width, height):
        s = min(width / 480, height / 320)  # scale: the same code draws at any size
        img = Image.new("RGB", (width, height), (16, 20, 34))
        d = ImageDraw.Draw(img)
        text = self.settings["text"] or "Hello"
        d.text((width // 2, height // 2), text, font=fit_font(d, text, FONT_BOLD, int(48 * s), width - int(40 * s)),
               fill=(240, 244, 250), anchor="mm")
        if self.settings["show_date"]:
            d.text((width // 2, height - int(30 * s)), f"{datetime.now():%Y-%m-%d}", font=font(FONT_REGULAR, int(16 * s)),
                   fill=(130, 140, 160), anchor="mm")
        return img
