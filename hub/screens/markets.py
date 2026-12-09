# SPDX-License-Identifier: GPL-3.0-or-later
#
# Markets: live prices of the symbols chosen in the screen's page. One symbol is shown big with its chart;
# several become a list with a small chart each.
#
# Symbols use the Yahoo Finance notation: BTC-USD, ETH-BRL, AAPL, PETR4.SA, USDBRL=X, ^BVSP...
#   Crypto pairs (BASE-QUOTE) listed on Binance come from the Binance public API: updated every few seconds,
#   change over the last 24 h.
#   Everything else comes from the Yahoo Finance chart endpoint (unofficial, no key): updated once a
#   minute, change since the previous close.

import re
import time

import requests
from PIL import Image, ImageDraw

from hub import prefs
from hub.screens.base import Screen, Field, font, ellipsize, FONT_BOLD, FONT_REGULAR, FONT_MONO

BINANCE_API = "https://api.binance.com/api/v3"
YAHOO_API = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
MAX_SYMBOLS = 6

# Markets offered in the selectors of the screen's page (any other symbol can be typed)
PRESETS = [
    ("", "(none)"),
    ("BTC-USD", "Bitcoin (BTC-USD)"), ("ETH-USD", "Ethereum (ETH-USD)"), ("SOL-USD", "Solana (SOL-USD)"),
    ("BTC-BRL", "Bitcoin in reais (BTC-BRL)"), ("ETH-BRL", "Ethereum in reais (ETH-BRL)"),
    ("USDBRL=X", "US dollar / Brazilian real (USDBRL=X)"), ("EURBRL=X", "Euro / Brazilian real (EURBRL=X)"),
    ("EURUSD=X", "Euro / US dollar (EURUSD=X)"), ("GBPUSD=X", "British pound / US dollar (GBPUSD=X)"),
    ("USDJPY=X", "US dollar / Japanese yen (USDJPY=X)"),
    ("^GSPC", "S&P 500 (^GSPC)"), ("^IXIC", "Nasdaq Composite (^IXIC)"), ("^DJI", "Dow Jones (^DJI)"),
    ("^BVSP", "Ibovespa (^BVSP)"), ("^STOXX50E", "Euro Stoxx 50 (^STOXX50E)"), ("^N225", "Nikkei 225 (^N225)"),
    ("AAPL", "Apple (AAPL)"), ("MSFT", "Microsoft (MSFT)"), ("NVDA", "NVIDIA (NVDA)"),
    ("GOOGL", "Alphabet (GOOGL)"), ("AMZN", "Amazon (AMZN)"), ("TSLA", "Tesla (TSLA)"),
    ("PETR4.SA", "Petrobras (PETR4.SA)"), ("VALE3.SA", "Vale (VALE3.SA)"), ("ITUB4.SA", "Itau Unibanco (ITUB4.SA)"),
    ("GC=F", "Gold (GC=F)"), ("SI=F", "Silver (SI=F)"), ("BZ=F", "Brent oil (BZ=F)"),
]
CHART_REFRESH_S = 60  # Binance candles
CHART_INTERVAL = "15m"
CHART_POINTS = 96  # 96 x 15 min = 24h
YAHOO_REFRESH_S = 60  # the endpoint is unofficial: do not poll it faster

BG = (12, 14, 20)
FG = (235, 235, 235)
DIM = (130, 135, 150)
TILE = (22, 25, 34)
ORANGE = (247, 147, 26)
GREEN = (38, 200, 120)
RED = (235, 70, 80)
GRID = (40, 44, 56)
BADGE_COLORS = [(88, 166, 255), (167, 139, 250), (45, 212, 191), (244, 114, 182), (250, 204, 21), (251, 146, 60)]

CURRENCY_PREFIX = {"USD": "$", "USDT": "$", "USDC": "$", "BRL": "R$ ", "EUR": "€", "GBP": "£", "JPY": "¥"}


class MarketsError(Exception):
    """Error whose message can be shown on the screen."""


def parse_symbols(text: str):
    symbols = []
    for symbol in re.split(r"[\s,;]+", str(text or "").upper().strip()):
        if symbol and symbol not in symbols:
            symbols.append(symbol)
    return symbols[:MAX_SYMBOLS]


def binance_pair(symbol: str):
    """'BTC-USD' -> ('BTCUSDT', 'USD'). None when the symbol is not written as a BASE-QUOTE pair."""
    m = re.fullmatch(r"([A-Z0-9]{2,10})-([A-Z]{3,5})", symbol)
    if not m:
        return None
    base, quote = m.groups()
    return base + ("USDT" if quote == "USD" else quote), quote


def fmt_price(value: float, currency: str = "", decimals: int = None) -> str:
    size = abs(value)
    if decimals is None:
        decimals = 2 if size >= 1 else 4 if size >= 0.01 else 6
    text = f"{value:,.{decimals}f}"
    if currency in CURRENCY_PREFIX:
        return CURRENCY_PREFIX[currency] + text
    return f"{text} {currency}" if currency else text


def fmt_change(value: float) -> str:
    size = abs(value)
    return f"{value:+,.0f}" if size >= 100 else f"{value:+,.2f}" if size >= 1 else f"{value:+,.4f}"


def badge_color(symbol: str):
    if symbol.startswith("BTC"):
        return ORANGE
    return BADGE_COLORS[sum(symbol.encode()) % len(BADGE_COLORS)]


class MarketsScreen(Screen):
    id = "markets"
    name = "Markets"
    refresh_s = 5
    fields = [Field(f"symbol_{i}", f"Market {i}", "choice", "BTC-USD" if i == 1 else "", choices=PRESETS, custom=True)
              for i in range(1, MAX_SYMBOLS + 1)]
    help_text = ("Pick a market in each selector, or choose \"Custom\" and type any symbol in Yahoo Finance "
                 "notation, e.g. DOGE-USD (crypto), MGLU3.SA (stocks), USDCAD=X (currencies), ^FTSE (indexes).\n"
                 "One market is shown big with its chart; several become a list.\n"
                 "Crypto updates every few seconds (Binance); the rest once a minute (Yahoo Finance).")

    def __init__(self):
        super().__init__()
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "Mozilla/5.0"  # Yahoo rejects the default python-requests agent
        self.sources = {}  # symbol -> "binance" / "yahoo" / None (unknown symbol)
        self.charts = {}  # Binance symbol -> (next refresh, close prices)
        self.yahoo_cache = {}  # symbol -> (expires, quote)

    def on_settings_changed(self, old):
        self.data = None

    # ------------------------------------------------------------ data
    def _resolve(self, symbol):
        """Find where a symbol is quoted (asked once per symbol)."""
        if symbol not in self.sources:
            pair = binance_pair(symbol)
            if pair:
                r = self.session.get(f"{BINANCE_API}/ticker/price", params={"symbol": pair[0]}, timeout=8)
                if r.status_code == 200:
                    self.sources[symbol] = "binance"
                    return "binance"
                if r.status_code != 400:  # 400 = unknown pair: try Yahoo
                    r.raise_for_status()
            self.sources[symbol] = "yahoo"
        return self.sources[symbol]

    def _binance(self, symbols):
        pairs = {binance_pair(s)[0]: s for s in symbols}
        listing = "[" + ",".join(f'"{p}"' for p in pairs) + "]"
        r = self.session.get(f"{BINANCE_API}/ticker/24hr", params={"symbols": listing}, timeout=8)
        r.raise_for_status()
        quotes = {}
        for t in r.json():
            pair, symbol = t["symbol"], pairs[t["symbol"]]
            next_chart, chart = self.charts.get(pair, (0.0, None))
            if chart is None or time.monotonic() >= next_chart:
                k = self.session.get(f"{BINANCE_API}/klines", timeout=8,
                                     params={"symbol": pair, "interval": CHART_INTERVAL, "limit": CHART_POINTS})
                k.raise_for_status()
                chart = [float(candle[4]) for candle in k.json()]  # close prices
                self.charts[pair] = (time.monotonic() + CHART_REFRESH_S, chart)
            price = float(t["lastPrice"])
            quotes[symbol] = {"symbol": symbol, "name": "", "currency": binance_pair(symbol)[1], "price": price,
                              "change": float(t["priceChange"]), "change_pct": float(t["priceChangePercent"]),
                              "high": float(t["highPrice"]), "low": float(t["lowPrice"]),
                              "chart": chart[:-1] + [price], "period": "24h"}  # last point follows the live price
        return quotes

    def _yahoo(self, symbol):
        expires, quote = self.yahoo_cache.get(symbol, (0.0, None))
        if quote is not None and time.monotonic() < expires:
            return quote
        r = self.session.get(YAHOO_API.format(symbol=requests.utils.quote(symbol, safe="")), timeout=10,
                             params={"range": "1d", "interval": "5m"})
        if r.status_code == 404:
            self.sources[symbol] = None
            return None
        r.raise_for_status()
        result = r.json()["chart"]["result"][0]
        meta = result["meta"]
        series = (result.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
        closes = [c for c in series if c is not None]
        price = float(meta["regularMarketPrice"])
        previous = float(meta.get("chartPreviousClose") or meta.get("previousClose") or price)
        change = price - previous
        quote = {"symbol": symbol, "name": " ".join(str(meta.get("shortName") or "").split()),
                 "currency": "" if meta.get("instrumentType") == "INDEX" else str(meta.get("currency") or ""),
                 "price": price, "change": change, "change_pct": 100 * change / previous if previous else 0.0,
                 "high": float(meta.get("regularMarketDayHigh") or max(closes + [price])),
                 "low": float(meta.get("regularMarketDayLow") or min(closes + [price])),
                 "chart": closes + [price], "period": "today"}
        if meta.get("instrumentType") == "CURRENCY":
            quote["decimals"] = 4  # exchange rates are quoted with 4 decimals
        self.yahoo_cache[symbol] = (time.monotonic() + YAHOO_REFRESH_S, quote)
        return quote

    def fetch(self):
        symbols = parse_symbols(" ".join(str(self.settings[f.key]) for f in self.fields))
        if not symbols:
            raise MarketsError("Choose a market in the Markets page")
        on_binance = [s for s in symbols if self._resolve(s) == "binance"]
        quotes = self._binance(on_binance) if on_binance else {}
        for symbol in symbols:
            if self.sources.get(symbol) == "yahoo":
                quotes[symbol] = self._yahoo(symbol)
        # Unknown symbols stay in the list, shown as "not found"
        return {"quotes": [quotes.get(s) or {"symbol": s, "missing": True} for s in symbols]}

    def describe_error(self, e):
        if isinstance(e, MarketsError):
            return str(e)
        if isinstance(e, requests.RequestException):
            return "No connection"
        return "Could not read the prices"

    def status_line(self):
        if self.error:
            return self.error
        missing = [q["symbol"] for q in (self.data or {}).get("quotes", []) if q.get("missing")]
        return f"Symbol not found: {', '.join(missing)}" if missing else ""

    def led_color(self):
        quotes = [q for q in (self.data or {}).get("quotes", []) if not q.get("missing")]
        if not quotes:
            return None
        return GREEN if quotes[0]["change"] >= 0 else RED

    # ------------------------------------------------------------ rendering
    @staticmethod
    def _arrow(d, x, y, size, up, color):
        """Up / down triangle (the fonts have no arrow glyphs)."""
        if up:
            d.polygon([(x, y + size), (x + size, y + size), (x + size / 2, y)], fill=color)
        else:
            d.polygon([(x, y), (x + size, y), (x + size / 2, y + size)], fill=color)

    @staticmethod
    def _chart(d, box, values, color, bg, grid=False, width=2, dot=0):
        left, top, right, bottom = box
        if len(values) < 2 or bottom - top < 8 or right - left < 8:
            return
        lo, hi = min(values), max(values)
        rng = (hi - lo) or 1
        if grid:
            for i in range(1, 4):
                gy = top + (bottom - top) * i // 4
                d.line((left, gy, right, gy), fill=GRID, width=1)
        pts = [(left + (right - left) * i / (len(values) - 1), bottom - (v - lo) / rng * (bottom - top))
               for i, v in enumerate(values)]
        fill = tuple(int(c * 0.25 + b * 0.75) for c, b in zip(color, bg))
        d.polygon(pts + [(right, bottom), (left, bottom)], fill=fill)
        d.line(pts, fill=color, width=width, joint="curve")
        if dot:
            lx, ly = pts[-1]
            d.ellipse((lx - dot, ly - dot, lx + dot, ly + dot), fill=FG)

    def _status(self, d, w, pad, s, y):
        online = self.error is None
        status = prefs.clock(self.last_ok, seconds=True) if self.last_ok else "--:--:--"
        d.text((w - pad, y), status, font=font(FONT_REGULAR, int(14 * s)), fill=GREEN if online else RED, anchor="rm")
        if not online:
            d.text((w - pad, y + int(17 * s)), "offline", font=font(FONT_REGULAR, int(12 * s)), fill=RED, anchor="rm")

    def render(self, w, h):
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        s = w / 480  # scale factor relative to a 480 px wide landscape screen
        pad = int(12 * s)
        quotes = (self.data or {}).get("quotes")

        if not quotes:
            d.text((pad, pad + int(13 * s)), "MARKETS", font=font(FONT_BOLD, int(20 * s)), fill=FG, anchor="lm")
            self._status(d, w, pad, s, pad + int(13 * s))
            f_msg = font(FONT_BOLD, int(20 * s))
            msg = self.error or "Loading..."
            d.text((w // 2, h // 2), ellipsize(d, msg, f_msg, w - 2 * pad), font=f_msg, fill=DIM, anchor="mm")
            return img
        if len(quotes) == 1 and not quotes[0].get("missing"):
            self._render_single(d, w, h, s, pad, quotes[0])
        else:
            self._render_list(d, w, h, s, pad, quotes)
        return img

    def _render_single(self, d, w, h, s, pad, q):
        color = GREEN if q["change"] >= 0 else RED

        # Header: badge, symbol, name
        badge = int(26 * s)
        d.ellipse((pad, pad, pad + badge, pad + badge), fill=badge_color(q["symbol"]))
        d.text((pad + badge / 2, pad + badge / 2), q["symbol"][0], font=font(FONT_BOLD, int(18 * s)), fill=FG,
               anchor="mm")
        f_title = font(FONT_BOLD, int(20 * s))
        tx = pad + int(34 * s)
        d.text((tx, pad + int(13 * s)), q["symbol"], font=f_title, fill=FG, anchor="lm")
        if q["name"]:
            nx = tx + d.textlength(q["symbol"], font=f_title) + int(10 * s)
            f_name = font(FONT_REGULAR, int(14 * s))
            d.text((nx, pad + int(14 * s)), ellipsize(d, q["name"], f_name, w - pad - int(80 * s) - nx), font=f_name,
                   fill=DIM, anchor="lm")
        self._status(d, w, pad, s, pad + int(13 * s))

        # Main price
        y = pad + int(40 * s)
        price_txt = fmt_price(q["price"], q["currency"], q.get("decimals"))
        size = int(56 * s)
        while size > 10 and d.textlength(price_txt, font=font(FONT_MONO, size)) > w - 2 * pad:
            size -= 2
        f_price = font(FONT_MONO, size)
        d.text((pad, y), price_txt, font=f_price, fill=FG, anchor="lt")
        y += f_price.size + int(8 * s)

        # Change
        a = int(14 * s)
        self._arrow(d, pad, y + int(4 * s), a, q["change"] >= 0, color)
        d.text((pad + a + int(8 * s), y), f"{q['change_pct']:+.2f}%  ({fmt_change(q['change'])})",
               font=font(FONT_BOLD, int(20 * s)), fill=color, anchor="lt")
        d.text((w - pad, y), q["period"], font=font(FONT_REGULAR, int(16 * s)), fill=DIM, anchor="rt")
        y += int(30 * s)

        # High / low
        decimals = q.get("decimals")
        hl = f"H {fmt_price(q['high'], decimals=decimals)}   L {fmt_price(q['low'], decimals=decimals)}"
        d.text((pad, y + int(2 * s)), hl, font=font(FONT_REGULAR, int(16 * s)), fill=DIM, anchor="lt")
        y += int(30 * s)

        self._chart(d, (pad, y + int(4 * s), w - pad, h - pad), q["chart"], color, BG, grid=True,
                    width=max(2, int(2 * s)), dot=int(4 * s))

    def _render_list(self, d, w, h, s, pad, quotes):
        d.text((pad, pad + int(11 * s)), "MARKETS", font=font(FONT_BOLD, int(16 * s)), fill=DIM, anchor="lm")
        self._status(d, w, pad, s, pad + int(11 * s))

        top = pad + int(28 * s)
        gap = int(6 * s)
        row_h = min(int(96 * s), (h - top - pad // 2 + gap) // len(quotes) - gap)
        k = min(1.0, row_h / (44 * s))  # shrink the texts when rows get thin
        f_symbol = font(FONT_BOLD, int(17 * s * k))
        f_name = font(FONT_REGULAR, int(12 * s * k))
        f_price = font(FONT_MONO, int(18 * s * k))
        f_change = font(FONT_BOLD, int(13 * s * k))
        two_lines = row_h >= int(40 * s)
        for i, q in enumerate(quotes):
            y0 = top + i * (row_h + gap)
            cy = y0 + row_h / 2
            d.rounded_rectangle((pad, y0, w - pad, y0 + row_h), radius=int(6 * s), fill=TILE)
            x = pad + int(10 * s)
            right = w - pad - int(10 * s)
            if q.get("missing"):
                d.text((x, cy), q["symbol"], font=f_symbol, fill=DIM, anchor="lm")
                d.text((right, cy), "not found", font=f_name, fill=RED, anchor="rm")
                continue
            color = GREEN if q["change"] >= 0 else RED
            name_w = int(130 * s)
            if two_lines and q["name"]:
                d.text((x, cy - int(9 * s * k)), ellipsize(d, q["symbol"], f_symbol, name_w), font=f_symbol, fill=FG,
                       anchor="lm")
                d.text((x, cy + int(11 * s * k)), ellipsize(d, q["name"], f_name, name_w), font=f_name, fill=DIM,
                       anchor="lm")
            else:
                d.text((x, cy), ellipsize(d, q["symbol"], f_symbol, name_w), font=f_symbol, fill=FG, anchor="lm")

            price_txt = fmt_price(q["price"], q["currency"], q.get("decimals"))
            change_txt = f"{q['change_pct']:+.2f}%"
            if two_lines:
                d.text((right, cy - int(9 * s * k)), price_txt, font=f_price, fill=FG, anchor="rm")
                a = int(9 * s * k)
                cw = d.textlength(change_txt, font=f_change)
                d.text((right, cy + int(12 * s * k)), change_txt, font=f_change, fill=color, anchor="rm")
                self._arrow(d, right - cw - a - int(5 * s), cy + int(12 * s * k) - a / 2, a, q["change"] >= 0, color)
                text_w = max(d.textlength(price_txt, font=f_price), cw + a + int(5 * s))
            else:
                d.text((right, cy), price_txt, font=f_price, fill=FG, anchor="rm")
                pw = d.textlength(price_txt, font=f_price)
                d.text((right - pw - int(10 * s), cy), change_txt, font=f_change, fill=color, anchor="rm")
                text_w = pw + int(10 * s) + d.textlength(change_txt, font=f_change)

            # Small chart between the name and the price
            cx0 = x + name_w + int(8 * s)
            cx1 = right - text_w - int(12 * s)
            self._chart(d, (cx0, y0 + int(7 * s), cx1, y0 + row_h - int(7 * s)), q["chart"], color, TILE,
                        width=max(1, int(1.5 * s)))
