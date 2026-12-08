# SPDX-License-Identifier: GPL-3.0-or-later
#
# Live Bitcoin price: USD / BRL price, 24h change, high/low and a 24h chart.
# Data comes from the Binance public API (no API key needed).

import time

import requests
from PIL import Image, ImageDraw

from hub.screens.base import Screen, font, FONT_BOLD, FONT_REGULAR, FONT_MONO

API_BASE = "https://api.binance.com/api/v3"
SYMBOL_USD = "BTCUSDT"
SYMBOL_BRL = "BTCBRL"
CHART_REFRESH_S = 60  # Interval between chart (candles) updates
CHART_INTERVAL = "15m"  # Candle interval for the 24h chart
CHART_POINTS = 96  # 96 x 15 min = 24h

BG = (12, 14, 20)
FG = (235, 235, 235)
DIM = (130, 135, 150)
ORANGE = (247, 147, 26)
GREEN = (38, 200, 120)
RED = (235, 70, 80)
GRID = (40, 44, 56)


def fmt_brl(value: float) -> str:
    return f"{value:,.0f}".replace(",", ".")  # Brazilian format: 1.234.567


class BitcoinScreen(Screen):
    id = "bitcoin"
    name = "Bitcoin"
    refresh_s = 5

    def __init__(self):
        super().__init__()
        self.session = requests.Session()
        self.chart = None
        self.next_chart = 0.0

    def fetch(self):
        symbols = f'["{SYMBOL_USD}","{SYMBOL_BRL}"]'
        r = self.session.get(f"{API_BASE}/ticker/24hr", params={"symbols": symbols}, timeout=8)
        r.raise_for_status()
        tickers = {t["symbol"]: t for t in r.json()}

        if self.chart is None or time.monotonic() >= self.next_chart:
            r = self.session.get(f"{API_BASE}/klines", timeout=8,
                                 params={"symbol": SYMBOL_USD, "interval": CHART_INTERVAL, "limit": CHART_POINTS})
            r.raise_for_status()
            self.chart = [float(k[4]) for k in r.json()]  # close prices
            self.next_chart = time.monotonic() + CHART_REFRESH_S

        return {"tickers": tickers, "chart": self.chart}

    def led_color(self):
        return ORANGE

    def render(self, w, h):
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        s = w / 480  # scale factor relative to a 480 px wide landscape screen
        pad = int(12 * s)
        online = self.error is None

        # Header
        d.ellipse((pad, pad, pad + int(26 * s), pad + int(26 * s)), fill=ORANGE)
        d.text((pad + int(13 * s), pad + int(13 * s)), "B", font=font(FONT_BOLD, int(18 * s)), fill=FG, anchor="mm")
        d.text((pad + int(34 * s), pad + int(13 * s)), "BITCOIN", font=font(FONT_BOLD, int(20 * s)), fill=FG,
               anchor="lm")
        status = self.last_ok.strftime("%H:%M:%S") if self.last_ok else "--:--:--"
        d.text((w - pad, pad + int(13 * s)), status, font=font(FONT_REGULAR, int(14 * s)),
               fill=GREEN if online else RED, anchor="rm")
        if not online:
            d.text((w - pad, pad + int(30 * s)), "offline", font=font(FONT_REGULAR, int(12 * s)), fill=RED,
                   anchor="rm")

        if not self.data:
            d.text((w // 2, h // 2), "Carregando..." if online else self.error, font=font(FONT_BOLD, int(28 * s)),
                   fill=DIM, anchor="mm")
            return img

        tickers, chart = self.data["tickers"], self.data["chart"]
        usd = tickers[SYMBOL_USD]
        price = float(usd["lastPrice"])
        change_pct = float(usd["priceChangePercent"])
        change = float(usd["priceChange"])
        color = GREEN if change >= 0 else RED

        # Main price
        y = pad + int(40 * s)
        price_txt = f"${price:,.2f}"
        size = int(56 * s)
        while size > 10 and d.textlength(price_txt, font=font(FONT_MONO, size)) > w - 2 * pad:
            size -= 2
        f_price = font(FONT_MONO, size)
        d.text((pad, y), price_txt, font=f_price, fill=FG, anchor="lt")
        y += f_price.size + int(8 * s)

        # 24h change (arrow drawn as a polygon: Roboto has no arrow glyphs)
        a = int(14 * s)
        ay = y + int(4 * s)
        if change >= 0:
            d.polygon([(pad, ay + a), (pad + a, ay + a), (pad + a / 2, ay)], fill=color)
        else:
            d.polygon([(pad, ay), (pad + a, ay), (pad + a / 2, ay + a)], fill=color)
        d.text((pad + a + int(8 * s), y), f"{change_pct:+.2f}%  ({change:+,.0f})", font=font(FONT_BOLD, int(20 * s)),
               fill=color, anchor="lt")
        d.text((w - pad, y), "24h", font=font(FONT_REGULAR, int(16 * s)), fill=DIM, anchor="rt")
        y += int(30 * s)

        # BRL price + high / low
        if SYMBOL_BRL in tickers:
            brl = float(tickers[SYMBOL_BRL]["lastPrice"])
            d.text((pad, y), f"R$ {fmt_brl(brl)}", font=font(FONT_BOLD, int(18 * s)), fill=ORANGE, anchor="lt")
        hl = f"H {float(usd['highPrice']):,.0f}   L {float(usd['lowPrice']):,.0f}"
        d.text((w - pad, y + int(2 * s)), hl, font=font(FONT_REGULAR, int(16 * s)), fill=DIM, anchor="rt")
        y += int(30 * s)

        # 24h chart
        top, bottom = y + int(4 * s), h - pad
        left, right = pad, w - pad
        if chart and len(chart) > 1 and bottom - top > 20:
            values = chart[:-1] + [price]  # last point follows the live price
            lo, hi = min(values), max(values)
            rng = (hi - lo) or 1
            for i in range(1, 4):
                gy = top + (bottom - top) * i // 4
                d.line((left, gy, right, gy), fill=GRID, width=1)
            pts = [(left + (right - left) * i / (len(values) - 1),
                    bottom - (v - lo) / rng * (bottom - top)) for i, v in enumerate(values)]
            fill = tuple(int(c * 0.25 + b * 0.75) for c, b in zip(color, BG))
            d.polygon(pts + [(right, bottom), (left, bottom)], fill=fill)
            d.line(pts, fill=color, width=max(2, int(2 * s)), joint="curve")
            lx, ly = pts[-1]
            r = int(4 * s)
            d.ellipse((lx - r, ly - r, lx + r, ly + r), fill=FG)

        return img
