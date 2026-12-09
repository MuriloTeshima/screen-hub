# SPDX-License-Identifier: GPL-3.0-or-later
#
# Screen Hub engine: the only owner of the display (serial port).
# - one background thread per screen fetches its data while the screen is in use
# - one display thread picks the screen to show (fixed / rotation), renders it and sends it to the display

import copy
import threading
import time
from datetime import datetime

import numpy as np
import serial
from PIL import Image

from hub import prefs
from hub.config import parse_clock
from hub.idle import idle_seconds
from hub.screens import SCREENS
from hub.screens.base import font, FONT_BOLD, FONT_REGULAR
from library.lcd.lcd_comm import Orientation, SERIAL_OPEN_ATTEMPTS, SERIAL_OPEN_RETRY_DELAY
from library.lcd.lcd_comm_rev_a import LcdCommRevA
from library.lcd.lcd_comm_rev_b import LcdCommRevB
from library.lcd.lcd_comm_rev_c import LcdCommRevC
from library.lcd.lcd_comm_rev_d import LcdCommRevD
from library.lcd.lcd_comm_turing_usb import LcdCommTuringUSB
from library.lcd.lcd_comm_weact_a import LcdCommWeActA
from library.lcd.lcd_comm_weact_b import LcdCommWeActB
from library.lcd.lcd_simulated import LcdSimulated
from library.log import logger

LCD_CLASSES = {"A": LcdCommRevA, "B": LcdCommRevB, "C": LcdCommRevC, "D": LcdCommRevD,
               "TUR_USB": LcdCommTuringUSB, "WEACT_A": LcdCommWeActA, "WEACT_B": LcdCommWeActB,
               "SIMU": LcdSimulated}
REVISIONS = list(LCD_CLASSES.keys())

# The "flipped" ones are the same picture turned 180 degrees, for a display mounted the other way up
ORIENTATIONS = {"landscape": Orientation.LANDSCAPE, "portrait": Orientation.PORTRAIT,
                "landscape_flipped": Orientation.REVERSE_LANDSCAPE, "portrait_flipped": Orientation.REVERSE_PORTRAIT}
LCD_RETRY_S = 5  # Delay between two attempts to open the display
WRITE_TIMEOUT_S = 5  # a write that takes longer means the display is gone (it would block forever otherwise)
NOT_FOUND = "Display not found (check the cable or choose the port)"
LOST = "Connection to the display lost"

# Partial updates: only the regions that changed since the last frame are sent to the display
RGB565_MASK = np.array([0xF8, 0xFC, 0xF8], dtype=np.uint8)  # bits the display keeps of each channel
DIRTY_GAP = 12  # unchanged rows/columns tolerated inside one region (px)
MAX_REGIONS = 8  # above this, one box around everything (each region costs a command)
FULL_FRAME_RATIO = 0.6  # changed area above which the whole frame is sent


class LcdError(Exception):
    pass


def guarded(cls):
    """Serial display class that reports a lost connection to the hub.

    On a serial error the library closes and reopens the port by itself and carries on, but a display that
    was unplugged comes back uninitialized and stays dark; and when the port does not come back the library
    exits the whole program. Here both cases raise LcdError, and the engine starts the display again."""

    class Guarded(cls):
        hub_started = False  # True once open_lcd() is done: from then on, the port is never reopened in place

        def openSerial(self):
            if self.hub_started:
                raise LcdError(LOST)
            for _ in range(SERIAL_OPEN_ATTEMPTS):  # the port disappears for a few seconds while the display resets
                port = self.auto_detect_com_port() if self.com_port == "AUTO" else self.com_port
                if port:
                    try:
                        self.lcd_serial = serial.Serial(port, 115200, timeout=1, rtscts=True,
                                                        write_timeout=WRITE_TIMEOUT_S)
                        return
                    except Exception:
                        pass
                time.sleep(SERIAL_OPEN_RETRY_DELAY)
            raise LcdError(NOT_FOUND)

        def _guard(self, call, *args):
            try:
                return call(*args)
            except (serial.SerialException, OSError, AssertionError) as e:
                raise LcdError(LOST) from e

        def serial_write(self, data):
            self._guard(super().serial_write, data)

        def serial_read(self, size):
            return self._guard(super().serial_read, size)

        def serial_readall(self):
            return self._guard(super().serial_readall)

    Guarded.__name__ = cls.__name__
    return Guarded


def night_now(night: dict, now=None) -> bool:
    """True inside the night period, which may cross midnight (22:00 -> 07:00)."""
    if not night.get("enabled"):
        return False
    now = now or datetime.now()
    start, end, minute = parse_clock(night["start"], (22, 0)), parse_clock(night["end"], (7, 0)), (now.hour, now.minute)
    return start <= minute < end if start <= end else minute >= start or minute < end


def target_brightness(cfg: dict, idle=None, now=None) -> int:
    """Brightness the display should have now: off when the PC is idle, dimmed at night, else the setting."""
    minutes = cfg.get("idle_off_minutes") or 0
    if minutes and idle is not None and idle >= minutes * 60:
        return 0
    if night_now(cfg.get("night") or {}, now):
        return int(cfg["night"]["brightness"])
    return int(cfg["display"]["brightness"])


def error_frame(size, name, message):
    """Shown in place of a screen whose render() failed (e.g. a broken plugin)."""
    from PIL import ImageDraw
    img = Image.new("RGB", size, (12, 14, 20))
    d = ImageDraw.Draw(img)
    s = min(size[0] / 480, size[1] / 320)
    d.text((size[0] // 2, size[1] // 2 - int(14 * s)), name, font=font(FONT_BOLD, int(22 * s)), fill=(236, 240, 246),
           anchor="mm")
    d.text((size[0] // 2, size[1] // 2 + int(16 * s)), message, font=font(FONT_REGULAR, int(14 * s)),
           fill=(245, 85, 85), anchor="mm")
    return img


def frame_size(display: dict):
    w, h = int(display["width"]), int(display["height"])
    return (w, h) if str(display["orientation"]).startswith("portrait") else (h, w)


def open_lcd(display: dict):
    rev = display["revision"]
    cls = LCD_CLASSES.get(rev)
    if cls is None:
        raise LcdError(f"Unknown revision: {rev}")
    port = display["com_port"]

    # The library exits the whole program when the port cannot be opened: check it first
    if rev not in ("SIMU", "TUR_USB"):
        real_port = cls.auto_detect_com_port() if port == "AUTO" else port
        if not real_port:
            raise LcdError(NOT_FOUND)
        try:
            serial.Serial(real_port, 115200, timeout=1, rtscts=True).close()
        except Exception:
            raise LcdError(f"Could not open {real_port} (in use by another program?)")
        cls = guarded(cls)

    try:
        if rev == "SIMU":
            lcd = cls(display_width=int(display["width"]), display_height=int(display["height"]))
        else:
            lcd = cls(com_port=port, display_width=int(display["width"]), display_height=int(display["height"]))
        lcd.Reset()
        lcd.InitializeComm()
        lcd.SetBrightness(level=int(display["brightness"]))
        lcd.SetOrientation(
            orientation=ORIENTATIONS.get(display["orientation"], Orientation.LANDSCAPE))
    except LcdError:
        raise
    except BaseException as e:  # the library may raise SystemExit
        raise LcdError(f"Failed to start the display: {e}")
    lcd.hub_started = True
    return lcd


def _runs(flags, gap):
    """(start, end) of each group of True values, joining groups separated by at most `gap` False values."""
    idx = np.flatnonzero(flags)
    if idx.size == 0:
        return []
    cuts = np.flatnonzero(np.diff(idx) > gap)
    starts = np.concatenate(([idx[0]], idx[cuts + 1]))
    ends = np.concatenate((idx[cuts], [idx[-1]]))
    return [(int(a), int(b) + 1) for a, b in zip(starts, ends)]


def dirty_regions(old: Image.Image, new: Image.Image):
    """Boxes (x0, y0, x1, y1) of `new` that look different from `old` on the display.
    [] when nothing changed, None when the whole frame should be sent."""
    if old is None or old.size != new.size:
        return None
    a = np.asarray(old.convert("RGB")) & RGB565_MASK
    b = np.asarray(new.convert("RGB")) & RGB565_MASK
    diff = (a != b).any(axis=2)
    boxes = []
    for y0, y1 in _runs(diff.any(axis=1), DIRTY_GAP):  # horizontal bands, then columns inside each band
        band = diff[y0:y1]
        for x0, x1 in _runs(band.any(axis=0), DIRTY_GAP):
            rows = np.flatnonzero(band[:, x0:x1].any(axis=1))
            boxes.append((x0, y0 + int(rows[0]), x1, y0 + int(rows[-1]) + 1))
    if not boxes:
        return []
    if len(boxes) > MAX_REGIONS:
        boxes = [(min(b[0] for b in boxes), min(b[1] for b in boxes),
                  max(b[2] for b in boxes), max(b[3] for b in boxes))]
    area = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in boxes)
    if area > FULL_FRAME_RATIO * new.size[0] * new.size[1]:
        return None
    return boxes


class Engine:
    def __init__(self, cfg: dict):
        self.cfg = copy.deepcopy(cfg)
        prefs.configure(self.cfg.get("prefs"))
        self.screens = {cls.id: cls() for cls in SCREENS}
        for sid, screen in self.screens.items():
            screen.configure(self.cfg["screens"].get(sid, {}))
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.wake = threading.Event()  # wakes the display thread
        self.screen_wake = {sid: threading.Event() for sid in self.screens}  # wakes a fetch thread

        self.lcd = None
        self.lcd_error = None
        self.next_lcd_try = 0.0
        self.reopen = False
        self.led = None
        self.sent = None  # last frame the display received (None = send a full frame)
        self.brightness = None  # brightness the display has now (None = as set when it was opened)
        self.failed_render = {}  # {screen id: screen.version whose render() failed}

        self.current = None  # screen currently displayed
        self.shown_version = None
        self.shown_key = None
        self.force_redraw = True
        self.switch_at = None  # rotation: time of the next switch (None = restart timer)
        self.preview = None  # last rendered image (shown in the window)
        self.display_thread = None

    # ------------------------------------------------------------ public API (thread-safe)
    def start(self):
        for sid in self.screens:
            threading.Thread(target=self._fetch_loop, args=(sid,), daemon=True, name=f"fetch-{sid}").start()
        self.display_thread = threading.Thread(target=self._display_loop, daemon=True, name="display")
        self.display_thread.start()

    def get_config(self) -> dict:
        with self.lock:
            return copy.deepcopy(self.cfg)

    def apply(self, cfg: dict):
        with self.lock:
            if cfg["display"] != self.cfg["display"]:
                self.reopen = True
            self.cfg = copy.deepcopy(cfg)
            prefs.configure(cfg.get("prefs"))
            self.force_redraw = True
            self.switch_at = None
        for sid, screen in self.screens.items():
            screen.configure(cfg["screens"].get(sid, {}))
        for ev in self.screen_wake.values():
            ev.set()
        self.wake.set()

    def run_action(self, sid, action_id):
        self.screens[sid].run_action(action_id)
        self.screen_wake[sid].set()
        self.wake.set()

    def next_screen(self):
        with self.lock:
            self.switch_at = 0.0
        self.wake.set()

    def reconnect(self):
        """Close the display and start it again (e.g. after the cable was unplugged)."""
        with self.lock:
            self.reopen = True
        self.wake.set()

    def stop(self):
        self.stop_event.set()
        self.wake.set()
        for ev in self.screen_wake.values():
            ev.set()
        if self.display_thread:
            self.display_thread.join(timeout=15)

    def status_text(self) -> str:
        cfg = self.get_config()
        parts = []
        takeover = self._takeover_id()
        if takeover:
            parts.append(f"Showing: {self.screens[takeover].name} (in progress)")
        elif self.current in self.screens:
            parts.append(f"Showing: {self.screens[self.current].name}")
            if cfg["mode"] == "rotate" and self.switch_at:
                parts.append(f"switches in {max(0, int(self.switch_at - time.monotonic()))} s")
        elif self.current is None:
            parts.append("No screen selected")
        if self.lcd_error:
            parts.append(f"⚠ {self.lcd_error}")
        elif self.lcd is None:
            parts.append("Connecting to the display...")
        return "  ·  ".join(parts)

    # ------------------------------------------------------------ background threads
    def _active_ids(self, cfg):
        if cfg["mode"] == "fixed":
            return [cfg["fixed_screen"]] if cfg["fixed_screen"] in self.screens else []
        if cfg["mode"] == "rotate":
            return [r["screen"] for r in cfg["rotation"] if r["enabled"] and r["screen"] in self.screens]
        return []

    def _takeover_id(self):
        return next((sid for sid, s in self.screens.items() if s.takeover()), None)

    def _fetch_loop(self, sid):
        screen = self.screens[sid]
        ev = self.screen_wake[sid]
        while not self.stop_event.is_set():
            if sid in self._active_ids(self.get_config()) or screen.takeover():
                screen.update()
                self.wake.set()
                ev.wait(screen.refresh_s)
            else:
                ev.wait(2)
            ev.clear()

    def _pick_screen(self, cfg):
        ids = self._active_ids(cfg)
        if not ids:
            return None
        if cfg["mode"] == "fixed":
            return ids[0]
        order = ids  # the rotation order, used to find what comes after the current screen
        if cfg.get("skip_empty"):  # screens with nothing to show are left out, unless they all are
            ids = [sid for sid in ids if self._has_content(sid)] or ids
        seconds = {r["screen"]: r["seconds"] for r in cfg["rotation"]}
        now = time.monotonic()
        with self.lock:
            if self.current in ids and self.switch_at is None:  # settings changed: restart timer
                self.switch_at = now + seconds[self.current]
                return self.current
            if self.current not in ids or now >= self.switch_at:
                after = order[order.index(self.current) + 1:] + order if self.current in order else order
                chosen = next(sid for sid in after if sid in ids)
                self.switch_at = now + seconds[chosen]
                return chosen
            return self.current

    def _has_content(self, sid):
        try:
            return bool(self.screens[sid].has_content())
        except Exception:
            return True

    def _display_loop(self):
        while not self.stop_event.is_set():
            with self.lock:
                cfg = copy.deepcopy(self.cfg)
                reopen, self.reopen = self.reopen, False
                force, self.force_redraw = self.force_redraw, False

            if reopen:
                self._close_lcd()
                self.next_lcd_try = 0.0
            elif self.lcd is not None and not self._lcd_alive():
                logger.warning("The display was disconnected")
                self.lcd_error = LOST
                self._close_lcd()
            if self.lcd is None and time.monotonic() >= self.next_lcd_try:
                try:
                    self.lcd = open_lcd(cfg["display"])
                    self.lcd_error, self.led, force = None, None, True
                    self.brightness = int(cfg["display"]["brightness"])
                except LcdError as e:
                    logger.warning(str(e))
                    self.lcd_error = str(e)
                    self.next_lcd_try = time.monotonic() + LCD_RETRY_S

            if self.lcd is not None:  # night period / idle PC
                level = target_brightness(cfg, idle_seconds() if cfg.get("idle_off_minutes") else None)
                if level != self.brightness:
                    try:
                        self.lcd.SetBrightness(level=level)
                        self.brightness = level
                    except Exception as e:
                        logger.warning(f"Lost connection with the display: {e}")
                        self.lcd_error = LOST
                        self._close_lcd()

            sid = self._pick_screen(cfg)
            takeover = self._takeover_id()
            if takeover:
                sid = takeover
                with self.lock:
                    self.switch_at = None  # rotation restarts after the takeover ends
            if sid is None:
                self.current = None
                self.preview = Image.new("RGB", frame_size(cfg["display"]), (0, 0, 0))
            else:
                screen = self.screens[sid]
                key = screen.frame_key()
                if force or sid != self.current or screen.version != self.shown_version or key != self.shown_key:
                    self.current, self.shown_version, self.shown_key = sid, screen.version, key
                    try:
                        img = screen.render(*frame_size(cfg["display"]))
                        self.failed_render.pop(sid, None)
                    except Exception as e:  # a screen must never take the display thread down
                        if self.failed_render.get(sid) != screen.version:
                            logger.error(f"[{screen.name}] render failed: {type(e).__name__}: {e}")
                            self.failed_render[sid] = screen.version
                        img = error_frame(frame_size(cfg["display"]), screen.name, "This screen failed to draw")
                    self.preview = img
                    self._send(img, screen.led_color(), partial=cfg["display"].get("partial_updates", True)
                               and not force)
            self._wait(0.5)

        # Exit: turn the display off
        if self.lcd is not None:
            try:
                self.lcd.ScreenOff()
                self.lcd.SetBackplateLedColor(led_color=(0, 0, 0))
            except Exception:
                pass
        self._close_lcd()

    def _wait(self, timeout):
        self.wake.wait(timeout)
        self.wake.clear()

    def _send(self, img, led, partial=True):
        if self.lcd is None:
            return
        try:
            regions = dirty_regions(self.sent, img) if partial else None
            if regions is None:
                self.lcd.DisplayPILImage(img)
            else:
                for box in regions:
                    self.lcd.DisplayPILImage(img.crop(box), box[0], box[1])
            self.sent = img
            if led is not None and led != self.led:
                self.lcd.SetBackplateLedColor(led_color=led)
                self.led = led
        except Exception as e:
            logger.warning(f"Lost connection with the display: {e}")
            self.lcd_error = LOST
            self._close_lcd()
            self.next_lcd_try = time.monotonic() + LCD_RETRY_S
            with self.lock:
                self.force_redraw = True

    def _lcd_alive(self):
        """False when the serial port of the display is gone (unplugged), even if nothing is being sent."""
        port = getattr(self.lcd, "lcd_serial", None)
        if port is None:  # simulated / USB display
            return True
        try:
            port.in_waiting
            return True
        except Exception:
            return False

    def _close_lcd(self):
        self.brightness = None
        if self.lcd is not None:
            try:
                self.lcd.closeSerial()
            except Exception:
                pass
            self.lcd = None
        self.sent = None

