# SPDX-License-Identifier: GPL-3.0-or-later
#
# Clock + weather: big clock, date, current weather and next hours forecast.
# Weather from Open-Meteo (free, no API key). The city name is converted to coordinates by the
# Open-Meteo geocoding API.

import math
from datetime import datetime

import requests
from PIL import Image, ImageDraw

from hub import prefs
from hub.screens.base import Screen, Field, font, fit_font, ellipsize, FONT_BOLD, FONT_REGULAR, FONT_MONO

GEOCODING_API = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_API = "https://api.open-meteo.com/v1/forecast"
HOURS_SHOWN = 6
HOURS_STEP = 2  # forecast every 2 hours

BG = (14, 18, 28)
FG = (236, 240, 246)
DIM = (128, 138, 156)
TILE = (24, 30, 44)
SUN = (255, 196, 61)
MOON = (214, 222, 240)
CLOUD = (196, 206, 222)
CLOUD_DARK = (128, 140, 160)
RAIN = (88, 166, 255)
BOLT = (255, 214, 0)
ACCENT = (110, 190, 255)

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]


def describe(code: int) -> str:
    if code == 0:
        return "Clear sky"
    if code in (1, 2):
        return "Partly cloudy"
    if code == 3:
        return "Overcast"
    if code in (45, 48):
        return "Fog"
    if 51 <= code <= 57:
        return "Drizzle"
    if 61 <= code <= 67 or 80 <= code <= 82:
        return "Rain"
    if 71 <= code <= 77 or code in (85, 86):
        return "Snow"
    if code >= 95:
        return "Thunderstorm"
    return "—"


# ---------------------------------------------------------------- weather icons (drawn with shapes)
def _cloud(d, cx, cy, s, color):
    d.ellipse((cx - s * 0.55, cy - s * 0.05, cx - s * 0.05, cy + s * 0.4), fill=color)
    d.ellipse((cx - s * 0.3, cy - s * 0.35, cx + s * 0.25, cy + s * 0.2), fill=color)
    d.ellipse((cx + s * 0.0, cy - s * 0.15, cx + s * 0.5, cy + s * 0.35), fill=color)
    d.rounded_rectangle((cx - s * 0.4, cy + s * 0.05, cx + s * 0.4, cy + s * 0.4), radius=s * 0.15, fill=color)


def _sun(d, cx, cy, s):
    r = s * 0.22
    for i in range(8):
        a = i * math.pi / 4
        d.line((cx + math.cos(a) * r * 1.4, cy + math.sin(a) * r * 1.4,
                cx + math.cos(a) * r * 1.9, cy + math.sin(a) * r * 1.9), fill=SUN, width=max(2, int(s * 0.06)))
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=SUN)


def _moon(d, cx, cy, s, bg):
    r = s * 0.25
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=MOON)
    d.ellipse((cx - r + s * 0.13, cy - r - s * 0.06, cx + r + s * 0.13, cy + r - s * 0.06), fill=bg)


def draw_weather_icon(d, cx, cy, s, code, is_day, bg):
    """Weather icon for a WMO weather code, centered on (cx, cy), size s."""
    sky = (lambda x, y, k: _sun(d, x, y, k)) if is_day else (lambda x, y, k: _moon(d, x, y, k, bg))
    if code == 0:
        sky(cx, cy, s * 1.2)
        return
    if code in (1, 2):
        sky(cx - s * 0.18, cy - s * 0.18, s * 0.9)
        _cloud(d, cx + s * 0.08, cy + s * 0.08, s * 0.8, CLOUD)
        return
    if code in (45, 48):
        for i in range(4):
            y = cy - s * 0.3 + i * s * 0.2
            d.line((cx - s * 0.4 + (i % 2) * s * 0.1, y, cx + s * 0.4 - (i % 2) * s * 0.1, y), fill=CLOUD,
                   width=max(2, int(s * 0.08)))
        return
    dark = code >= 51
    _cloud(d, cx, cy - s * 0.12, s, CLOUD_DARK if dark else CLOUD)
    base = cy + s * 0.32
    if 51 <= code <= 67 or 80 <= code <= 82:  # drizzle / rain
        n = 2 if code <= 57 else 3
        for i in range(n):
            x = cx - s * 0.2 + i * s * 0.2 * (3 / n)
            d.line((x, base, x - s * 0.08, base + s * 0.2), fill=RAIN, width=max(2, int(s * 0.07)))
    elif 71 <= code <= 77 or code in (85, 86):  # snow
        r = s * 0.05
        for i in range(3):
            x = cx - s * 0.22 + i * s * 0.22
            d.ellipse((x - r, base + s * 0.08 - r, x + r, base + s * 0.08 + r), fill=FG)
    elif code >= 95:  # thunderstorm
        d.polygon([(cx + s * 0.05, base - s * 0.05), (cx - s * 0.12, base + s * 0.17), (cx, base + s * 0.17),
                   (cx - s * 0.08, base + s * 0.35), (cx + s * 0.15, base + s * 0.1), (cx + s * 0.03, base + s * 0.1)],
                  fill=BOLT)


def geocode(session, city: str, cached=None) -> dict:
    """Coordinates of a city (Open-Meteo geocoding). `cached` is the previous result, reused for the same city."""
    if cached is not None and cached["query"] == city:
        return cached
    r = session.get(GEOCODING_API, params={"name": city, "count": 1, "language": "en"}, timeout=10)
    r.raise_for_status()
    results = r.json().get("results")
    if not results:
        raise LookupError(f"City not found: {city}")
    res = results[0]
    return {"query": city, "name": res["name"], "lat": res["latitude"], "lon": res["longitude"],
            "region": res.get("admin1", "")}


# City of the clock screen, used by the other weather screens when they have none of their own
shared = {"city": "São Paulo"}


class ClockScreen(Screen):
    id = "clock"
    name = "Clock + weather"
    refresh_s = 15 * 60
    fields = [Field("city", "City", "str", "São Paulo")]
    help_text = "Type the city name (e.g. São Paulo, Lisbon, New York). Weather by Open-Meteo."

    def __init__(self):
        super().__init__()
        self.session = requests.Session()
        self.place = None  # (city name -> geocoding result) cache

    def configure(self, settings):
        super().configure(settings)
        shared["city"] = str(self.settings["city"]).strip()

    def on_settings_changed(self, old):
        self.place = None
        self.data = None

    def _geocode(self):
        city = str(self.settings["city"]).strip()
        if not city:
            raise LookupError("Set the city in the Clock + weather page")
        self.place = geocode(self.session, city, self.place)
        return self.place

    def fetch(self):
        place = self._geocode()
        r = self.session.get(FORECAST_API, timeout=10, params={
            "latitude": place["lat"], "longitude": place["lon"], "timezone": "auto", "forecast_days": 2,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day",
            "hourly": "temperature_2m,weather_code,precipitation_probability,is_day",
            "daily": "temperature_2m_max,temperature_2m_min,sunrise,sunset"})
        r.raise_for_status()
        return {"place": place, "weather": r.json()}

    def describe_error(self, e):
        if isinstance(e, LookupError):
            return str(e)
        return super().describe_error(e)

    def status_line(self):
        if self.place:
            return f"Location: {self.place['name']}, {self.place['region']} ({self.place['lat']:.2f}, {self.place['lon']:.2f})"
        return self.error or ""

    def frame_key(self):
        return datetime.now().strftime("%H:%M"), prefs.current["clock_12h"], prefs.current["fahrenheit"]

    # ------------------------------------------------------------ rendering
    def render(self, w, h):
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        s = w / 480
        pad = int(14 * s)
        now = datetime.now()

        # Clock + date (left)
        f_clock = font(FONT_MONO, int(78 * s))
        clock_txt, _, half = prefs.clock(now).partition(" ")  # "8:05 PM" -> the AM/PM goes small, after the time
        d.text((pad - int(4 * s), pad + int(66 * s)), clock_txt, font=f_clock, fill=FG, anchor="ls")
        if half:
            d.text((pad + d.textlength(clock_txt, font=f_clock), pad + int(66 * s)), half,
                   font=font(FONT_BOLD, int(18 * s)), fill=DIM, anchor="ls")
        date_txt = f"{WEEKDAYS[now.weekday()]}, {MONTHS[now.month - 1]} {now.day}"
        d.text((pad, pad + int(92 * s)), date_txt, font=font(FONT_REGULAR, int(17 * s)), fill=DIM, anchor="lt")

        if not self.data:
            msg = self.error or "Loading weather..."
            f = font(FONT_BOLD, int(16 * s))
            d.text((w // 2, int(h * 0.75)), ellipsize(d, msg, f, w - 2 * pad), font=f,
                   fill=(235, 90, 90) if self.error else DIM, anchor="mm")
            return img

        wx = self.data["weather"]
        cur, daily, hourly = wx["current"], wx["daily"], wx["hourly"]

        # Current weather (right)
        rx = w - pad
        icon_s = int(70 * s)
        draw_weather_icon(d, rx - icon_s // 2, pad + int(36 * s), icon_s, cur["weather_code"], cur["is_day"], BG)
        temp_txt = prefs.temp(cur['temperature_2m'])
        d.text((rx - icon_s - int(6 * s), pad + int(38 * s)), temp_txt, font=font(FONT_BOLD, int(46 * s)), fill=FG,
               anchor="rm")
        city = ellipsize(d, self.data["place"]["name"], font(FONT_BOLD, int(14 * s)), int(190 * s))
        d.text((rx, pad + int(84 * s)), city, font=font(FONT_BOLD, int(14 * s)), fill=prefs.accent(ACCENT), anchor="rt")

        # Details line
        y = pad + int(124 * s)
        details = (f"{describe(cur['weather_code'])}  ·  feels like {prefs.temp(cur['apparent_temperature'])}  ·  "
                   f"humidity {cur['relative_humidity_2m']}%  ·  high {prefs.temp(daily['temperature_2m_max'][0])} "
                   f"low {prefs.temp(daily['temperature_2m_min'][0])}")
        f_det = fit_font(d, details, FONT_REGULAR, int(15 * s), w - 2 * pad)
        d.text((pad, y), details, font=f_det, fill=FG, anchor="lt")
        y += int(26 * s)

        # Next hours forecast
        times = hourly["time"]
        current_hour = cur["time"][:13]  # "YYYY-MM-DDTHH"
        start = next((i for i, t in enumerate(times) if t[:13] == current_hour), 0) + 1
        idx = [start + i * HOURS_STEP for i in range(HOURS_SHOWN) if start + i * HOURS_STEP < len(times)]
        if idx:
            gap = int(6 * s)
            tw = (w - 2 * pad - gap * (len(idx) - 1)) / len(idx)
            th = h - pad - y
            for n, i in enumerate(idx):
                x0 = pad + n * (tw + gap)
                cx = x0 + tw / 2
                d.rounded_rectangle((x0, y, x0 + tw, y + th), radius=int(8 * s), fill=TILE)
                d.text((cx, y + int(12 * s)), prefs.hour(int(times[i][11:13])), font=font(FONT_REGULAR, int(13 * s)), fill=DIM,
                       anchor="mm")
                draw_weather_icon(d, cx, y + th * 0.42, int(min(tw, th) * 0.42), hourly["weather_code"][i],
                                  hourly["is_day"][i], TILE)
                d.text((cx, y + th - int(30 * s)), prefs.temp(hourly['temperature_2m'][i]),
                       font=font(FONT_BOLD, int(18 * s)), fill=FG, anchor="mm")
                rain = hourly["precipitation_probability"][i]
                d.text((cx, y + th - int(11 * s)), f"{rain}%" if rain is not None else "",
                       font=font(FONT_REGULAR, int(12 * s)), fill=RAIN if rain and rain >= 30 else DIM, anchor="mm")
        return img
