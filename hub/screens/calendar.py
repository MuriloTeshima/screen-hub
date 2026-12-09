# SPDX-License-Identifier: GPL-3.0-or-later
#
# Calendar: the next event with a countdown and the events that follow, read from one or more iCal (.ics)
# addresses. Works with Google Calendar ("Secret address in iCal format"), Outlook, iCloud and any other
# calendar that publishes an .ics link: no login, the address itself gives read access.
#
# The address is a secret: it is never written to the log.

import math
import re
from datetime import date, datetime, time as dtime, timedelta

import requests
from PIL import Image, ImageDraw

from hub import prefs
from hub.screens.base import Screen, Field, font, ellipsize, fit_font, FONT_BOLD, FONT_REGULAR

DAYS_AHEAD = 14
MAX_EVENTS = 40  # kept from each fetch (the screen shows the first ones)

BG = (13, 15, 22)
FG = (236, 240, 246)
DIM = (128, 138, 156)
TILE = (24, 28, 40)
ACCENT = (110, 190, 255)
NOW = (38, 200, 120)
RED = (235, 90, 90)

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class CalendarError(Exception):
    """Error whose message can be shown on the screen (never contains the calendar address)."""


def split_urls(text: str):
    urls = [u for u in re.split(r"[\s,;]+", str(text or "").strip()) if u]
    return [re.sub(r"^webcal://", "https://", u, flags=re.IGNORECASE) for u in urls]


def to_local(value):
    """(naive local datetime, all_day) from an iCal DTSTART / DTEND value."""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone().replace(tzinfo=None)
        return value, False
    return datetime.combine(value, dtime.min), True


def parse_events(ics: bytes, start: datetime, end: datetime):
    """Events of an .ics file between two local datetimes, recurring events expanded."""
    import icalendar
    import recurring_ical_events

    try:
        calendar = icalendar.Calendar.from_ical(ics)
        components = recurring_ical_events.of(calendar).between(start, end)
    except Exception:
        raise CalendarError("Invalid calendar file")
    events = []
    for comp in components:
        if str(comp.get("STATUS", "")).upper() == "CANCELLED" or "DTSTART" not in comp:
            continue
        ev_start, all_day = to_local(comp["DTSTART"].dt)
        if "DTEND" in comp:
            ev_end, _ = to_local(comp["DTEND"].dt)
        else:
            ev_end = ev_start + (timedelta(days=1) if all_day else timedelta(0))
        events.append({"title": str(comp.get("SUMMARY", "")).strip() or "(no title)", "start": ev_start,
                       "end": max(ev_end, ev_start), "all_day": all_day,
                       "location": str(comp.get("LOCATION", "")).strip().replace("\n", ", ")})
    return events


def day_label(day: date, today: date) -> str:
    if day == today:
        return "Today"
    if day == today + timedelta(days=1):
        return "Tomorrow"
    return f"{WEEKDAYS[day.weekday()]}, {MONTHS[day.month - 1]} {day.day}"


def countdown(start: datetime, now: datetime) -> str:
    minutes = math.ceil((start - now).total_seconds() / 60)
    if minutes < 60:
        return f"in {max(1, minutes)} min"
    if minutes < 24 * 60:
        hours, mins = divmod(minutes, 60)
        return f"in {hours} h {mins:02d}" if mins else f"in {hours} h"
    days = (start.date() - now.date()).days
    return "tomorrow" if days == 1 else f"in {days} days"


class CalendarScreen(Screen):
    id = "calendar"
    name = "Calendar"
    refresh_s = 5 * 60
    rotation_default = False  # needs an address first
    fields = [Field("ics_url", "Calendar address (.ics)", "str", "")]
    help_text = ("Google Calendar: Settings > your calendar > Integrate calendar > Secret address in iCal format.\n"
                 "Outlook and iCloud also offer an .ics link. Several addresses can be separated by spaces.\n"
                 "The address gives read access to your calendar: keep it private.")

    def __init__(self):
        super().__init__()
        self.session = requests.Session()

    def on_settings_changed(self, old):
        self.data = None

    def fetch(self):
        urls = split_urls(self.settings["ics_url"])
        if not urls:
            raise CalendarError("Set the calendar address in the Calendar page")
        now = datetime.now()
        start = datetime.combine(now.date(), dtime.min)
        events = []
        for url in urls:
            try:
                r = self.session.get(url, timeout=15)
                r.raise_for_status()
            except requests.RequestException as e:
                # Not re-raised as is: the exception text contains the secret address
                status = getattr(getattr(e, "response", None), "status_code", None)
                raise CalendarError(f"Could not download the calendar (HTTP {status})" if status
                                    else "Could not download the calendar") from None
            events += parse_events(r.content, start, start + timedelta(days=DAYS_AHEAD))
        events.sort(key=lambda ev: (ev["start"], not ev["all_day"], ev["title"]))
        return {"events": [ev for ev in events if ev["end"] > now or ev["all_day"]][:MAX_EVENTS]}

    def describe_error(self, e):
        return str(e) if isinstance(e, CalendarError) else "Could not read the calendar"

    def status_line(self):
        if self.error:
            return self.error
        if self.data and self.last_ok:
            return f"{len(self.data['events'])} event(s) in the next {DAYS_AHEAD} days · updated {prefs.clock(self.last_ok)}"
        return ""

    def frame_key(self):
        return datetime.now().strftime("%Y-%m-%d %H:%M"), prefs.current["clock_12h"]  # the countdown changes every minute

    def has_content(self):
        return bool(self.data) and self._upcoming(datetime.now())[0] is not None

    def _upcoming(self, now: datetime):
        """Events not finished yet, and the one to highlight (a timed event when there is one)."""
        events = [ev for ev in self.data["events"]
                  if (ev["end"] > now if not ev["all_day"] else ev["end"].date() > now.date())]
        main = next((ev for ev in events if not ev["all_day"]), events[0] if events else None)
        return main, [ev for ev in events if ev is not main]

    # ------------------------------------------------------------ rendering
    def render(self, w, h):
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        s = w / 480
        pad = int(12 * s)
        now = datetime.now()
        today = now.date()

        # Header
        hy = pad + int(9 * s)
        d.text((pad, hy), "CALENDAR", font=font(FONT_BOLD, int(14 * s)), fill=DIM, anchor="lm")
        d.text((w - pad, hy), f"{WEEKDAYS[today.weekday()]}, {MONTHS[today.month - 1]} {today.day}",
               font=font(FONT_REGULAR, int(14 * s)), fill=RED if self.error else DIM, anchor="rm")

        if not self.data:
            f_msg = font(FONT_BOLD, int(17 * s))
            msg = self.error or "Loading..."
            d.text((w // 2, h // 2), ellipsize(d, msg, f_msg, w - 2 * pad), font=f_msg,
                   fill=RED if self.error else DIM, anchor="mm")
            return img

        main, rest = self._upcoming(now)
        if main is None:
            d.text((w // 2, h // 2), "No upcoming events", font=font(FONT_BOLD, int(18 * s)), fill=DIM, anchor="mm")
            return img

        # Next event card
        y = pad + int(24 * s)
        card_h = int(104 * s)
        in_progress = main["all_day"] or main["start"] <= now
        color = NOW if in_progress else prefs.accent(ACCENT)
        d.rounded_rectangle((pad, y, w - pad, y + card_h), radius=int(8 * s), fill=TILE)
        d.rounded_rectangle((pad, y, pad + int(5 * s), y + card_h), radius=int(2 * s), fill=color)
        x = pad + int(16 * s)
        if main["all_day"]:
            when, right = "All day", ""
        elif in_progress:
            left = max(1, math.ceil((main["end"] - now).total_seconds() / 60))
            when = f"until {prefs.clock(main['end'])}"
            right = f"{left} min left" if left < 60 else f"{left // 60} h {left % 60:02d} left"
        else:
            when, right = f"{prefs.clock(main['start'])} – {prefs.clock(main['end'])}", countdown(main["start"], now)
        if main["all_day"] and main["start"].date() <= today:
            label = "TODAY"
        elif in_progress:
            label = "NOW"
        else:
            label = f"NEXT  ·  {day_label(main['start'].date(), today).upper()}"
        d.text((x, y + int(16 * s)), label, font=font(FONT_BOLD, int(12 * s)), fill=color, anchor="lm")
        f_right = font(FONT_BOLD, int(20 * s))
        if right:
            d.text((w - pad - int(12 * s), y + int(17 * s)), right, font=f_right, fill=color, anchor="rm")
        title_w = w - 2 * pad - int(28 * s)
        f_title = fit_font(d, main["title"], FONT_BOLD, int(26 * s), title_w)
        if f_title.size < int(19 * s):
            f_title = font(FONT_BOLD, int(19 * s))
        d.text((x, y + int(47 * s)), ellipsize(d, main["title"], f_title, title_w), font=f_title, fill=FG,
               anchor="lm")
        detail = when + (f"  ·  {main['location']}" if main["location"] else "")
        f_detail = font(FONT_REGULAR, int(15 * s))
        d.text((x, y + int(80 * s)), ellipsize(d, detail, f_detail, title_w), font=f_detail, fill=DIM, anchor="lm")
        y += card_h + int(8 * s)

        # Following events
        row_h = int(29 * s)
        f_time = font(FONT_BOLD, int(14 * s))
        f_row = font(FONT_REGULAR, int(15 * s))
        f_day = font(FONT_REGULAR, int(12 * s))
        time_w = int(58 * s)
        for ev in rest:
            if y + row_h > h - pad // 2:
                break
            cy = y + row_h // 2
            running = ev["all_day"] and ev["start"].date() <= today or not ev["all_day"] and ev["start"] <= now
            d.text((pad + int(4 * s), cy), "all day" if ev["all_day"] else prefs.clock(ev['start']), font=f_time,
                   fill=NOW if running else FG, anchor="lm")
            right = w - pad
            day = ev["start"].date()
            if day > today:
                text = day_label(day, today)
                d.text((right, cy), text, font=f_day, fill=DIM, anchor="rm")
                right -= d.textlength(text, font=f_day) + int(8 * s)
            tx = pad + time_w + int(8 * s)
            d.text((tx, cy), ellipsize(d, ev["title"], f_row, right - tx), font=f_row, fill=FG, anchor="lm")
            y += row_h
        return img
