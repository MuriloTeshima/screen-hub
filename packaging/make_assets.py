#!/usr/bin/env python
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Builds the image assets from the artwork in res/artwork/:
#   res/icons/app/icon.ico, 64.png, 256.png   app icon (window, tray, executable, installer)
#   docs/banner.png                           README banner / GitHub social preview (1280x640)
# Run from anywhere after changing the artwork or the screenshots: python packaging/make_assets.py

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).parent.parent
ARTWORK = ROOT / "res" / "artwork"
ICONS = ROOT / "res" / "icons" / "app"
SHOTS = ROOT / "docs" / "screenshots"
FONT_BOLD = str(ROOT / "res/fonts/roboto/Roboto-Bold.ttf")
FONT_REGULAR = str(ROOT / "res/fonts/roboto/Roboto-Regular.ttf")

ICO_SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
SMALL_MAX = 64  # up to this size the cable is dropped: only the display stays readable


def square(img: Image.Image, padding: float = 0.04) -> Image.Image:
    side = int(max(img.size) * (1 + 2 * padding))
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(img, ((side - img.size[0]) // 2, (side - img.size[1]) // 2))
    return canvas


def display_only(icon: Image.Image) -> Image.Image:
    """The icon without its cable: keeps the rows where the drawing is wide (the display body)."""
    alpha = np.asarray(icon.getchannel("A")) > 24
    widths = alpha.sum(axis=1)
    rows = np.flatnonzero(widths > 0.5 * widths.max())
    body = alpha[rows[0]:rows[-1] + 1]
    cols = np.flatnonzero(body.any(axis=0))
    return square(icon.crop((int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1)))


def make_icons():
    full = Image.open(ARTWORK / "icon.png").convert("RGBA")
    small = display_only(full)
    versions = {s: (small if s <= SMALL_MAX else full).resize((s, s), Image.LANCZOS) for s in ICO_SIZES}
    versions[256].save(ICONS / "icon.ico", sizes=[(s, s) for s in ICO_SIZES],
                       append_images=[versions[s] for s in ICO_SIZES if s != 256])
    versions[64].save(ICONS / "64.png", optimize=True)
    versions[256].save(ICONS / "256.png", optimize=True)
    return small


def rounded(img: Image.Image, radius: int) -> Image.Image:
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, img.size[0] - 1, img.size[1] - 1), radius=radius, fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask)
    return out


def paste_with_shadow(canvas: Image.Image, img: Image.Image, pos, blur: int = 18):
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    shadow.paste((0, 0, 0, 170), (pos[0], pos[1] + 10), img.getchannel("A"))
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(blur)))
    canvas.alpha_composite(img, pos)


def make_banner(icon: Image.Image):
    w, h = 1280, 640
    canvas = Image.open(ARTWORK / "banner-background.jpg").convert("RGBA").resize((w, h), Image.LANCZOS)
    d = ImageDraw.Draw(canvas)

    # Left: icon, name, tagline
    left = 84
    canvas.alpha_composite(icon.resize((190, 190), Image.LANCZOS), (left - 8, 78))  # display only, no cable
    d.text((left, 330), "Screen Hub", font=ImageFont.truetype(FONT_BOLD, 76), fill=(240, 244, 250), anchor="ls")
    f_tag = ImageFont.truetype(FONT_REGULAR, 27)
    for i, line in enumerate(("Custom screens for USB-C smart screens:", "clock, weather, calendar, markets, GitHub,",
                              "PC monitor, network, Spotify, now playing,", "Steam, Discord, slideshow, Pomodoro, timer.")):
        d.text((left + 2, 372 + i * 38), line, font=f_tag, fill=(168, 180, 200), anchor="ls")

    # Right: three screenshots, stacked diagonally (back to front)
    shot_w = 380
    for name, pos in (("clock", (660, 96)), ("spotify", (810, 214)), ("pomodoro", (700, 336))):
        shot = Image.open(SHOTS / f"{name}.png").convert("RGB")
        shot = shot.resize((shot_w, shot_w * shot.size[1] // shot.size[0]), Image.LANCZOS)
        frame = Image.new("RGB", (shot.size[0] + 12, shot.size[1] + 12), (26, 30, 40))  # thin bezel
        frame.paste(shot, (6, 6))
        paste_with_shadow(canvas, rounded(frame, 16), pos)

    canvas.convert("RGB").save(ROOT / "docs" / "banner.png", optimize=True)


if __name__ == "__main__":
    make_banner(make_icons())
    print("Assets written to", ICONS, "and", ROOT / "docs" / "banner.png")
