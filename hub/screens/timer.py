# SPDX-License-Identifier: GPL-3.0-or-later
#
# Timer: a countdown to a date (or the time since it), a timer of some minutes or a stopwatch.
# The timer and the stopwatch are controlled from the window and the tray menu and, like the Pomodoro,
# can take over the display while they run.

import threading
import time
from datetime import datetime

from PIL import Image, ImageDraw

from hub import notify, prefs
from hub.screens.base import Screen, Field, font, fit_font, ellipsize, FONT_BOLD, FONT_REGULAR, FONT_MONO

BG = (12, 14, 20)
FG = (236, 240, 246)
DIM = (128, 136, 152)
TRACK = (40, 46, 60)
BLUE = (88, 166, 255)
GREEN = (63, 200, 120)
PAUSED = (230, 180, 60)
RED = (245, 85, 85)

DATE_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y %H:%M", "%d/%m/%Y")
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
ALERT_S = 60  # seconds the finished timer blinks and keeps the display


def parse_date(text):
    """'2026-12-31', '2026-12-31 18:30', '31/12/2026' or '31/12/2026 18:30' -> datetime, or None."""
    text = " ".join((text or "").replace("T", " ").split())
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    return None


def date_text(when):
    """English whatever the system locale is (strftime would follow the locale)."""
    return f"{WEEKDAYS[when.weekday()]}, {when.day} {MONTHS[when.month - 1]} {when.year} {prefs.clock(when)}"


def clock_text(seconds):
    seconds = int(seconds)
    h, m, s = seconds // 3600, seconds % 3600 // 60, seconds % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


class TimerScreen(Screen):
    id = "timer"
    name = "Timer"
    refresh_s = 3600  # no data to fetch
    rotation_default = False
    fields = [Field("mode", "Mode", "choice", "date",
                    choices=[("date", "Countdown to a date"), ("timer", "Timer"), ("stopwatch", "Stopwatch")]),
              Field("title", "Title", "str", ""),
              Field("date", "Date", "datetime", "", when=("mode", ("date",))),
              Field("duration", "Duration", "duration", 600, when=("mode", ("timer",))),
              Field("takeover", "Show on the display while running", "bool", True,
                    when=("mode", ("timer", "stopwatch"))),
              Field("alert", "Notify and play a sound when the timer ends", "bool", True, when=("mode", ("timer",)))]
    actions = [("toggle", "Start / Pause"), ("reset", "Reset")]
    help_text = ("Countdown to a date: after the date it shows the time since then, so it also works as a \"days "
                 "since\" counter.\n"
                 "Timer and stopwatch: use the buttons above or the tray icon menu. When the timer ends, the display "
                 "blinks for a minute.")

    def __init__(self):
        super().__init__()
        self.lock = threading.Lock()
        self.running = False
        self.started_at = None  # monotonic time of the last start
        self.elapsed = 0.0  # seconds counted before the last start
        self.finished_at = None  # monotonic time when the timer reached zero

    def fetch(self):
        return True

    # ------------------------------------------------------------ state
    def _mode(self):
        return self.settings.get("mode") or "date"

    def _total(self):
        try:
            return max(1, int(self.settings.get("duration") or 600))
        except (TypeError, ValueError):
            return 600

    def _elapsed(self) -> float:
        """Seconds counted so far; stops the timer when it reaches zero."""
        with self.lock:
            elapsed = self.elapsed + (time.monotonic() - self.started_at if self.running else 0.0)
            if self.running and self._mode() == "timer" and elapsed >= self._total():
                self.running, self.elapsed, self.finished_at = False, float(self._total()), time.monotonic()
                self.version += 1
                if self.settings.get("alert", True):
                    title = (self.settings.get("title") or "").strip() or "Timer"
                    notify.send(title, "Time is up", sound=True)
                elapsed = self.elapsed
            return elapsed

    def _alerting(self):
        return self.finished_at is not None and time.monotonic() - self.finished_at < ALERT_S

    def _reset(self):
        self.running, self.started_at, self.elapsed, self.finished_at = False, None, 0.0, None

    def on_settings_changed(self, old):
        if old.get("mode") != self.settings.get("mode") or (
                self._mode() == "timer" and old.get("duration") != self.settings.get("duration")):
            with self.lock:
                self._reset()

    def run_action(self, action_id):
        if self._mode() == "date":
            return
        self._elapsed()  # settles a timer that has just ended
        with self.lock:
            if action_id == "reset":
                self._reset()
            elif action_id == "toggle":
                if self.running:
                    self.elapsed += time.monotonic() - self.started_at
                    self.running = False
                else:
                    if self.finished_at is not None:  # start again after the end
                        self._reset()
                    self.started_at = time.monotonic()
                    self.running = True
            self.version += 1

    def takeover(self):
        if self._mode() == "date" or not self.settings.get("takeover", True):
            return False
        self._elapsed()
        return self.running or self._alerting()

    def has_content(self):
        if self._mode() == "date":
            return self._date_parts()[0] is not None
        return self.running or self._elapsed() > 0

    def led_color(self):
        if self._mode() == "date":
            return None
        if self.finished_at is not None:
            return RED
        return GREEN if self.running else PAUSED

    def _date_parts(self):
        """(target, seconds from now to the target) or (None, None) when the date is missing or invalid."""
        target = parse_date(self.settings.get("date"))
        return (target, (target - datetime.now()).total_seconds()) if target else (None, None)

    def frame_key(self):
        if self._mode() == "date":
            target, left = self._date_parts()
            if target is None:
                return None
            left = abs(left)
            return int(left) if left < 3600 else int(left // 60)
        elapsed = self._elapsed()
        blink = int(time.monotonic() - self.finished_at) % 2 if self._alerting() else 0
        return int(elapsed), self.running, blink

    def status_line(self):
        mode = self._mode()
        if mode == "date":
            target, left = self._date_parts()
            if target is None:
                return "Choose a date and click Apply" if not self.settings.get("date") else "Date not understood"
            days = int(abs(left) // 86400)
            return f"{days} day{'s' if days != 1 else ''} {'left' if left >= 0 else 'ago'} · {date_text(target)}"
        elapsed = self._elapsed()
        if mode == "timer":
            if self.finished_at is not None:
                return "Time is up"
            text = clock_text(self._total() - elapsed + 0.999) + " left"
        else:
            text = clock_text(elapsed)
        return f"{text} · {'running' if self.running else 'paused'}"

    # ------------------------------------------------------------ rendering
    def _header(self, d, w, s, default):
        title = (self.settings.get("title") or "").strip() or default
        fnt = font(FONT_BOLD, int(20 * s))
        d.text((w // 2, int(34 * s)), ellipsize(d, title, fnt, w - int(40 * s)), font=fnt, fill=FG, anchor="mm")

    def _render_date(self, d, w, h, s):
        target, left = self._date_parts()
        self._header(d, w, s, "Countdown")
        cx, cy = w // 2, h // 2
        if target is None:
            text = "Choose a date in the Timer page" if not self.settings.get("date") else "Date not understood"
            d.text((cx, cy), text, font=font(FONT_REGULAR, int(16 * s)), fill=DIM, anchor="mm")
            return
        past = left < 0
        left = abs(left)
        days, hours, minutes = int(left // 86400), int(left % 86400 // 3600), int(left % 3600 // 60)
        color = DIM if past else prefs.accent(BLUE)
        if days:
            big, unit, sub = str(days), "day" if days == 1 else "days", f"{hours} h {minutes:02d} min"
        elif hours:
            big, unit, sub = f"{hours}:{minutes:02d}", "hours", ""
        else:
            big, unit, sub = clock_text(left), "minutes", ""
        big_font = fit_font(d, big, FONT_MONO, int(96 * s), w - int(60 * s))
        d.text((cx, cy - int(10 * s)), big, font=big_font, fill=FG, anchor="mm")
        d.text((cx, cy + int(52 * s)), f"{unit} ago" if past else f"{unit} left", font=font(FONT_BOLD, int(18 * s)),
               fill=color, anchor="mm")
        if sub:
            d.text((cx, cy + int(78 * s)), sub, font=font(FONT_REGULAR, int(15 * s)), fill=DIM, anchor="mm")
        d.text((cx, h - int(22 * s)), f"{date_text(target)}", font=font(FONT_REGULAR, int(14 * s)), fill=DIM,
               anchor="mm")

    def _render_clock(self, d, w, h, s):
        timer = self._mode() == "timer"
        elapsed = self._elapsed()
        total = self._total()
        finished = timer and self.finished_at is not None
        self._header(d, w, s, "Timer" if timer else "Stopwatch")
        cx, cy = w // 2, h // 2
        if finished:
            text, color, state = "00:00", RED, "time is up"
            if self._alerting() and int(time.monotonic() - self.finished_at) % 2:
                d.rectangle((0, 0, w, h), fill=RED)
                self._header(d, w, s, "Timer")
                color = FG
        else:
            text = clock_text(total - elapsed + 0.999) if timer else clock_text(elapsed)
            color = FG
            state = "running" if self.running else "paused" if elapsed else "ready"
        d.text((cx, cy - int(4 * s)), text, font=fit_font(d, text, FONT_MONO, int(92 * s), w - int(50 * s)), fill=color,
               anchor="mm")
        state_color = FG if color == FG and finished else RED if finished else GREEN if self.running else PAUSED
        d.text((cx, cy + int(58 * s)), state, font=font(FONT_BOLD, int(17 * s)), fill=state_color, anchor="mm")
        if timer and color != FG or timer and not finished:  # progress bar (hidden on the red blink frame)
            x0, x1, y = int(40 * s), w - int(40 * s), h - int(34 * s)
            bar_h = max(4, int(8 * s))
            d.rounded_rectangle((x0, y, x1, y + bar_h), radius=bar_h // 2, fill=TRACK)
            frac = max(0.0, min(1.0, elapsed / total))
            if (x1 - x0) * frac >= bar_h:
                d.rounded_rectangle((x0, y, x0 + (x1 - x0) * frac, y + bar_h), radius=bar_h // 2,
                                    fill=RED if finished else GREEN if self.running else PAUSED)
            d.text((cx, y - int(12 * s)), clock_text(total), font=font(FONT_REGULAR, int(13 * s)), fill=DIM,
                   anchor="mm")

    def render(self, w, h):
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        s = min(w / 480, h / 320)
        if self._mode() == "date":
            self._render_date(d, w, h, s)
        else:
            self._render_clock(d, w, h, s)
        return img
