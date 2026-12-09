# SPDX-License-Identifier: GPL-3.0-or-later
#
# Preferences shared by every screen (General > Preferences in the window): temperature unit, clock format
# and accent color. Screens keep their data in Celsius and 24 h and only convert when they draw.

import re

DEFAULTS = {"fahrenheit": False, "clock_12h": False, "accent": ""}  # accent: "#rrggbb", or "" = each screen's own
current = dict(DEFAULTS)
# Accent colors offered in the window: (name, "#rrggbb")
ACCENTS = [("Blue", "#58a6ff"), ("Cyan", "#3cd2dc"), ("Green", "#3fc878"), ("Yellow", "#f0c040"),
           ("Orange", "#fa9a3c"), ("Red", "#f05a50"), ("Pink", "#f06eb4"), ("Purple", "#aa78fa")]


def parse_color(text):
    """(r, g, b) from '#rrggbb' (the '#' is optional), or None."""
    match = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(text or "").strip())
    return tuple(int(match.group(1)[i:i + 2], 16) for i in (0, 2, 4)) if match else None


def clean(values) -> dict:
    """The preferences of a settings file, with the defaults for what is missing or invalid."""
    out = dict(DEFAULTS)
    for key, default in DEFAULTS.items():
        if key in (values or {}):
            out[key] = type(default)(values[key] if values[key] is not None else default)
    color = parse_color(out["accent"])
    out["accent"] = "#%02x%02x%02x" % color if color else ""
    return out


def configure(values):
    """Called by the engine when the settings are loaded or applied."""
    current.update(clean(values))


def accent(default):
    """The highlight color of a screen: the one chosen in the window, else the screen's own."""
    return parse_color(current["accent"]) or default


def degrees(celsius: float) -> float:
    return celsius * 9 / 5 + 32 if current["fahrenheit"] else celsius


def temp(celsius: float, unit: bool = False) -> str:
    """'21°', or '21°C' / '70°F' with the unit."""
    return f"{round(degrees(celsius))}°" + (("F" if current["fahrenheit"] else "C") if unit else "")


def clock(when, seconds: bool = False) -> str:
    """'20:05' or '8:05 PM' (with the seconds on request)."""
    tail = f":{when.second:02d}" if seconds else ""
    if not current["clock_12h"]:
        return f"{when.hour:02d}:{when.minute:02d}{tail}"
    return f"{when.hour % 12 or 12}:{when.minute:02d}{tail} {'AM' if when.hour < 12 else 'PM'}"


def hour(hour_24: int) -> str:
    """Short label of a full hour: '21h' or '9PM'."""
    if not current["clock_12h"]:
        return f"{hour_24:02d}h"
    return f"{hour_24 % 12 or 12}{'AM' if hour_24 < 12 else 'PM'}"
