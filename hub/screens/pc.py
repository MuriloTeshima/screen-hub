# SPDX-License-Identifier: GPL-3.0-or-later
#
# PC monitor: CPU and GPU with a 2-minute history graph, RAM, VRAM, disk and network.
# Uses psutil and nvidia-smi (if available). The CPU temperature and the GPUs that nvidia-smi does not know
# (AMD, Intel) come from LibreHardwareMonitor on Windows, when it is running with its web server on, and from
# the kernel on Linux.

import platform
import re
import shutil
import subprocess
import time
from collections import deque
from pathlib import Path

import psutil
import requests
from PIL import Image, ImageDraw

from hub import prefs
from hub.screens.base import Screen, Field, font, ellipsize, FONT_BOLD, FONT_REGULAR

HISTORY = 60  # samples kept for the graphs (60 x 2 s = 2 minutes)
MAX_DISKS = 4
TOP_PROCESSES = 6
PROCESSES_EVERY_S = 4  # reading every process costs more than the other sensors
SKIPPED_FILESYSTEMS = {"", "squashfs", "tmpfs", "devtmpfs", "overlay", "autofs", "efivarfs", "vfat"}
SKIPPED_MOUNTS = ("/snap", "/boot", "/run", "/System/Volumes", "/private/var", "/var/lib/docker")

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


LHM_RETRY_S = 60  # seconds before looking for LibreHardwareMonitor again
LHM_HARDWARE = {"cpu.png": "cpu", "nvidia.png": "gpu", "ati.png": "gpu", "intel.png": "igpu"}
LHM_GROUPS = {"temperature.png": "Temperature", "load.png": "Load"}  # versions that do not send "Type"


def short_gpu_name(name: str) -> str:
    for word in ("NVIDIA ", "GeForce ", "AMD ", "Intel(R) ", "(TM)", "(R)"):
        name = name.replace(word, "")
    return name.strip()


def lhm_number(sensor):
    """Value of a sensor: the raw number, or the one in the text ("45,0 °C") on older versions."""
    value = sensor.get("RawValue")
    if isinstance(value, (int, float)) and value == value:  # not NaN
        return float(value)
    found = re.search(r"-?\d+(?:[.,]\d+)?", str(sensor.get("Value") or ""))
    return float(found.group().replace(",", ".")) if found else None


def lhm_megabytes(sensor):
    value = lhm_number(sensor)
    if value is None:
        return None
    text = str(sensor.get("Value") or "")
    return value * 1024 if sensor.get("Type") == "Data" or "GB" in text and sensor.get("Type") is None else value


def lhm_walk(node, hardware=None, group=None):
    """Yields (kind of hardware, hardware node, sensor type, sensor node) for the sensors of CPUs and GPUs."""
    image = str(node.get("ImageURL") or "").rsplit("/", 1)[-1]
    children = node.get("Children") or []
    if "HardwareId" in node or image in LHM_HARDWARE and children:
        kind = LHM_HARDWARE.get(image)
        if kind == "cpu" and "cpu" not in str(node.get("HardwareId", "cpu")).lower():
            kind = None  # the CPU picture is also what unknown hardware gets
        hardware, group = (kind, node) if kind else None, None
    elif children:
        group = LHM_GROUPS.get(image, group)
    elif hardware:
        yield hardware[0], hardware[1], node.get("Type") or group, node
    for child in children:
        yield from lhm_walk(child, hardware, group)


def pick(sensors, names):
    """Value of the first sensor with one of the names (in order of preference), else of the first sensor."""
    for name in names:
        for text, value in sensors:
            if text == name:
                return value
    return sensors[0][1] if sensors else None


def read_lhm(tree):
    """CPU temperature and first GPU out of LibreHardwareMonitor's data.json: {"cpu_temp", "gpu"}."""
    cpu_temps, gpus = [], {}
    for kind, hardware, sensor_type, sensor in lhm_walk(tree):
        text = str(sensor.get("Text") or "")
        if kind == "cpu":
            value = lhm_number(sensor)
            if sensor_type == "Temperature" and value is not None and "distance" not in text.lower():
                cpu_temps.append((text, value))
            continue
        gpu = gpus.setdefault(id(hardware), {"kind": kind, "name": str(hardware.get("Text") or "GPU"), "load": [],
                                             "temp": [], "used": [], "total": []})
        if sensor_type in ("Load", "Temperature"):
            value = lhm_number(sensor)
            if value is not None:
                gpu["load" if sensor_type == "Load" else "temp"].append((text, value))
        elif "Memory" in text and ("Used" in text or "Total" in text) and "Shared" not in text:
            value = lhm_megabytes(sensor)
            if value is not None:
                gpu["used" if "Used" in text else "total"].append((text, value))
    cpu_temp = pick(cpu_temps, ("CPU Package", "Core (Tctl/Tdie)", "Core Average", "Core Max"))
    found = sorted(gpus.values(), key=lambda g: g["kind"] != "gpu")  # a dedicated GPU before an integrated one
    gpu = None
    if found:
        g = found[0]
        load = pick(g["load"], ("GPU Core", "D3D 3D"))
        if load is not None:
            gpu = {"name": short_gpu_name(g["name"]), "load": load, "temp": pick(g["temp"], ("GPU Core",)),
                   "vram_used": pick(g["used"], ("GPU Memory Used", "D3D Dedicated Memory Used")) or 0.0,
                   "vram_total": pick(g["total"], ("GPU Memory Total", "D3D Dedicated Memory Total")) or 0.0}
    return {"cpu_temp": cpu_temp, "gpu": gpu}


def read_cpu_temp():
    """CPU temperature from the kernel sensors (Linux), or None."""
    sensors = getattr(psutil, "sensors_temperatures", None)
    temps = sensors() if sensors else {}
    for chip in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz"):
        entries = temps.get(chip)
        if entries:
            best = next((e for e in entries if e.label.startswith(("Package", "Tctl", "Tdie"))), entries[0])
            return float(best.current)
    return None


def read_sysfs_gpu(root=Path("/sys/class/drm")):
    """First GPU that reports its load in sysfs (AMD on Linux), or None."""
    for card in sorted(root.glob("card[0-9]")):
        device = card / "device"
        try:
            load = float((device / "gpu_busy_percent").read_text())
        except (OSError, ValueError):
            continue

        def number(path, scale):
            try:
                return float(path.read_text()) / scale
            except (OSError, ValueError):
                return None

        temp = next((v for v in (number(f, 1000) for f in sorted(device.glob("hwmon/hwmon*/temp1_input")))
                     if v is not None), None)
        return {"name": "Radeon", "load": load, "temp": temp,
                "vram_used": number(device / "mem_info_vram_used", 1024 * 1024) or 0.0,
                "vram_total": number(device / "mem_info_vram_total", 1024 * 1024) or 0.0}
    return None


def mix(color, bg, k):
    return tuple(int(c * k + b * (1 - k)) for c, b in zip(color, bg))


def read_disks(partitions=None, usage=None):
    """Name, used and total bytes and % of the disks with files of the user (no system or virtual volumes)."""
    partitions = psutil.disk_partitions(all=False) if partitions is None else partitions
    usage = usage or psutil.disk_usage
    disks, seen = [], set()
    for part in partitions:
        mount = part.mountpoint
        if (part.fstype.lower() in SKIPPED_FILESYSTEMS or "cdrom" in part.opts or part.device in seen
                or part.device.startswith("/dev/loop") or mount.startswith(SKIPPED_MOUNTS)):
            continue
        try:
            space = usage(mount)
        except OSError:  # e.g. an empty card reader
            continue
        if not space.total:
            continue
        seen.add(part.device)
        name = mount.rstrip("\\/") or "/"
        disks.append({"name": name if len(name) <= 3 else name.rsplit("/", 1)[-1], "used": space.used,
                      "total": space.total, "free": space.free, "pct": space.percent})
    return disks[:MAX_DISKS]


def process_name(name: str) -> str:
    return name[:-4] if name.lower().endswith(".exe") else name


class ProcessSampler:
    """CPU and memory per program (the processes of a program are added up), between two readings."""

    def __init__(self):
        self.last = {}  # pid -> CPU seconds used so far
        self.last_at = None

    def read(self, processes=None, now=None, cores=None):
        """({name: % of the whole CPU}, {name: bytes of memory}); the CPU part is None on the first reading."""
        now = time.monotonic() if now is None else now
        cores = cores or psutil.cpu_count() or 1
        if processes is None:
            processes = (p.info for p in psutil.process_iter(["pid", "name", "cpu_times", "memory_info"]))
        seconds, cpu, memory = {}, {}, {}
        elapsed = now - self.last_at if self.last_at is not None else None
        for info in processes:
            name, times, mem = info.get("name"), info.get("cpu_times"), info.get("memory_info")
            if not name or info.get("pid") == 0:  # pid 0 is the idle time on Windows
                continue
            name = process_name(name)
            if mem is not None:
                memory[name] = memory.get(name, 0) + mem.rss
            if times is not None:
                used = times.user + times.system
                seconds[info["pid"]] = used
                before = self.last.get(info["pid"])
                if elapsed and before is not None and used >= before:
                    cpu[name] = cpu.get(name, 0.0) + 100 * (used - before) / elapsed / cores
        self.last, self.last_at = seconds, now
        return (cpu if elapsed else None), memory


def top(values: dict, count: int):
    return sorted(values.items(), key=lambda item: item[1], reverse=True)[:count]


class PcScreen(Screen):
    id = "pc"
    name = "PC monitor"
    refresh_s = 2
    fields = [Field("view", "Show", "choice", "overview",
                    choices=[("overview", "Overview"), ("details", "Disks and processes"), ("both", "Both, taking turns")]),
              Field("page_seconds", "Seconds per page", "int", 10, when=("view", ("both",))),
              Field("lhm_port", "Sensor port", "int", 8085)]
    actions = [("page", "Other page")]
    help_text = ("NVIDIA GPUs are read directly. For the CPU temperature and for AMD or Intel GPUs on Windows, install "
                 "LibreHardwareMonitor, keep it running and turn on Options > Remote Web Server > Run. Change the sensor "
                 "port here only if you changed it there.")

    def __init__(self):
        super().__init__()
        self.session = requests.Session()
        self.lhm_ok = False
        self.lhm_retry_at = 0.0
        psutil.cpu_percent(interval=None)  # first call always returns 0
        self.last_net = None
        self.gpu_available = True
        self.cpu_hist = deque(maxlen=HISTORY)
        self.gpu_hist = deque(maxlen=HISTORY)
        self.flipped = False  # "Other page" was pressed
        self.sampler = ProcessSampler()
        self.details = None  # disks and processes, read only while their page can be shown
        self.details_at = 0.0

    def on_settings_changed(self, old):
        self.lhm_retry_at = 0.0
        self.flipped = False

    def page(self) -> int:
        """0: overview, 1: disks and processes."""
        view = self.settings.get("view")
        if view == "both":
            turn = int(time.monotonic() // max(3, int(self.settings.get("page_seconds") or 10))) % 2
        else:
            turn = 1 if view == "details" else 0
        return turn ^ int(self.flipped)

    def frame_key(self):
        return self.page()

    def run_action(self, action_id):
        self.flipped = not self.flipped

    def _read_details(self, now):
        if self.settings.get("view") == "overview" and not self.flipped:
            self.details = None  # not shown: do not spend time on it
            self.sampler = ProcessSampler()
            return
        if self.details is not None and now - self.details_at < PROCESSES_EVERY_S:
            return
        try:
            cpu, memory = self.sampler.read()
            self.details = {"disks": read_disks(), "cpu": None if cpu is None else top(cpu, TOP_PROCESSES),
                            "memory": top(memory, TOP_PROCESSES)}
            self.details_at = now
        except Exception:
            self.details = None

    def _read_lhm(self):
        """Data from LibreHardwareMonitor, or None when it is not running (looked for again later)."""
        if time.monotonic() < self.lhm_retry_at:
            return None
        try:
            port = int(self.settings.get("lhm_port") or 8085)
            r = self.session.get(f"http://127.0.0.1:{port}/data.json", timeout=(0.4, 1.5))
            r.raise_for_status()
            self.lhm_ok = True
            return read_lhm(r.json())
        except Exception:
            self.lhm_ok = False
            self.lhm_retry_at = time.monotonic() + LHM_RETRY_S
            return None

    def status_line(self):
        if platform.system() != "Windows":
            return ""
        return "LibreHardwareMonitor: connected" if self.lhm_ok else "LibreHardwareMonitor: not found"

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
        if platform.system() == "Windows":
            lhm = self._read_lhm() or {}
            cpu_temp = lhm.get("cpu_temp")
            gpu = gpu or lhm.get("gpu")
        else:
            cpu_temp = read_cpu_temp()
            gpu = gpu or read_sysfs_gpu()

        self.cpu_hist.append(cpu)
        if gpu:
            self.gpu_hist.append(gpu["load"])
        self._read_details(now)
        return {"details": self.details,
                "cpu": cpu, "freq": freq.current if freq else None, "cores": psutil.cpu_count(),
                "mem_used": mem.used, "mem_total": mem.total, "mem_pct": mem.percent,
                "disk_used": disk.used, "disk_total": disk.total, "disk_pct": disk.percent,
                "down": down, "up": up, "gpu": gpu, "cpu_temp": cpu_temp,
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

    @staticmethod
    def _bar(d, box, pct, color, s):
        x0, y0, x1, y1 = box
        d.rounded_rectangle(box, radius=int(2 * s), fill=TRACK)
        fill_w = (x1 - x0) * max(0.0, min(100.0, pct)) / 100
        if fill_w >= y1 - y0:
            d.rounded_rectangle((x0, y0, x0 + fill_w, y1), radius=int(2 * s), fill=color)

    def _disk_tile(self, d, box, s, disk):
        x0, y0, x1, y1 = box
        d.rounded_rectangle(box, radius=int(8 * s), fill=TILE)
        p = int(8 * s)
        d.text((x0 + p, y0 + p), ellipsize(d, disk["name"], font(FONT_BOLD, int(13 * s)), (x1 - x0) * 0.4),
               font=font(FONT_BOLD, int(13 * s)), fill=FG, anchor="lt")
        d.text((x1 - p, y0 + p + int(1 * s)), f"{disk['pct']:.0f}%", font=font(FONT_BOLD, int(13 * s)),
               fill=RED if disk["pct"] >= 90 else DIM, anchor="rt")
        f_sub = font(FONT_REGULAR, int(11 * s))
        d.text((x0 + p, y0 + p + int(21 * s)), ellipsize(d, f"{human_bytes(disk['free'])} free", f_sub, x1 - x0 - 2 * p),
               font=f_sub, fill=FG, anchor="lt")
        d.text((x0 + p, y0 + p + int(36 * s)), ellipsize(d, f"of {human_bytes(disk['total'])}", f_sub, x1 - x0 - 2 * p),
               font=f_sub, fill=DIM, anchor="lt")
        self._bar(d, (x0 + p, y1 - p - int(5 * s), x1 - p, y1 - p), disk["pct"], RED if disk["pct"] >= 90 else ORANGE, s)

    def _process_tile(self, d, box, s, title, rows, color, waiting):
        """rows: (name, text of the value, 0-100 for the bar)."""
        x0, y0, x1, y1 = box
        d.rounded_rectangle(box, radius=int(8 * s), fill=TILE)
        p = int(8 * s)
        d.text((x0 + p, y0 + p), title, font=font(FONT_BOLD, int(11 * s)), fill=DIM, anchor="lt")
        top_y = y0 + p + int(17 * s)
        if not rows:
            d.text((x0 + p, top_y + int(4 * s)), waiting, font=font(FONT_REGULAR, int(12 * s)), fill=DIM, anchor="lt")
            return
        rows = rows[:max(1, int((y1 - p - top_y) // max(1, int(22 * s))))]  # as many as fit
        row_h = min(int(27 * s), (y1 - p - top_y) / len(rows))
        f_name, f_value = font(FONT_REGULAR, int(13 * s)), font(FONT_BOLD, int(12 * s))
        for i, (name, value, pct) in enumerate(rows):
            y = top_y + i * row_h
            value_w = d.textlength(value, font=f_value)
            d.text((x1 - p, y), value, font=f_value, fill=FG, anchor="rt")
            d.text((x0 + p, y), ellipsize(d, name, f_name, x1 - x0 - 2 * p - value_w - int(8 * s)), font=f_name,
                   fill=FG, anchor="lt")
            self._bar(d, (x0 + p, y + int(17 * s), x1 - p, y + int(20 * s)), pct, color, s)

    def _render_details(self, d, w, h, s, pad, data):
        details = data.get("details")
        if not details:
            d.text((w // 2, h // 2), "Reading disks and processes...", font=font(FONT_BOLD, int(16 * s)), fill=DIM,
                   anchor="mm")
            return
        disks = details["disks"]
        # Bars compare the programs with each other (a busy program rarely uses 100 % of a many-core CPU)
        peak = max([value for _, value in details["cpu"] or []] + [10.0])
        cpu = [(name, f"{value:.1f}%", 100 * value / peak) for name, value in details["cpu"] or []]
        peak = max([value for _, value in details["memory"]] + [1])
        memory = [(name, human_bytes(value), 100 * value / peak) for name, value in details["memory"]]
        tiles = [("TOP CPU", cpu, prefs.accent(BLUE), "Measuring..."), ("TOP MEMORY", memory, PURPLE, "")]
        if w >= h:  # disks in a row on top, the two lists side by side below
            top_h = int(78 * s) if disks else 0
            if disks:
                dw = (w - pad * (len(disks) + 1)) / len(disks)
                for i, disk in enumerate(disks):
                    x0 = pad + i * (dw + pad)
                    self._disk_tile(d, (x0, pad, x0 + dw, pad + top_h), s, disk)
            y0 = pad + top_h + (pad if disks else 0)
            tw = (w - 3 * pad) / 2
            for i, tile in enumerate(tiles):
                x0 = pad + i * (tw + pad)
                self._process_tile(d, (x0, y0, x0 + tw, h - pad), s, *tile)
        else:  # portrait: disks two per row, then one list above the other
            y = pad
            dw = (w - 3 * pad) / 2
            for i, disk in enumerate(disks):
                r, c = divmod(i, 2)
                x0 = pad + c * (dw + pad)
                self._disk_tile(d, (x0, pad + r * (int(78 * s) + pad), x0 + dw, pad + r * (int(78 * s) + pad) + int(78 * s)),
                                s, disk)
            y += ((len(disks) + 1) // 2) * (int(78 * s) + pad)
            th = (h - y - 2 * pad) / 2
            for i, tile in enumerate(tiles):
                y0 = y + i * (th + pad)
                self._process_tile(d, (pad, y0, w - pad, y0 + th), s, *tile)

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

        if self.page() == 1:
            self._render_details(d, w, h, s, pad, data)
            return img

        gpu = data["gpu"]
        cpu_sub = [prefs.temp(data['cpu_temp'], unit=True)] if data.get("cpu_temp") is not None else []
        if data["freq"]:
            cpu_sub.append(f"{data['freq'] / 1000:.2f} GHz")
        if len(cpu_sub) < 2 or not gpu:  # the three do not fit in half the width
            cpu_sub.append(f"{data['cores']} threads")
        big = [("CPU", f"{data['cpu']:.0f}%", " · ".join(cpu_sub), data["cpu_hist"], prefs.accent(BLUE))]
        if gpu:
            gpu_sub = ([prefs.temp(gpu['temp'], unit=True)] if gpu["temp"] is not None else []) + [gpu["name"]]
            big.append(("GPU", f"{gpu['load']:.0f}%", " · ".join(gpu_sub), data["gpu_hist"], GREEN))

        small = [("RAM", f"{data['mem_pct']:.0f}%", f"{human_bytes(data['mem_used'])} / {human_bytes(data['mem_total'])}",
                  data["mem_pct"], PURPLE)]
        if gpu and gpu["vram_total"]:
            vram_pct = 100 * gpu["vram_used"] / gpu["vram_total"]
            small.append(("VRAM", f"{vram_pct:.0f}%", f"{gpu['vram_used'] / 1024:.1f} / {gpu['vram_total'] / 1024:.1f} GB",
                          vram_pct, CYAN))
        elif gpu and gpu["vram_used"]:  # the total is unknown
            small.append(("VRAM", f"{gpu['vram_used'] / 1024:.1f} GB", "in use", None, CYAN))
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
