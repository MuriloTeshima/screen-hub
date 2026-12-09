# SPDX-License-Identifier: GPL-3.0-or-later
#
# Preferences shared by every screen (General > Preferences in the window): temperature unit and clock
# format. Screens keep their data in Celsius and 24 h and only convert when they draw.

DEFAULTS = {"fahrenheit": False, "clock_12h": False}
current = dict(DEFAULTS)


def configure(values):
    """Called by the engine when the settings are loaded or applied."""
    for key, default in DEFAULTS.items():
        current[key] = type(default)((values or {}).get(key, default))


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
