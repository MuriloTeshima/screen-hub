# SPDX-License-Identifier: GPL-3.0-or-later
#
# Network: latency to well-known servers (with a 3-minute graph, jitter and loss) and a periodic speed test.
# Latency is the time of a TCP connection, which needs no admin rights and no ping subprocess. The speed
# test downloads from and uploads to speed.cloudflare.com in its own thread.

import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests
from PIL import Image, ImageDraw

from hub import prefs
from hub.screens.base import Screen, Field, font, ellipsize, FONT_BOLD, FONT_REGULAR
from hub.screens.pc import BG, TILE, FG, DIM, BLUE, GREEN, PURPLE, ORANGE, RED, mix
from library.log import logger

HISTORY = 60  # latency samples kept for the graph (60 x 3 s = 3 minutes)
TIMEOUT = 1.5  # seconds before a latency sample counts as lost
TARGETS = [("Cloudflare", "1.1.1.1", 443), ("Google", "8.8.8.8", 443)]

SPEED_URL = "https://speed.cloudflare.com/"
SPEED_SECONDS = 5  # each direction stops after this time...
DOWNLOAD_BYTES = 100_000_000  # ...or after this much data, whichever comes first
DOWNLOAD_REQUEST_BYTES = 25_000_000  # size of each file requested from the server
UPLOAD_BYTES = 50_000_000
MIN_INTERVAL_MIN = 5


def parse_host(text):
    """'example.com', 'https://example.com/x' or '192.168.1.1:80' -> (host, port), or None when empty."""
    text = (text or "").strip()
    if "://" in text:
        text = text.split("://", 1)[1]
    text = text.split("/", 1)[0].strip()
    if not text:
        return None
    host, sep, port = text.rpartition(":")
    if sep and port.isdigit() and ":" not in host:
        return host, int(port)
    return text, 443


def tcp_ping(address, port, timeout=TIMEOUT):
    """Milliseconds to open a TCP connection, or None when there is no answer."""
    start = time.perf_counter()
    try:
        socket.create_connection((address, port), timeout=timeout).close()
    except ConnectionRefusedError:
        pass  # the host answered, and that is all we are timing
    except OSError:
        return None
    return (time.perf_counter() - start) * 1000


def measure_download(session, seconds=SPEED_SECONDS, max_bytes=DOWNLOAD_BYTES):
    """Download speed in Mbit/s. The server refuses very large files, so a fast link fetches several."""
    start = None
    received = 0
    while received < max_bytes and (start is None or time.perf_counter() - start < seconds):
        with session.get(SPEED_URL + "__down", params={"bytes": DOWNLOAD_REQUEST_BYTES}, stream=True,
                         timeout=10) as r:
            r.raise_for_status()
            start = start or time.perf_counter()
            for chunk in r.iter_content(65536):
                received += len(chunk)
                if time.perf_counter() - start > seconds:
                    break
    return received * 8 / max(0.001, time.perf_counter() - start) / 1e6


def measure_upload(session, seconds=SPEED_SECONDS, max_bytes=UPLOAD_BYTES):
    """Upload speed in Mbit/s."""
    sent = 0
    block = bytes(65536)

    def body():
        nonlocal sent
        begin = time.perf_counter()
        while sent < max_bytes and time.perf_counter() - begin < seconds:
            sent += len(block)
            yield block

    start = time.perf_counter()
    session.post(SPEED_URL + "__up", data=body(), timeout=seconds + 15).raise_for_status()
    return sent * 8 / max(0.001, time.perf_counter() - start) / 1e6


def fmt_ms(ms):
    return f"{ms:.0f} ms" if ms >= 10 else f"{ms:.1f} ms"


def fmt_speed(mbps):
    return f"{mbps:.0f}" if mbps >= 100 else f"{mbps:.1f}" if mbps >= 10 else f"{mbps:.2f}"


class NetworkScreen(Screen):
    id = "network"
    name = "Network"
    refresh_s = 3
    rotation_default = False
    fields = [Field("host", "Extra host (optional)", "str", ""),
              Field("auto_speedtest", "Run a speed test automatically", "bool", True),
              Field("speedtest_minutes", "Minutes between speed tests", "int", 60)]
    actions = [("speedtest", "Test speed now")]
    help_text = ("Latency is measured every 3 seconds to Cloudflare and Google, plus the extra host if you set one "
                 "(a site, or an address such as 192.168.1.1:80 for your router).\n"
                 "The speed test uses speed.cloudflare.com and transfers up to 150 MB each time (less on slower "
                 "connections). Automatic tests only run while this screen is being shown; turn them off on a "
                 "metered connection.")

    def __init__(self):
        super().__init__()
        self.history = []  # best latency of each round in ms, None when nothing answered
        self.addresses = {}  # host name -> resolved address, so DNS time stays out of the measure
        self.pool = ThreadPoolExecutor(max_workers=len(TARGETS) + 1, thread_name_prefix="network-ping")
        self.speed = None  # {"down": Mbit/s, "up": Mbit/s, "at": datetime}
        self.speed_phase = None  # None / "download" / "upload" while a test runs
        self.speed_failed = False
        self.speed_started = None  # time.monotonic() of the last test start
        self.speed_lock = threading.Lock()

    # ------------------------------------------------------------ latency
    def _targets(self):
        targets = list(TARGETS)
        extra = parse_host(self.settings.get("host"))
        if extra:
            targets.append((extra[0], extra[0], extra[1]))
        return targets

    def _ping(self, host, port):
        address = self.addresses.get(host)
        if address is None:
            try:
                address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0][4][0]
            except OSError:
                return None
            self.addresses[host] = address
        ms = tcp_ping(address, port)
        if ms is None:
            self.addresses.pop(host, None)  # resolve again next time, the address may have changed
        return ms

    def on_settings_changed(self, old):
        self.addresses.clear()

    def fetch(self):
        targets = self._targets()
        results = list(self.pool.map(lambda t: self._ping(t[1], t[2]), targets))
        answered = [ms for ms in results if ms is not None]
        best = min(answered) if answered else None
        self.history = (self.history + [best])[-HISTORY:]

        valid = [v for v in self.history if v is not None]
        steps = [abs(b - a) for a, b in zip(self.history, self.history[1:]) if a is not None and b is not None]
        if best is not None and self.settings.get("auto_speedtest", True):
            minutes = max(MIN_INTERVAL_MIN, int(self.settings.get("speedtest_minutes") or 60))
            if self.speed_started is None or time.monotonic() - self.speed_started >= minutes * 60:
                self.start_speedtest()
        return {"hosts": [(name, host, ms) for (name, host, _), ms in zip(targets, results)],
                "latency": best, "history": list(self.history),
                "average": sum(valid) / len(valid) if valid else None,
                "jitter": sum(steps) / len(steps) if steps else None,
                "loss": 100 * (len(self.history) - len(valid)) / len(self.history)}

    def describe_error(self, e):
        return "Failed to measure the network"

    # ------------------------------------------------------------ speed test
    def start_speedtest(self):
        with self.speed_lock:
            if self.speed_phase:
                return
            self.speed_phase = "download"
            self.speed_started = time.monotonic()
        self.version += 1
        threading.Thread(target=self._speedtest, name="network-speedtest", daemon=True).start()

    def _speedtest(self):
        try:
            with requests.Session() as session:
                session.headers["User-Agent"] = "screen-hub"
                down = measure_download(session)
                self.speed_phase = "upload"
                self.version += 1
                up = measure_upload(session)
            self.speed = {"down": down, "up": up, "at": datetime.now()}
            self.speed_failed = False
            logger.info(f"[{self.name}] speed test: {down:.1f} Mbit/s down, {up:.1f} Mbit/s up")
        except Exception as e:
            self.speed_failed = True
            logger.warning(f"[{self.name}] speed test failed: {type(e).__name__}")
        finally:
            self.speed_phase = None
            self.version += 1

    def run_action(self, action_id):
        if action_id == "speedtest":
            self.start_speedtest()

    def status_line(self):
        parts = []
        if self.data:
            parts.append(f"Latency {fmt_ms(self.data['latency'])}" if self.data["latency"] is not None else "Offline")
        if self.speed_phase:
            parts.append(f"Testing {self.speed_phase}...")
        elif self.speed:
            parts.append(f"Download {fmt_speed(self.speed['down'])} Mbps · Upload {fmt_speed(self.speed['up'])} Mbps "
                         f"(tested {prefs.clock(self.speed['at'])})")
        elif self.speed_failed:
            parts.append("Speed test failed")
        return " · ".join(parts)

    # ------------------------------------------------------------ rendering
    @staticmethod
    def _graph(d, box, values, top, color, s):
        """Line graph of the latency, newest on the right; a lost sample is a red mark on the baseline."""
        x0, y0, x1, y1 = box
        step = (x1 - x0) / (HISTORY - 1)
        start = x1 - step * (len(values) - 1)
        run = []
        for i, v in enumerate(values + [None]):
            x = start + i * step
            if v is not None:
                run.append((x, y1 - (y1 - y0) * min(1.0, v / top)))
                continue
            if len(run) > 1:
                d.polygon(run + [(run[-1][0], y1), (run[0][0], y1)], fill=mix(color, TILE, 0.25))
                d.line(run, fill=color, width=2, joint="curve")
            elif run:
                d.line((run[0][0], run[0][1], run[0][0], y1), fill=color, width=2)
            run = []
            if i < len(values):
                d.line((x, y1 - int(6 * s), x, y1), fill=RED, width=max(2, int(2 * s)))

    def _latency_tile(self, d, box, s, data):
        x0, y0, x1, y1 = box
        d.rounded_rectangle(box, radius=int(8 * s), fill=TILE)
        p = int(10 * s)
        small = font(FONT_REGULAR, int(12 * s))
        latency = data["latency"] if data else None
        d.text((x0 + p, y0 + p), "LATENCY", font=font(FONT_BOLD, int(13 * s)), fill=DIM, anchor="lt")
        if data and data["jitter"] is not None:
            sub = f"jitter {fmt_ms(data['jitter'])} · loss {data['loss']:.0f}%"
            d.text((x1 - p, y0 + p), ellipsize(d, sub, small, (x1 - x0) * 0.65), font=small, fill=DIM, anchor="rt")

        gy0, gy1 = y0 + p + int(60 * s), y1 - p
        history = data["history"] if data else []
        valid = [v for v in history if v is not None]
        top = 50
        while valid and top < max(valid) * 1.15:
            top *= 2
        for k in (1, 2, 3):
            gy = gy0 + (gy1 - gy0) * k / 4
            d.line((x0 + p, gy, x1 - p, gy), fill=mix(DIM, TILE, 0.15), width=1)
        color = prefs.accent(BLUE) if latency is not None else RED
        if history:
            self._graph(d, (x0 + p, gy0, x1 - p, gy1), history, top, color, s)
        d.text((x1 - p, gy0 - int(4 * s)), f"{top} ms", font=font(FONT_REGULAR, int(10 * s)), fill=DIM, anchor="rb")

        if not data:
            value, fill = "Measuring...", DIM
        elif latency is None:
            value, fill = "Offline", RED
        else:
            value, fill = fmt_ms(latency), FG
        d.text((x0 + p, y0 + p + int(18 * s)), value, font=font(FONT_BOLD, int(34 * s)), fill=fill, anchor="lt")
        if data and data["average"] is not None and latency is not None:
            vw = d.textlength(value, font=font(FONT_BOLD, int(34 * s)))
            d.text((x0 + p + vw + int(8 * s), y0 + p + int(46 * s)), f"avg {fmt_ms(data['average'])}", font=small,
                   fill=DIM, anchor="ls")

    @staticmethod
    def _arrow(d, x, y, size, down, color):
        """Small arrow (the font has no arrow glyphs) in the box (x, y, x + size, y + size)."""
        cx, half, stem = x + size / 2, size / 2, size * 0.16
        mid = y + size * 0.5
        if down:
            pts = [(cx - stem, y), (cx + stem, y), (cx + stem, mid), (cx + half, mid), (cx, y + size),
                   (cx - half, mid), (cx - stem, mid)]
        else:
            pts = [(cx, y), (cx + half, mid), (cx + stem, mid), (cx + stem, y + size), (cx - stem, y + size),
                   (cx - stem, mid), (cx - half, mid)]
        d.polygon(pts, fill=color)

    def _speed_tile(self, d, box, s, down):
        x0, y0, x1, y1 = box
        d.rounded_rectangle(box, radius=int(8 * s), fill=TILE)
        p = int(8 * s)
        color = GREEN if down else PURPLE
        size = int(10 * s)
        self._arrow(d, x0 + p, y0 + p, size, down, color)
        d.text((x0 + p + size + int(5 * s), y0 + p), "DOWNLOAD" if down else "UPLOAD", font=font(FONT_BOLD, int(11 * s)),
               fill=DIM, anchor="lt")
        speed, phase = self.speed, self.speed_phase
        value = fmt_speed(speed["down" if down else "up"]) if speed else "--"
        big = font(FONT_BOLD, int(26 * s))
        base = y0 + p + int(42 * s)
        d.text((x0 + p, base), value, font=big, fill=FG if speed else DIM, anchor="ls")
        d.text((x0 + p + d.textlength(value, font=big) + int(5 * s), base), "Mbps", font=font(FONT_REGULAR, int(12 * s)),
               fill=DIM, anchor="ls")
        if phase == ("download" if down else "upload"):
            sub, fill = "testing...", color
        elif phase:
            sub, fill = "waiting..." if not down else "done", DIM
        elif speed:
            sub, fill = f"tested {prefs.clock(speed['at'])}", DIM
        elif self.speed_failed:
            sub, fill = "test failed", RED
        else:
            sub, fill = "not tested yet", DIM
        small = font(FONT_REGULAR, int(11 * s))
        d.text((x0 + p, base + int(8 * s)), ellipsize(d, sub, small, x1 - x0 - 2 * p), font=small, fill=fill, anchor="lt")

    @staticmethod
    def _host_tile(d, box, s, name, host, ms):
        x0, y0, x1, y1 = box
        d.rounded_rectangle(box, radius=int(8 * s), fill=TILE)
        p = int(8 * s)
        width = x1 - x0 - 2 * p
        title = font(FONT_BOLD, int(11 * s))
        small = font(FONT_REGULAR, int(11 * s))
        d.text((x0 + p, y0 + p), ellipsize(d, name.upper(), title, width), font=title, fill=DIM, anchor="lt")
        d.text((x0 + p, y0 + p + int(16 * s)), fmt_ms(ms) if ms is not None else "no reply",
               font=font(FONT_BOLD, int(20 * s)), fill=FG if ms is not None else RED, anchor="lt")
        if host != name and y1 - y0 >= int(62 * s):
            d.text((x0 + p, y0 + p + int(42 * s)), ellipsize(d, host, small, width), font=small, fill=DIM, anchor="lt")
        dot = int(4 * s)
        fill = RED if ms is None else GREEN if ms < 80 else ORANGE if ms < 200 else RED
        d.ellipse((x1 - p - 2 * dot, y0 + p, x1 - p, y0 + p + 2 * dot), fill=fill)

    def render(self, w, h):
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        s = min(w / 480, h / 320)
        pad = int(8 * s)
        data = self.data
        hosts = data["hosts"] if data else [(name, host, None) for name, host, _ in self._targets()]

        if w >= h:  # latency on the left, speeds stacked on the right, hosts in a row below
            top_h = int((h - 3 * pad) * 0.7)
            left_w = int((w - 3 * pad) * 0.62)
            self._latency_tile(d, (pad, pad, pad + left_w, pad + top_h), s, data)
            sx0 = 2 * pad + left_w
            sh = (top_h - pad) / 2
            self._speed_tile(d, (sx0, pad, w - pad, pad + sh), s, True)
            self._speed_tile(d, (sx0, pad + sh + pad, w - pad, pad + top_h), s, False)
            hy0, hy1 = 2 * pad + top_h, h - pad
        else:  # portrait: latency, then the two speeds side by side, then the hosts
            big_h = int((h - 4 * pad) * 0.56)
            self._latency_tile(d, (pad, pad, w - pad, pad + big_h), s, data)
            sy0 = 2 * pad + big_h
            sh = int((h - 4 * pad) * 0.24)
            sw = (w - 3 * pad) / 2
            self._speed_tile(d, (pad, sy0, pad + sw, sy0 + sh), s, True)
            self._speed_tile(d, (2 * pad + sw, sy0, w - pad, sy0 + sh), s, False)
            hy0, hy1 = sy0 + sh + pad, h - pad
        hw = (w - pad * (len(hosts) + 1)) / len(hosts)
        for i, (name, host, ms) in enumerate(hosts):
            x0 = pad + i * (hw + pad)
            self._host_tile(d, (x0, hy0, x0 + hw, hy1), s, name, host, ms)
        return img
