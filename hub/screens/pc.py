# SPDX-License-Identifier: GPL-3.0-or-later
#
# PC monitor: CPU and GPU (NVIDIA) with a 2-minute history graph, RAM, VRAM, disk and network.
# Uses psutil and nvidia-smi (if available).

import platform
import shutil
import subprocess
import time
from collections import deque
from pathlib import Path

import psutil
from PIL import Image, ImageDraw

from hub.screens.base import Screen, font, ellipsize, FONT_BOLD, FONT_REGULAR

HISTORY = 60  # samples kept for the graphs (60 x 2 s = 2 minutes)

BG = (10, 12, 18)
TILE = (22, 26, 36)
FG = (236, 240, 246)
DIM = (128, 136, 152)
TRACK = (44, 50, 64)
BLUE = (88, 166, 255)
GREEN = (63, 200, 120)
PURPLE = (170, 120, 250)
ORANGE = (250, 160, 60)
CYAN = (60, 210, 220)
RED = (245, 85, 85)


def human_bytes(n: float, suffix="B") -> str:
    for unit in ("", "K", "M", "G", "T"):
        if abs(n) < 1024:
            return f"{n:.1f} {unit}{suffix}" if unit else f"{n:.0f} {suffix}"
        n /= 1024
    return f"{n:.1f} P{suffix}"


def read_nvidia():
    """Name, load %, temperature, VRAM used/total (MiB) of the first NVIDIA GPU, or None."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if platform.system() == "Windows" else {}
    out = subprocess.run([exe, "--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total",
                          "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5, **kwargs)
    if out.returncode != 0 or not out.stdout.strip():
        return None
    name, load, temp, used, total = [v.strip() for v in out.stdout.strip().splitlines()[0].split(",")]
    return {"name": name.replace("NVIDIA ", "").replace("GeForce ", ""), "load": float(load), "temp": float(temp),
            "vram_used": float(used), "vram_total": float(total)}


def mix(color, bg, k):
    return tuple(int(c * k + b * (1 - k)) for c, b in zip(color, bg))


class PcScreen(Screen):
    id = "pc"
    name = "PC monitor"
    refresh_s = 2

    def __init__(self):
        super().__init__()
        psutil.cpu_percent(interval=None)  # first call always returns 0
        self.last_net = None
        self.gpu_available = True
        self.cpu_hist = deque(maxlen=HISTORY)
        self.gpu_hist = deque(maxlen=HISTORY)

    def fetch(self):
        cpu = psutil.cpu_percent(interval=None)
        freq = psutil.cpu_freq()
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage(Path.home().anchor or "/")

        net = psutil.net_io_counters()
        now = time.monotonic()
        down = up = 0.0
        if self.last_net:
            t0, prev = self.last_net
            dt = max(0.1, now - t0)
            down, up = (net.bytes_recv - prev.bytes_recv) / dt, (net.bytes_sent - prev.bytes_sent) / dt
        self.last_net = (now, net)

        gpu = None
        if self.gpu_available:
            try:
                gpu = read_nvidia()
            except Exception:
                gpu = None
            self.gpu_available = gpu is not None

        self.cpu_hist.append(cpu)
        if gpu:
            self.gpu_hist.append(gpu["load"])
        return {"cpu": cpu, "freq": freq.current if freq else None, "cores": psutil.cpu_count(),
                "mem_used": mem.used, "mem_total": mem.total, "mem_pct": mem.percent,
                "disk_used": disk.used, "disk_total": disk.total, "disk_pct": disk.percent,
                "down": down, "up": up, "gpu": gpu,
                "cpu_hist": list(self.cpu_hist), "gpu_hist": list(self.gpu_hist)}

    def describe_error(self, e):
        return "Failed to read sensors"

    # ------------------------------------------------------------ rendering
    @staticmethod
    def _graph(d, box, values, color):
        """Area graph of 0-100 values, newest on the right, scrolling in from the right."""
        x0, y0, x1, y1 = box
        if len(values) < 2:
            return
        step = (x1 - x0) / (HISTORY - 1)
        start = x1 - step * (len(values) - 1)
        pts = [(start + i * step, y1 - (y1 - y0) * max(0.0, min(100.0, v)) / 100) for i, v in enumerate(values)]
        d.polygon(pts + [(x1, y1), (start, y1)], fill=mix(color, TILE, 0.25))
        d.line(pts, fill=color, width=2, joint="curve")

    def _big_tile(self, d, box, s, title, value, sub, history, color):
        x0, y0, x1, y1 = box
        d.rounded_rectangle(box, radius=int(8 * s), fill=TILE)
        p = int(10 * s)
        d.text((x0 + p, y0 + p), title, font=font(FONT_BOLD, int(13 * s)), fill=DIM, anchor="lt")
        d.text((x1 - p, y0 + p), ellipsize(d, sub, font(FONT_REGULAR, int(12 * s)), (x1 - x0) * 0.65),
               font=font(FONT_REGULAR, int(12 * s)), fill=DIM, anchor="rt")
        gy0 = y0 + p + int(52 * s)
        for k in (1, 2, 3):  # grid at 25 / 50 / 75 %
            gy = gy0 + (y1 - p - gy0) * k / 4
            d.line((x0 + p, gy, x1 - p, gy), fill=mix(DIM, TILE, 0.15), width=1)
        self._graph(d, (x0 + p, gy0, x1 - p, y1 - p), history, color)
        d.text((x0 + p, y0 + p + int(18 * s)), value, font=font(FONT_BOLD, int(34 * s)), fill=FG, anchor="lt")

    def _small_tile(self, d, box, s, title, value, sub, pct, color):
        x0, y0, x1, y1 = box
        d.rounded_rectangle(box, radius=int(8 * s), fill=TILE)
        p = int(8 * s)
        d.text((x0 + p, y0 + p), title, font=font(FONT_BOLD, int(11 * s)), fill=DIM, anchor="lt")
        d.text((x0 + p, y0 + p + int(16 * s)), value, font=font(FONT_BOLD, int(20 * s)), fill=FG, anchor="lt")
        d.text((x0 + p, y0 + p + int(42 * s)), ellipsize(d, sub, font(FONT_REGULAR, int(11 * s)), x1 - x0 - 2 * p),
               font=font(FONT_REGULAR, int(11 * s)), fill=DIM, anchor="lt")
        if pct is not None:
            by = y1 - p - int(5 * s)
            d.rounded_rectangle((x0 + p, by, x1 - p, by + int(5 * s)), radius=int(2 * s), fill=TRACK)
            fill_w = (x1 - x0 - 2 * p) * max(0.0, min(100.0, pct)) / 100
            if fill_w >= int(5 * s):
                d.rounded_rectangle((x0 + p, by, x0 + p + fill_w, by + int(5 * s)), radius=int(2 * s),
                                    fill=RED if pct >= 90 else color)

    def render(self, w, h):
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        s = min(w / 480, h / 320)
        pad = int(8 * s)
        data = self.data
        if not data:
            d.text((w // 2, h // 2), self.error or "Reading sensors...", font=font(FONT_BOLD, int(20 * s)), fill=DIM,
                   anchor="mm")
            return img

        gpu = data["gpu"]
        big = [("CPU", f"{data['cpu']:.0f}%",
                f"{data['freq'] / 1000:.2f} GHz · {data['cores']} threads" if data["freq"] else f"{data['cores']} threads",
                data["cpu_hist"], BLUE)]
        if gpu:
            big.append(("GPU", f"{gpu['load']:.0f}%", f"{gpu['temp']:.0f}°C · {gpu['name']}", data["gpu_hist"], GREEN))

        small = [("RAM", f"{data['mem_pct']:.0f}%", f"{human_bytes(data['mem_used'])} / {human_bytes(data['mem_total'])}",
                  data["mem_pct"], PURPLE)]
        if gpu:
            vram_pct = 100 * gpu["vram_used"] / gpu["vram_total"] if gpu["vram_total"] else 0
            small.append(("VRAM", f"{vram_pct:.0f}%", f"{gpu['vram_used'] / 1024:.1f} / {gpu['vram_total'] / 1024:.1f} GB",
                          vram_pct, CYAN))
        small.append(("DISK", f"{data['disk_pct']:.0f}%",
                      f"{human_bytes(data['disk_used'], '')} / {human_bytes(data['disk_total'])}", data["disk_pct"],
                      ORANGE))
        small.append(("NETWORK", human_bytes(data["down"], "B/s"), f"upload {human_bytes(data['up'], 'B/s')}", None, CYAN))

        landscape = w >= h
        if landscape:  # big tiles side by side on top, small tiles in a row below
            top_h = int((h - 3 * pad) * 0.62)
            bw = (w - pad * (len(big) + 1)) / len(big)
            for i, t in enumerate(big):
                x0 = pad + i * (bw + pad)
                self._big_tile(d, (x0, pad, x0 + bw, pad + top_h), s, *t)
            sy = 2 * pad + top_h
            sw = (w - pad * (len(small) + 1)) / len(small)
            for i, t in enumerate(small):
                x0 = pad + i * (sw + pad)
                self._small_tile(d, (x0, sy, x0 + sw, h - pad), s, *t)
        else:  # portrait: big tiles stacked, small tiles in a 2-column grid
            big_h = int((h - pad) * 0.6 / len(big)) - pad
            y = pad
            for t in big:
                self._big_tile(d, (pad, y, w - pad, y + big_h), s, *t)
                y += big_h + pad
            rows = (len(small) + 1) // 2
            sh = (h - y - pad * rows) / rows
            sw = (w - 3 * pad) / 2
            for i, t in enumerate(small):
                r, c = divmod(i, 2)
                x0, y0 = pad + c * (sw + pad), y + r * (sh + pad)
                self._small_tile(d, (x0, y0, x0 + sw, y0 + sh), s, *t)
        return img
