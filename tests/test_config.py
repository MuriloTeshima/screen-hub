# SPDX-License-Identifier: GPL-3.0-or-later

from datetime import datetime

import yaml

from hub import config, prefs
from hub.screens import SCREENS
from hub.update import is_newer, parse_version


def write(data_dir, content):
    (data_dir / "hub-config.yaml").write_text(yaml.safe_dump(content), encoding="utf8")


def test_defaults_cover_every_screen(data_dir):
    write(data_dir, {"display": {"revision": "SIMU"}})
    cfg = config.load(SCREENS)
    assert [r["screen"] for r in cfg["rotation"]] == [cls.id for cls in SCREENS]
    assert cfg["prefs"] == prefs.DEFAULTS and cfg["skip_empty"] is False and cfg["hotkeys"] is False
    assert cfg["night"] == config.DEFAULT_NIGHT and cfg["idle_off_minutes"] == 0
    for cls in SCREENS:
        if cls.fields:
            assert cfg["screens"][cls.id] == {f.key: f.default for f in cls.fields}


def test_renamed_screen_keeps_its_settings(data_dir):
    write(data_dir, {"display": {"revision": "SIMU"}, "mode": "fixed", "fixed_screen": "bitcoin",
                     "rotation": [{"screen": "bitcoin", "enabled": True, "seconds": 45}],
                     "screens": {"bitcoin": {"symbol_1": "ETH-USD"}}})
    cfg = config.load(SCREENS)
    assert cfg["fixed_screen"] == "markets"
    assert cfg["rotation"][0] == {"screen": "markets", "enabled": True, "seconds": 45}
    assert cfg["screens"]["markets"]["symbol_1"] == "ETH-USD"


def test_saved_values_are_sanitized(data_dir):
    write(data_dir, {"display": {"revision": "SIMU", "orientation": "sideways"}, "prefs": {"fahrenheit": 1, "unknown": True},
                     "night": {"enabled": True, "start": "23:30", "end": "nonsense", "brightness": 400},
                     "idle_off_minutes": -5, "screens": {"ghost": {"x": 1}, "timer": {"mode": "timer", "old": 1}}})
    cfg = config.load(SCREENS)
    assert cfg["prefs"] == {"fahrenheit": True, "clock_12h": False, "accent": ""}
    assert cfg["remote"] == config.DEFAULT_REMOTE
    assert cfg["night"] == {"enabled": True, "start": "23:30", "end": "07:00", "brightness": 100}
    assert cfg["idle_off_minutes"] == 0
    assert "ghost" not in cfg["screens"] and "old" not in cfg["screens"]["timer"]
    assert cfg["display"]["orientation"] == "landscape"
    assert cfg["screens"]["timer"]["mode"] == "timer"


def test_broken_file_falls_back_to_defaults(data_dir):
    (data_dir / "hub-config.yaml").write_text("display: [not, a, mapping", encoding="utf8")
    assert config.load(SCREENS)["mode"] == "rotate"
    write(data_dir, {"display": {"revision": "SIMU"}})


def test_parse_clock():
    assert config.parse_clock("07:05", None) == (7, 5)
    assert config.parse_clock("24:00", (1, 2)) == (1, 2)
    assert config.parse_clock("soon", (1, 2)) == (1, 2)
    assert config.parse_clock(None, (1, 2)) == (1, 2)


def test_versions():
    assert parse_version("v1.2.3") == (1, 2, 3) and parse_version("latest") is None
    assert is_newer("v0.10.0", "0.9.0") and not is_newer("0.9.0", "0.10.0") and not is_newer("0.9.0", "0.9.0")
    assert not is_newer("nonsense", "0.9.0")


def test_prefs_formatting():
    when = datetime(2026, 1, 2, 20, 5, 9)
    assert prefs.temp(21.4) == "21°" and prefs.temp(21.4, unit=True) == "21°C"
    assert prefs.clock(when) == "20:05" and prefs.clock(when, seconds=True) == "20:05:09" and prefs.hour(21) == "21h"
    prefs.configure({"fahrenheit": True, "clock_12h": True})
    assert prefs.temp(100, unit=True) == "212°F" and prefs.temp(0) == "32°"
    assert prefs.clock(when) == "8:05 PM" and prefs.clock(when, seconds=True) == "8:05:09 PM"
    assert prefs.clock(datetime(2026, 1, 2, 0, 30)) == "12:30 AM" and prefs.clock(datetime(2026, 1, 2, 12, 0)) == "12:00 PM"
    assert prefs.hour(0) == "12AM" and prefs.hour(13) == "1PM"


def test_accent_color(data_dir):
    assert prefs.parse_color("#58A6ff") == (88, 166, 255) == prefs.parse_color(" 58a6ff ")
    assert prefs.parse_color("blue") is None and prefs.parse_color("#12345") is None and prefs.parse_color(None) is None
    prefs.configure({})
    assert prefs.accent((1, 2, 3)) == (1, 2, 3)  # no accent chosen: the color of the screen
    prefs.configure({"accent": "F06EB4"})
    assert prefs.current["accent"] == "#f06eb4" and prefs.accent((1, 2, 3)) == (240, 110, 180)
    prefs.configure({"accent": "not a color"})
    assert prefs.current["accent"] == "" and prefs.accent((1, 2, 3)) == (1, 2, 3)
    assert all(prefs.parse_color(value) for _, value in prefs.ACCENTS)

    write(data_dir, {"prefs": {"accent": "#AA78FA", "clock_12h": 1}, "remote": {"enabled": 1, "port": 80}})
    cfg = config.load(SCREENS)
    assert cfg["prefs"] == {"fahrenheit": False, "clock_12h": True, "accent": "#aa78fa"}
    assert cfg["remote"] == {"enabled": True, "port": config.DEFAULT_REMOTE["port"]}  # system ports are refused
    write(data_dir, {"remote": {"enabled": False, "port": 50123}})
    assert config.load(SCREENS)["remote"] == {"enabled": False, "port": 50123}
