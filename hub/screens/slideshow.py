# SPDX-License-Identifier: GPL-3.0-or-later
#
# Slideshow: shows the images, animated GIFs and text files (.txt) of a folder, one after the other.
# The fetch thread is the one that reads and scales the files, so render() only hands over a ready frame.

import os
import random
import re
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageSequence

from hub.screens.base import Screen, Field, font, FONT_BOLD, FONT_REGULAR
from library.log import logger

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}
TEXT_TYPES = {".txt"}
SCAN_S = 30  # seconds between two readings of the folder
MAX_FRAMES = 80  # frames kept from an animation (longer ones skip frames)
MAX_TEXT = 600  # characters shown from a text file

BG = (10, 12, 18)
FG = (236, 240, 246)
DIM = (128, 136, 152)


def natural_key(path: Path):
    """Sort key that puts 'photo 2' before 'photo 10'."""
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", path.name)]


def list_slides(folder: Path):
    return sorted((p for p in folder.iterdir() if p.suffix.lower() in IMAGE_TYPES | TEXT_TYPES and p.is_file()),
                  key=natural_key)


def fit_image(img: Image.Image, size, mode: str) -> Image.Image:
    """Scale to the frame: 'fill' crops what does not fit, 'fit' shows it all over a blurred copy."""
    w, h = size
    img = img.convert("RGB")
    if mode == "fill" or abs(img.width / img.height - w / h) < 0.02:
        return ImageOps.fit(img, size, Image.LANCZOS)
    back = ImageOps.fit(img, (max(1, w // 8), max(1, h // 8)), Image.BILINEAR).resize(size, Image.BILINEAR)
    back = Image.blend(back.filter(ImageFilter.GaussianBlur(max(2, w // 60))), Image.new("RGB", size, BG), 0.55)
    front = ImageOps.contain(img, size, Image.LANCZOS)
    back.paste(front, ((w - front.width) // 2, (h - front.height) // 2))
    return back


def wrap(d, text, fnt, max_width):
    lines = []
    for paragraph in text.splitlines():
        line = ""
        for word in paragraph.split():
            candidate = f"{line} {word}".strip()
            if line and d.textlength(candidate, font=fnt) > max_width:
                lines.append(line)
                line = word
            else:
                line = candidate
        lines.append(line)
    return lines


def text_slide(text: str, size) -> Image.Image:
    """The text centered, in the largest font that fits."""
    w, h = size
    s = min(w / 480, h / 320)
    img = Image.new("RGB", size, BG)
    d = ImageDraw.Draw(img)
    pad = int(24 * s)
    text = text.strip()[:MAX_TEXT]
    px = int(46 * s)
    while True:
        fnt = font(FONT_BOLD, px)
        lines = wrap(d, text, fnt, w - 2 * pad)
        line_h = int(px * 1.3)
        fits = len(lines) * line_h <= h - 2 * pad and all(d.textlength(l, font=fnt) <= w - 2 * pad for l in lines)
        if fits or px <= int(12 * s):
            break
        px -= max(1, int(2 * s))
    y = (h - len(lines) * line_h) / 2 + line_h / 2
    for line in lines:
        d.text((w / 2, y), line, font=fnt, fill=FG, anchor="mm")
        y += line_h
    return img


class Slide:
    def __init__(self, path, frames, durations, size):
        self.path = path
        self.frames = frames  # images already at the frame size
        self.durations = durations  # seconds of each frame
        self.total = sum(durations)
        self.size = size
        self.started = time.monotonic()

    def frame_index(self):
        if len(self.frames) < 2:
            return 0
        position = (time.monotonic() - self.started) % self.total
        for i, duration in enumerate(self.durations):
            position -= duration
            if position < 0:
                return i
        return 0


def load_slide(path: Path, size, mode: str, animate: bool) -> Slide:
    if path.suffix.lower() in TEXT_TYPES:
        return Slide(path, [text_slide(path.read_text(encoding="utf-8", errors="replace"), size)], [1.0], size)
    with Image.open(path) as img:
        count = getattr(img, "n_frames", 1)
        if count < 2 or not animate:
            img.draft("RGB", (size[0] * 2, size[1] * 2))  # JPEG: decode at a reduced size, much faster
            return Slide(path, [fit_image(ImageOps.exif_transpose(img), size, mode)], [1.0], size)
        step = -(-count // MAX_FRAMES)
        frames, durations = [], []
        for i, frame in enumerate(ImageSequence.Iterator(img)):
            ms = frame.info.get("duration") or 100
            seconds = (ms if ms >= 20 else 100) / 1000
            if i % step:
                durations[-1] += seconds  # skipped frame: its time goes to the one kept before it
                continue
            rgba = frame.convert("RGBA")
            flat = Image.new("RGB", rgba.size, BG)
            flat.paste(rgba, mask=rgba.getchannel("A"))
            frames.append(fit_image(flat, size, mode))
            durations.append(seconds)
        return Slide(path, frames, durations, size)


class SlideshowScreen(Screen):
    id = "slideshow"
    name = "Slideshow"
    refresh_s = 1
    rotation_default = False
    fields = [Field("folder", "Folder", "folder", ""),
              Field("seconds", "Seconds per slide", "int", 15),
              Field("fit", "Images", "choice", "fill",
                    choices=[("fill", "Fill the screen (crop the edges)"), ("fit", "Show the whole image")]),
              Field("shuffle", "Random order", "bool", False),
              Field("animate", "Play animated GIFs", "bool", True)]
    actions = [("previous", "Previous"), ("next", "Next")]
    help_text = ("Shows the PNG, JPG, BMP, GIF and WebP images of the folder, in name order. A .txt file becomes a "
                 "slide with its text, which is handy for a quote or a reminder.\n"
                 "New files are picked up within 30 seconds. Animated GIFs play as fast as the display allows: slow "
                 "displays skip frames, and you can turn the animation off to show only the first frame.")

    def __init__(self):
        super().__init__()
        self.size = (480, 320)  # size of the last render, used to prepare the next slide
        self.files = []
        self.bad = set()  # files that could not be opened
        self.queue = []  # slides still to show in this round
        self.history = []
        self.slide = None
        self.token = 0  # changes with each slide
        self.pending = 0  # +1 / -1 asked by the buttons
        self.next_scan = 0.0
        self.problem = "Choose a folder in the Slideshow page"

    def on_settings_changed(self, old):
        self.files, self.queue, self.history, self.slide = [], [], [], None
        self.bad = set()
        self.next_scan = 0.0

    # ------------------------------------------------------------ fetch
    def _scan(self):
        folder = (self.settings.get("folder") or "").strip().strip('"')
        if not folder:
            self.problem = "Choose a folder in the Slideshow page"
            return []
        try:
            files = [p for p in list_slides(Path(os.path.expandvars(folder)).expanduser()) if p not in self.bad]
        except OSError:
            self.problem = "Folder not found"
            return []
        self.problem = None if files else "No images in the folder"
        return files

    def _next_path(self):
        current = self.slide.path if self.slide else None
        self.queue = [p for p in self.queue if p in self.files]
        if not self.queue:
            self.queue = list(self.files)
            if self.settings.get("shuffle"):
                random.shuffle(self.queue)
                if len(self.queue) > 1 and self.queue[0] == current:
                    self.queue.append(self.queue.pop(0))
            elif current in self.queue:  # continue after the current one
                self.queue = self.queue[self.queue.index(current) + 1:] or self.queue
        return self.queue.pop(0)

    def _advance(self, step):
        while self.files:
            if step < 0 and len(self.history) > 1:
                left = self.history.pop()
                path = self.history.pop()
                # going forward again must show the slide we just left
                self.queue = [left] + [p for p in self.queue if p != left] if self.settings.get("shuffle") else []
                if path not in self.files:
                    continue
            else:
                path = self._next_path()
            try:
                slide = load_slide(path, self.size, self.settings.get("fit", "fill"),
                                   bool(self.settings.get("animate", True)))
            except Exception as e:
                logger.warning(f"[{self.name}] cannot open {path.name}: {type(e).__name__}")
                self.bad.add(path)
                self.files = [p for p in self.files if p != path]
                continue
            self.history = (self.history + [path])[-50:]
            self.slide = slide
            self.token += 1
            return
        self.slide = None
        if not self.problem:
            self.problem = "No images in the folder"

    def fetch(self):
        now = time.monotonic()
        if now >= self.next_scan:
            self.files = self._scan()
            self.next_scan = now + SCAN_S
        step, self.pending = self.pending, 0
        slide = self.slide
        seconds = max(3, int(self.settings.get("seconds") or 15))
        if slide is not None and slide.path not in self.files:
            step = step or 1
        if slide is None or step or (now - slide.started >= seconds and len(self.files) > 1):
            self._advance(step or 1)
        return {"count": len(self.files)}

    def describe_error(self, e):
        return "Failed to read the folder"

    def has_content(self):
        return self.slide is not None

    def run_action(self, action_id):
        self.pending = -1 if action_id == "previous" else 1

    def status_line(self):
        if self.problem:
            return self.problem
        slide = self.slide
        count = len(self.files)
        text = f"{count} slide{'s' if count != 1 else ''}"
        return f"{text} · showing {slide.path.name}" if slide else text

    # ------------------------------------------------------------ rendering
    def frame_key(self):
        slide = self.slide
        return (self.token, slide.frame_index()) if slide else None

    def render(self, w, h):
        self.size = (w, h)
        slide = self.slide
        if slide is not None and slide.size != (w, h):  # frame size changed: prepare this slide again
            try:
                started = slide.started
                slide = load_slide(slide.path, (w, h), self.settings.get("fit", "fill"),
                                   bool(self.settings.get("animate", True)))
                slide.started = started
                self.slide = slide
            except Exception:
                slide = None
        if slide is not None:
            return slide.frames[slide.frame_index()]
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        s = min(w / 480, h / 320)
        d.text((w // 2, h // 2 - int(14 * s)), "Slideshow", font=font(FONT_BOLD, int(24 * s)), fill=FG, anchor="mm")
        d.text((w // 2, h // 2 + int(16 * s)), self.error or self.problem or "Loading...",
               font=font(FONT_REGULAR, int(14 * s)), fill=DIM, anchor="mm")
        return img
