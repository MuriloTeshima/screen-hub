# SPDX-License-Identifier: GPL-3.0-or-later
#
# Weather forecast for the next 7 days: icon, high / low (with a bar placing them in the week's range)
# and chance of rain for each day. Complements the clock screen, which shows the next hours.
# Weather from Open-Meteo (free, no API key).

from datetime import date, datetime

import requests
from PIL import Image, ImageDraw

from hub import prefs
from hub.screens import clock
from hub.screens.base import Screen, Field, font, ellipsize, FONT_BOLD, FONT_REGULAR
from hub.screens.clock import BG, FG, DIM, TILE, RAIN, ACCENT, FORECAST_API, describe, draw_weather_icon, geocode

DAYS = 7
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
COLD = (110, 190, 255)
WARM = (255, 170, 70)
TRACK = (44, 52, 70)
RED = (235, 90, 90)


MILD = (250, 214, 90)


def mix(a, b, k: float):
    """Color of a temperature placed at k (0..1) in the week's range: cold -> mild -> warm."""
    k = max(0.0, min(1.0, k))
    start, end, k = (a, MILD, k * 2) if k < 0.5 else (MILD, b, k * 2 - 1)
    return tuple(int(x + (y - x) * k) for x, y in zip(start, end))


class ForecastScreen(Screen):
    id = "forecast"
    name = "Forecast"
    refresh_s = 30 * 60
    rotation_default = False
    fields = [Field("city", "City", "str", "")]
    help_text = "Leave the city empty to use the one of the Clock + weather screen. Weather by Open-Meteo."

    def __init__(self):
        super().__init__()
        self.session = requests.Session()
        self.place = None  # geocoding cache

    def on_settings_changed(self, old):
        self.data = None

    def _city(self) -> str:
        return str(self.settings["city"]).strip() or clock.shared["city"]

    def fetch(self):
        city = self._city()
        if not city:
            raise LookupError("Set the city in the Forecast page")
        self.place = geocode(self.session, city, self.place)
        r = self.session.get(FORECAST_API, timeout=10, params={
            "latitude": self.place["lat"], "longitude": self.place["lon"], "timezone": "auto",
            "forecast_days": DAYS, "current": "temperature_2m,weather_code,is_day",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
        r.raise_for_status()
        body = r.json()
        daily = body["daily"]
        days = [{"date": date.fromisoformat(daily["time"][i]), "code": daily["weather_code"][i],
                 "high": daily["temperature_2m_max"][i], "low": daily["temperature_2m_min"][i],
                 "rain": daily["precipitation_probability_max"][i]}
                for i in range(len(daily["time"]))
                if daily["temperature_2m_max"][i] is not None and daily["temperature_2m_min"][i] is not None]
        return {"place": self.place, "current": body["current"], "days": days}

    def describe_error(self, e):
        if isinstance(e, LookupError):
            return str(e)
        return super().describe_error(e)

    def status_line(self):
        if self.error:
            return self.error
        if self.data:
            p = self.data["place"]
            return f"Location: {p['name']}, {p['region']} ({p['lat']:.2f}, {p['lon']:.2f})"
        return ""

    def frame_key(self):
        return date.today().isoformat()  # "Today" moves to the next column at midnight

    # ------------------------------------------------------------ rendering
    def render(self, w, h):
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        s = min(w / 480, h / 320) if w >= h else w / 320
        pad = int(12 * s)

        hy = pad + int(11 * s)
        if not self.data:
            d.text((pad, hy), "FORECAST", font=font(FONT_BOLD, int(15 * s)), fill=DIM, anchor="lm")
            f_msg = font(FONT_BOLD, int(17 * s))
            msg = self.error or "Loading weather..."
            d.text((w // 2, h // 2), ellipsize(d, msg, f_msg, w - 2 * pad), font=f_msg,
                   fill=RED if self.error else DIM, anchor="mm")
            return img

        # Header: city, current conditions
        cur = self.data["current"]
        f_city = font(FONT_BOLD, int(18 * s))
        now_txt = f"{prefs.temp(cur['temperature_2m'])}  ·  {describe(cur['weather_code'])}"
        f_now = font(FONT_REGULAR, int(15 * s))
        now_w = d.textlength(now_txt, font=f_now)
        d.text((pad, hy), ellipsize(d, self.data["place"]["name"], f_city, w - 2 * pad - now_w - int(12 * s)),
               font=f_city, fill=prefs.accent(ACCENT), anchor="lm")
        d.text((w - pad, hy), now_txt, font=f_now, fill=RED if self.error else FG, anchor="rm")

        today = datetime.now().date()
        days = [day for day in self.data["days"] if day["date"] >= today][:DAYS] or self.data["days"][:DAYS]
        week_lo = min(day["low"] for day in days)
        week_hi = max(day["high"] for day in days)
        span = (week_hi - week_lo) or 1
        top = pad + int(30 * s)
        if w >= h:
            self._columns(d, days, today, week_lo, span, s, pad, top, w, h)
        else:
            self._rows(d, days, today, week_lo, span, s, pad, top, w, h)
        return img

    @staticmethod
    def _label(day, today):
        return "Today" if day["date"] == today else WEEKDAYS[day["date"].weekday()]

    def _columns(self, d, days, today, week_lo, span, s, pad, top, w, h):
        gap = int(5 * s)
        tw = (w - 2 * pad - gap * (len(days) - 1)) / len(days)
        th = h - pad - top
        bar_top, bar_bottom = top + int(118 * s), top + th - int(62 * s)
        for i, day in enumerate(days):
            x0 = pad + i * (tw + gap)
            cx = x0 + tw / 2
            is_today = day["date"] == today
            d.rounded_rectangle((x0, top, x0 + tw, top + th), radius=int(8 * s), fill=TILE)
            d.text((cx, top + int(15 * s)), self._label(day, today), font=font(FONT_BOLD, int(13 * s)),
                   fill=prefs.accent(ACCENT) if is_today else DIM, anchor="mm")
            draw_weather_icon(d, cx, top + int(52 * s), int(min(tw * 0.62, 40 * s)), day["code"], 1, TILE)
            d.text((cx, top + int(98 * s)), prefs.temp(day['high']), font=font(FONT_BOLD, int(18 * s)), fill=FG,
                   anchor="mm")

            # Range bar: where this day's low..high sits in the week's range
            bw = max(3, int(5 * s))
            if bar_bottom - bar_top > 10:
                d.rounded_rectangle((cx - bw / 2, bar_top, cx + bw / 2, bar_bottom), radius=bw // 2, fill=TRACK)
                y_hi = bar_bottom - (day["high"] - week_lo) / span * (bar_bottom - bar_top)
                y_lo = bar_bottom - (day["low"] - week_lo) / span * (bar_bottom - bar_top)
                color = mix(COLD, WARM, ((day["high"] + day["low"]) / 2 - week_lo) / span)
                d.rounded_rectangle((cx - bw / 2, y_hi, cx + bw / 2, max(y_lo, y_hi + bw)), radius=bw // 2,
                                    fill=color)

            d.text((cx, top + th - int(42 * s)), prefs.temp(day['low']), font=font(FONT_REGULAR, int(16 * s)),
                   fill=DIM, anchor="mm")
            rain = day["rain"]
            d.text((cx, top + th - int(16 * s)), f"{rain}%" if rain is not None else "",
                   font=font(FONT_REGULAR, int(12 * s)), fill=RAIN if rain and rain >= 30 else DIM, anchor="mm")

    def _rows(self, d, days, today, week_lo, span, s, pad, top, w, h):
        gap = int(5 * s)
        row_h = min(int(56 * s), (h - pad - top + gap) / len(days) - gap)
        for i, day in enumerate(days):
            y0 = top + i * (row_h + gap)
            cy = y0 + row_h / 2
            is_today = day["date"] == today
            d.rounded_rectangle((pad, y0, w - pad, y0 + row_h), radius=int(8 * s), fill=TILE)
            d.text((pad + int(10 * s), cy), self._label(day, today), font=font(FONT_BOLD, int(14 * s)),
                   fill=prefs.accent(ACCENT) if is_today else DIM, anchor="lm")
            draw_weather_icon(d, pad + int(78 * s), cy, int(min(row_h * 0.7, 34 * s)), day["code"], 1, TILE)
            rain = day["rain"]
            d.text((pad + int(124 * s), cy), f"{rain}%" if rain is not None else "",
                   font=font(FONT_REGULAR, int(12 * s)), fill=RAIN if rain and rain >= 30 else DIM, anchor="mm")

            # low [range bar] high
            right = w - pad - int(10 * s)
            d.text((right, cy), prefs.temp(day['high']), font=font(FONT_BOLD, int(16 * s)), fill=FG, anchor="rm")
            bar_right = right - int(38 * s)
            bar_left = pad + int(186 * s)
            d.text((bar_left - int(8 * s), cy), prefs.temp(day['low']), font=font(FONT_REGULAR, int(15 * s)),
                   fill=DIM, anchor="rm")
            bh = max(3, int(5 * s))
            if bar_right - bar_left > 10:
                d.rounded_rectangle((bar_left, cy - bh / 2, bar_right, cy + bh / 2), radius=bh // 2, fill=TRACK)
                x_lo = bar_left + (day["low"] - week_lo) / span * (bar_right - bar_left)
                x_hi = bar_left + (day["high"] - week_lo) / span * (bar_right - bar_left)
                color = mix(COLD, WARM, ((day["high"] + day["low"]) / 2 - week_lo) / span)
                d.rounded_rectangle((x_lo, cy - bh / 2, max(x_hi, x_lo + bh), cy + bh / 2), radius=bh // 2,
                                    fill=color)
