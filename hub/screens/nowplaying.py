# SPDX-License-Identifier: GPL-3.0-or-later
#
# Shared "now playing" screen: album art, title, artist, album and progress bar. Subclasses only fetch.
#
# self.data is {"item": None} when nothing is playing, or {"item": {...}} with:
#   id, title, subtitle, album, playing (bool), art (PIL image or None),
#   progress (ms at the time of the fetch), duration (ms; 0 or None when unknown: no progress bar),
#   source (optional player name shown next to the state)

import time

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from hub import prefs
from hub.screens.base import Screen, font, ellipsize, FONT_BOLD, FONT_REGULAR

BG = (12, 12, 14)
FG = (245, 245, 245)
DIM = (175, 175, 182)
TRACK = (80, 80, 86)


class NowPlayingScreen(Screen):
    def has_content(self):
        return bool((self.data or {}).get("item"))

    accent = (110, 190, 255)  # state label, progress bar, placeholder

    def __init__(self):
        super().__init__()
        self.fetched_at = time.monotonic()  # set by fetch(): the progress keeps moving between two fetches

    def _progress(self, item):
        ms = item["progress"]
        if item["playing"]:
            ms += (time.monotonic() - self.fetched_at) * 1000
        return max(0, min(ms, item["duration"]))

    def frame_key(self):
        item = (self.data or {}).get("item")
        if not item or not item["playing"] or not item.get("duration"):
            return None
        return int(self._progress(item) / 1000)

    # ------------------------------------------------------------ rendering
    def render(self, w, h):
        s = min(w / 480, h / 320)
        item = (self.data or {}).get("item")
        accent = prefs.accent(self.accent)
        if not item:
            img = Image.new("RGB", (w, h), BG)
            d = ImageDraw.Draw(img)
            d.ellipse((w // 2 - int(30 * s), h // 2 - int(70 * s), w // 2 + int(30 * s), h // 2 - int(10 * s)),
                      fill=accent)
            msg = self.error or ("Nothing playing" if self.data else "Loading...")
            f = font(FONT_BOLD, int(20 * s))
            d.text((w // 2, h // 2 + int(25 * s)), ellipsize(d, msg, f, w - 20), font=f, fill=DIM, anchor="mm")
            return img

        # Background: blurred and darkened album art
        art = item["art"]
        if art:
            side = max(w, h)
            bg = art.resize((side, side)).crop(((side - w) // 2, (side - h) // 2, (side - w) // 2 + w,
                                                (side - h) // 2 + h))
            bg = ImageEnhance.Brightness(bg.filter(ImageFilter.GaussianBlur(int(24 * s)))).enhance(0.35)
            img = bg
        else:
            img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        pad = int(16 * s)
        landscape = w >= h

        # Album art
        art_size = int(h - 2 * pad - int(48 * s)) if landscape else int(w - 2 * pad)
        art_size = min(art_size, int(w * 0.5)) if landscape else min(art_size, int(h * 0.5))
        ax, ay = pad, pad
        if art:
            img.paste(art.resize((art_size, art_size)), (ax, ay))
        else:
            d.rectangle((ax, ay, ax + art_size, ay + art_size), fill=(40, 40, 46))

        # Texts
        if landscape:
            tx, ty, tw = ax + art_size + int(16 * s), ay + int(8 * s), w - (ax + art_size + int(16 * s)) - pad
        else:
            tx, ty, tw = pad, ay + art_size + int(14 * s), w - 2 * pad
        header = "NOW PLAYING" if item["playing"] else "PAUSED"
        if item.get("source"):
            header += f"  ·  {item['source'].upper()}"
        f_header = font(FONT_BOLD, int(12 * s))
        d.text((tx, ty), ellipsize(d, header, f_header, tw), font=f_header,
               fill=accent if item["playing"] else DIM, anchor="lt")
        ty += int(24 * s)
        f_title = font(FONT_BOLD, int(24 * s))
        words, line, lines = item["title"].split(), "", []
        for word in words:  # wrap the title on up to 2 lines
            candidate = f"{line} {word}".strip()
            if d.textlength(candidate, font=f_title) <= tw or not line:
                line = candidate
            else:
                lines.append(line)
                line = word
        lines.append(line)
        if len(lines) > 2:
            lines = [lines[0], " ".join(lines[1:])]
        for ln in lines:
            d.text((tx, ty), ellipsize(d, ln, f_title, tw), font=f_title, fill=FG, anchor="lt")
            ty += int(30 * s)
        ty += int(4 * s)
        d.text((tx, ty), ellipsize(d, item["subtitle"], font(FONT_REGULAR, int(17 * s)), tw),
               font=font(FONT_REGULAR, int(17 * s)), fill=FG, anchor="lt")
        ty += int(24 * s)
        d.text((tx, ty), ellipsize(d, item["album"], font(FONT_REGULAR, int(14 * s)), tw),
               font=font(FONT_REGULAR, int(14 * s)), fill=DIM, anchor="lt")

        # Progress bar (not every player reports a duration)
        if not item.get("duration"):
            return img
        prog = self._progress(item)
        by = h - pad - int(22 * s)
        bh = max(3, int(5 * s))
        d.rounded_rectangle((pad, by, w - pad, by + bh), radius=bh // 2, fill=TRACK)
        fill_w = (w - 2 * pad) * prog / item["duration"]
        if fill_w > bh:
            d.rounded_rectangle((pad, by, pad + fill_w, by + bh), radius=bh // 2, fill=accent)

        def mmss(ms):
            sec = int(ms / 1000)
            return f"{sec // 60}:{sec % 60:02d}"

        f_time = font(FONT_REGULAR, int(12 * s))
        d.text((pad, by + int(10 * s)), mmss(prog), font=f_time, fill=DIM, anchor="lt")
        d.text((w - pad, by + int(10 * s)), mmss(item["duration"]), font=f_time, fill=DIM, anchor="rt")
        return img
