# SPDX-License-Identifier: GPL-3.0-or-later

import time
from datetime import datetime

import pytest
import serial
from PIL import Image, ImageDraw

from hub import config, engine as eng
from hub.screens import SCREENS


def frame(color=(0, 0, 0)):
    return Image.new("RGB", (480, 320), color)


# ------------------------------------------------------------ partial updates
def test_dirty_regions_nothing_or_everything():
    assert eng.dirty_regions(None, frame()) is None  # nothing sent yet: full frame
    assert eng.dirty_regions(Image.new("RGB", (320, 480)), frame()) is None  # the size changed
    assert eng.dirty_regions(frame(), frame()) == []
    assert eng.dirty_regions(frame(), frame((1, 1, 1))) == []  # invisible in the 16-bit colors of the display
    assert eng.dirty_regions(frame(), frame((255, 255, 255))) is None  # most of it changed


def test_dirty_regions_boxes():
    new = frame()
    d = ImageDraw.Draw(new)
    d.rectangle((10, 20, 29, 39), fill=(255, 0, 0))
    d.rectangle((400, 250, 419, 259), fill=(0, 255, 0))
    assert eng.dirty_regions(frame(), new) == [(10, 20, 30, 40), (400, 250, 420, 260)]
    d.rectangle((35, 20, 44, 39), fill=(255, 0, 0))  # 5 px away from the first one: joined
    assert eng.dirty_regions(frame(), new)[0] == (10, 20, 45, 40)


def test_dirty_regions_many_small_changes_become_one_box():
    new = frame()
    d = ImageDraw.Draw(new)
    for i in range(eng.MAX_REGIONS + 2):
        d.point((i * 40, i * 30), fill=(255, 255, 255))
    boxes = eng.dirty_regions(frame(), new)
    assert boxes is None or len(boxes) == 1


# ------------------------------------------------------------ orientation
def test_orientations():
    display = {"width": 320, "height": 480}
    assert set(eng.ORIENTATIONS) == set(config.ORIENTATIONS)
    for name in config.ORIENTATIONS:
        size = eng.frame_size(dict(display, orientation=name))
        assert size == ((320, 480) if name.startswith("portrait") else (480, 320))
    assert eng.ORIENTATIONS["landscape_flipped"] != eng.ORIENTATIONS["landscape"]
    assert eng.ORIENTATIONS["portrait_flipped"] != eng.ORIENTATIONS["portrait"]


def test_flipped_orientation_reaches_the_display(monkeypatch):
    from library.lcd.lcd_comm import Orientation
    from library.lcd.lcd_simulated import LcdSimulated
    seen = []
    monkeypatch.setattr(LcdSimulated, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(LcdSimulated, "__del__", lambda self: None, raising=False)
    for method in ("Reset", "InitializeComm"):
        monkeypatch.setattr(LcdSimulated, method, lambda self: None)
    monkeypatch.setattr(LcdSimulated, "SetBrightness", lambda self, level: None)
    monkeypatch.setattr(LcdSimulated, "SetOrientation", lambda self, orientation: seen.append(orientation))
    for name in ("landscape", "landscape_flipped", "portrait", "portrait_flipped", "nonsense"):
        eng.open_lcd({"revision": "SIMU", "com_port": "AUTO", "width": 320, "height": 480, "brightness": 20,
                      "orientation": name})
    assert seen == [Orientation.LANDSCAPE, Orientation.REVERSE_LANDSCAPE, Orientation.PORTRAIT,
                    Orientation.REVERSE_PORTRAIT, Orientation.LANDSCAPE]


# ------------------------------------------------------------ brightness
def test_night_period():
    night = {"enabled": True, "start": "22:00", "end": "07:00", "brightness": 5}
    at = lambda h, m=0: datetime(2026, 1, 1, h, m)  # noqa: E731
    assert eng.night_now(night, at(23)) and eng.night_now(night, at(6, 59)) and eng.night_now(night, at(22))
    assert not eng.night_now(night, at(7)) and not eng.night_now(night, at(12))
    assert not eng.night_now(dict(night, enabled=False), at(23))
    day = dict(night, start="09:00", end="17:00")
    assert eng.night_now(day, at(12)) and not eng.night_now(day, at(18))


def test_target_brightness():
    cfg = {"display": {"brightness": 40}, "night": {"enabled": True, "start": "22:00", "end": "07:00", "brightness": 5},
           "idle_off_minutes": 10}
    noon, night = datetime(2026, 1, 1, 12), datetime(2026, 1, 1, 23)
    assert eng.target_brightness(cfg, idle=0, now=noon) == 40
    assert eng.target_brightness(cfg, idle=0, now=night) == 5
    assert eng.target_brightness(cfg, idle=600, now=noon) == 0
    assert eng.target_brightness(cfg, idle=None, now=noon) == 40  # the system cannot tell
    assert eng.target_brightness(dict(cfg, idle_off_minutes=0), idle=9999, now=noon) == 40


# ------------------------------------------------------------ rotation
@pytest.fixture
def engine():
    cfg = config.load(SCREENS)
    cfg["mode"] = "rotate"
    for entry in cfg["rotation"]:
        entry["enabled"] = entry["screen"] in ("clock", "media", "pomodoro", "pc")
    return eng.Engine(cfg)  # not started: no thread, no display


def test_rotation_order(engine):
    cfg = engine.get_config()
    shown = []
    for _ in range(5):
        sid = engine._pick_screen(cfg)
        shown.append(sid)
        engine.current = sid
        engine.switch_at = 0.0
    assert shown == ["clock", "pc", "media", "pomodoro", "clock"]


def test_rotation_skips_screens_with_nothing_to_show(engine):
    cfg = dict(engine.get_config(), skip_empty=True)
    engine.screens["media"].data = {"item": None}  # nothing playing; the Pomodoro is not running
    shown = []
    for _ in range(4):
        sid = engine._pick_screen(cfg)
        shown.append(sid)
        engine.current = sid
        engine.switch_at = 0.0
    assert shown == ["clock", "pc", "clock", "pc"]
    engine.screens["media"].data = {"item": {"title": "Song"}}
    assert engine._pick_screen(cfg) == "media"  # back as soon as something plays


def test_rotation_leaves_a_screen_that_became_empty(engine):
    cfg = dict(engine.get_config(), skip_empty=True)
    engine.screens["media"].data = {"item": {"title": "Song"}}
    engine.current, engine.switch_at = "media", time.monotonic() + 100
    assert engine._pick_screen(cfg) == "media"
    engine.screens["media"].data = {"item": None}
    assert engine._pick_screen(cfg) == "clock"  # next one that has something, without waiting for the timer


def test_rotation_with_everything_empty_still_shows_something(engine):
    cfg = dict(engine.get_config(), skip_empty=True)
    for entry in cfg["rotation"]:
        entry["enabled"] = entry["screen"] in ("media", "pomodoro")
    assert engine._pick_screen(cfg) == "media"


def test_fixed_mode_ignores_skip(engine):
    cfg = dict(engine.get_config(), mode="fixed", fixed_screen="pomodoro", skip_empty=True)
    assert engine._pick_screen(cfg) == "pomodoro"


def test_error_frame():
    assert eng.error_frame((320, 480), "Broken", "This screen failed to draw").size == (320, 480)


# ------------------------------------------------------------ reconnection (fake serial port)
class FakeSerial:
    state = {"plugged": True, "bytes": 0, "block": False, "opens": 0}

    def __init__(self, port, baud, timeout=None, rtscts=False, write_timeout=None):
        assert port == "COMFAKE"
        if not self.state["plugged"]:
            raise serial.SerialException("could not open port")
        self.state["opens"] += 1
        self.write_timeout = write_timeout
        self.is_open = True

    def _check(self):
        if not self.state["plugged"] or not self.is_open:
            raise serial.SerialException("device gone")

    def write(self, data):
        self._check()
        if self.state["block"]:
            assert self.write_timeout, "a blocked write would hang forever"
            raise serial.SerialTimeoutException("Write timeout")
        self.state["bytes"] += len(data)
        return len(data)

    def read(self, size):
        self._check()
        return bytes([1] * size)

    def readall(self):
        self._check()
        return b""

    def reset_input_buffer(self):
        pass

    def flush(self):
        pass

    @property
    def in_waiting(self):
        self._check()
        return 0

    def close(self):
        self.is_open = False


def wait_for(condition, seconds, what):
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError(f"timeout waiting for: {what}")


def test_display_reconnects_after_being_unplugged(monkeypatch):
    import library.lcd.lcd_comm_rev_a as rev_a
    state = FakeSerial.state
    state.update(plugged=True, bytes=0, block=False, opens=0)
    monkeypatch.setattr(serial, "Serial", FakeSerial)
    monkeypatch.setattr(rev_a.LcdCommRevA, "auto_detect_com_port", staticmethod(lambda: "COMFAKE" if state["plugged"] else None))
    real_sleep = time.sleep

    class FastTime:  # the 5 s the driver waits after the reset command
        def __getattr__(self, name):
            return getattr(time, name)

        @staticmethod
        def sleep(seconds):
            real_sleep(min(seconds, 0.05))

    monkeypatch.setattr(rev_a, "time", FastTime())
    monkeypatch.setattr(eng, "SERIAL_OPEN_RETRY_DELAY", 0.05)
    monkeypatch.setattr(eng, "LCD_RETRY_S", 0.3)

    cfg = config.load(SCREENS)
    cfg["display"].update({"revision": "A", "com_port": "AUTO", "width": 320, "height": 480})
    cfg["mode"], cfg["fixed_screen"] = "fixed", "pomodoro"
    engine = eng.Engine(cfg)
    engine.start()
    full_frame = 320 * 480 * 2
    try:
        wait_for(lambda: engine.lcd is not None and state["bytes"] >= full_frame, 15, "first frame")
        assert engine.lcd.hub_started and engine.lcd_error is None

        state["plugged"] = False  # unplugged while nothing is being sent
        wait_for(lambda: engine.lcd is None and engine.lcd_error, 5, "loss noticed")
        wait_for(lambda: engine.lcd_error == eng.NOT_FOUND, 5, "not found while unplugged")
        assert engine.display_thread.is_alive()

        state["plugged"], state["bytes"] = True, 0
        wait_for(lambda: engine.lcd is not None and state["bytes"] >= full_frame, 15, "reconnected by itself")
        assert engine.lcd_error is None

        old, state["bytes"] = engine.lcd, 0  # the Reconnect button
        engine.reconnect()
        wait_for(lambda: engine.lcd not in (None, old) and state["bytes"] >= full_frame, 15, "manual reconnect")

        state["block"] = True  # a display that stops answering must not hang the thread
        engine.run_action("pomodoro", "toggle")
        wait_for(lambda: engine.lcd is None and engine.lcd_error, 5, "blocked write noticed")
        state["block"], state["bytes"] = False, 0
        wait_for(lambda: engine.lcd is not None and state["bytes"] >= full_frame, 15, "recovered")
    finally:
        engine.screens["pomodoro"].run_action("reset")
        engine.stop()


def test_render_failure_does_not_stop_the_display(monkeypatch):
    cfg = config.load(SCREENS)
    cfg["display"]["revision"] = "SIMU"
    cfg["mode"], cfg["fixed_screen"] = "fixed", "clock"
    monkeypatch.setattr(eng, "open_lcd", lambda display: (_ for _ in ()).throw(eng.LcdError("no display in tests")))
    engine = eng.Engine(cfg)
    monkeypatch.setattr(engine.screens["clock"], "render", lambda w, h: 1 / 0)
    engine.start()
    try:
        wait_for(lambda: engine.preview is not None, 5, "a frame")
        assert engine.display_thread.is_alive() and "clock" in engine.failed_render
        assert engine.preview.size == (480, 320)
    finally:
        engine.stop()
