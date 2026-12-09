# SPDX-License-Identifier: GPL-3.0-or-later
#
# Pomodoro timer: focus / short break / long break cycles, controlled from the window and the tray menu.
# While running, it can take over the screen whatever the selected mode.

import json
import threading
import time
from datetime import date, timedelta

from PIL import Image, ImageDraw

from hub import notify
from hub.paths import DATA_DIRECTORY
from hub.screens.base import Screen, Field, font, FONT_BOLD, FONT_REGULAR, FONT_MONO
from library.log import logger

HISTORY_FILE = DATA_DIRECTORY / "pomodoro-history.json"  # {"YYYY-MM-DD": focus sessions completed that day}
HISTORY_DAYS = 400  # older days are dropped

BG = (16, 14, 20)
FG = (240, 236, 240)
DIM = (140, 132, 150)
TRACK = (44, 40, 54)
FOCUS = (240, 90, 80)
BREAK = (70, 200, 130)
LONG_BREAK = (90, 160, 255)
PAUSED = (230, 180, 60)

PHASES = {"focus": ("FOCUS", FOCUS), "short": ("BREAK", BREAK), "long": ("LONG BREAK", LONG_BREAK)}
STARTING = {"focus": "Time to focus", "short": "Time for a short break", "long": "Time for a long break"}


def load_history(path=None) -> dict:
    try:
        with open(path or HISTORY_FILE, "rt", encoding="utf8") as f:
            data = json.load(f)
        return {str(day): int(count) for day, count in data.items()}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def week_total(history: dict, today: date) -> int:
    """Focus sessions since Monday."""
    monday = today - timedelta(days=today.weekday())
    return sum(history.get((monday + timedelta(days=i)).isoformat(), 0) for i in range(7))


class PomodoroScreen(Screen):
    id = "pomodoro"
    name = "Pomodoro"
    refresh_s = 3600  # no data to fetch
    rotation_default = False
    fields = [Field("focus_min", "Focus (minutes)", "int", 25),
              Field("short_min", "Short break (minutes)", "int", 5),
              Field("long_min", "Long break (minutes)", "int", 15),
              Field("long_every", "Long break every N focus sessions", "int", 4),
              Field("takeover", "Show on the display while running", "bool", True),
              Field("notify", "Show a notification when a phase ends", "bool", True),
              Field("sound", "Play a sound when a phase ends", "bool", True)]
    actions = [("toggle", "Start / Pause"), ("skip", "Skip phase"), ("reset", "Reset")]
    help_text = ("It can also be controlled from the tray icon menu. Completed focus sessions are counted per day; "
                 "Reset restarts the cycle but keeps that history.")

    def __init__(self):
        super().__init__()
        self.lock = threading.Lock()
        self.phase = "focus"
        self.done = 0  # completed focus sessions
        self.running = False
        self.end_at = None  # monotonic time when the running phase ends
        self.remaining = None  # seconds left while paused (None = full phase)
        self.history = load_history()

    def fetch(self):
        return True

    def _record_session(self):
        today = date.today()
        self.history[today.isoformat()] = self.history.get(today.isoformat(), 0) + 1
        oldest = (today - timedelta(days=HISTORY_DAYS)).isoformat()
        self.history = {day: count for day, count in self.history.items() if day >= oldest}
        try:
            with open(HISTORY_FILE, "wt", encoding="utf8") as f:
                json.dump(self.history, f, indent=0, sort_keys=True)
        except OSError as e:
            logger.warning(f"[{self.name}] could not save the history: {type(e).__name__}")

    def today(self) -> int:
        return self.history.get(date.today().isoformat(), 0)

    def has_content(self):
        return self.running or self.remaining is not None

    def _duration(self, phase):
        key = {"focus": "focus_min", "short": "short_min", "long": "long_min"}[phase]
        try:
            return max(1, int(self.settings[key])) * 60
        except (TypeError, ValueError):
            return 25 * 60

    def _next_phase(self, completed=True):
        if self.phase == "focus":
            if completed:  # a skipped focus session does not count
                self.done += 1
                self._record_session()
            every = max(1, int(self.settings.get("long_every") or 4))
            self.phase = "long" if completed and self.done % every == 0 else "short"
        else:
            self.phase = "focus"
        self.remaining = None

    def _left(self) -> float:
        """Seconds left in the current phase; switches to the next phase when time is up."""
        with self.lock:
            if self.running:
                left = self.end_at - time.monotonic()
                if left <= 0:
                    ended = PHASES[self.phase][0].capitalize()
                    self._next_phase()
                    self.end_at = time.monotonic() + self._duration(self.phase)
                    popup, sound = bool(self.settings.get("notify", True)), bool(self.settings.get("sound", True))
                    if popup or sound:
                        notify.send("Pomodoro", f"{ended} ended. {STARTING[self.phase]}.", sound=sound, popup=popup)
                    self.version += 1
                    left = self._duration(self.phase)
                return left
            return self.remaining if self.remaining is not None else self._duration(self.phase)

    def run_action(self, action_id):
        with self.lock:
            if action_id == "toggle":
                if self.running:
                    self.remaining = max(0.0, self.end_at - time.monotonic())
                    self.running = False
                else:
                    left = self.remaining if self.remaining is not None else self._duration(self.phase)
                    self.end_at = time.monotonic() + left
                    self.running = True
            elif action_id == "skip":
                self._next_phase(completed=False)
                if self.running:
                    self.end_at = time.monotonic() + self._duration(self.phase)
            elif action_id == "reset":
                self.phase, self.done, self.running, self.remaining, self.end_at = "focus", 0, False, None, None
            self.version += 1

    def takeover(self):
        return self.running and bool(self.settings.get("takeover", True))

    def frame_key(self):
        return int(self._left()), self.running, self.phase

    def led_color(self):
        return PHASES[self.phase][1] if self.running else PAUSED

    def status_line(self):
        left = int(self._left())
        state = "running" if self.running else "paused"
        return f"{PHASES[self.phase][0].capitalize()} · {left // 60:02d}:{left % 60:02d} · {state} · {self.today()} focus session(s) today, {week_total(self.history, date.today())} this week"

    def render(self, w, h):
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        s = min(w / 480, h / 320)
        left = self._left()
        total = self._duration(self.phase)
        label, color = PHASES[self.phase]
        ring_color = color if self.running else PAUSED

        # Progress ring
        r = int(min(w, h) * 0.42)
        cx, cy = w // 2, h // 2
        thick = max(6, int(14 * s))
        box = (cx - r, cy - r, cx + r, cy + r)
        d.ellipse(box, outline=TRACK, width=thick)
        frac = max(0.0, min(1.0, 1 - left / total))
        if frac > 0:
            d.arc(box, start=-90, end=-90 + 360 * frac, fill=ring_color, width=thick)

        # Phase, time, state
        secs = int(round(left))
        d.text((cx, cy - int(52 * s)), label, font=font(FONT_BOLD, int(20 * s)), fill=color, anchor="mm")
        d.text((cx, cy + int(4 * s)), f"{secs // 60:02d}:{secs % 60:02d}", font=font(FONT_MONO, int(62 * s)), fill=FG,
               anchor="mm")
        d.text((cx, cy + int(50 * s)), "running" if self.running else "paused",
               font=font(FONT_REGULAR, int(15 * s)), fill=DIM if self.running else PAUSED, anchor="mm")

        # Completed sessions in the current cycle (dots)
        every = max(1, int(self.settings.get("long_every") or 4))
        in_cycle = self.done % every
        dot = int(5 * s)
        gap = int(16 * s)
        x0 = cx - (every - 1) * gap / 2
        for i in range(every):
            x = x0 + i * gap
            y = cy + int(76 * s)
            if i < in_cycle:
                d.ellipse((x - dot, y - dot, x + dot, y + dot), fill=FOCUS)
            else:
                d.ellipse((x - dot, y - dot, x + dot, y + dot), outline=DIM, width=max(1, int(1.5 * s)))

        # Corner info
        d.text((int(12 * s), int(12 * s)), "POMODORO", font=font(FONT_BOLD, int(14 * s)), fill=DIM, anchor="lt")
        d.text((w - int(12 * s), int(12 * s)), f"{self.today()} today", font=font(FONT_REGULAR, int(14 * s)), fill=DIM,
               anchor="rt")
        return img
