# SPDX-License-Identifier: GPL-3.0-or-later
#
# "Now playing" from the operating system: whatever app is playing (music player, browser, video...),
# with no account or setup.
#   Windows: system media session (the one behind the volume flyout and the media keys)
#   Linux:   MPRIS through the playerctl command, when installed
#   macOS:   not supported (no public API)

import asyncio
import io
import platform
import shutil
import subprocess
import time
import urllib.parse
from datetime import datetime, timezone

import requests
from PIL import Image

from hub.screens.nowplaying import NowPlayingScreen

# Friendly names for the app ids reported by Windows
KNOWN_APPS = {"spotify": "Spotify", "chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "brave": "Brave",
              "opera": "Opera", "vlc": "VLC", "zunemusic": "Media Player", "zunevideo": "Movies & TV",
              "itunes": "iTunes", "applemusic": "Apple Music", "foobar2000": "foobar2000", "musicbee": "MusicBee",
              "aimp": "AIMP", "tidal": "TIDAL", "deezer": "Deezer"}
PLAYERCTL_FORMAT = "{{status}}\t{{title}}\t{{artist}}\t{{album}}\t{{mpris:length}}\t{{position}}\t{{mpris:artUrl}}\t{{playerName}}"


class Unsupported(Exception):
    pass


def app_name(app_id: str) -> str:
    key = (app_id or "").lower()
    return next((name for part, name in KNOWN_APPS.items() if part in key), "")


def square(img: Image.Image) -> Image.Image:
    """Center crop: video thumbnails are 16:9 and the screen draws a square cover."""
    w, h = img.size
    side = min(w, h)
    return img.crop(((w - side) // 2, (h - side) // 2, (w - side) // 2 + side, (h - side) // 2 + side))


class MediaScreen(NowPlayingScreen):
    id = "media"
    name = "Now playing"
    refresh_s = 2
    rotation_default = False

    def __init__(self):
        super().__init__()
        self.art_cache = (None, None)  # (track key, PIL image or None)

    def fetch(self):
        system = platform.system()
        if system == "Windows":
            item = asyncio.run(self._read_windows())
        elif system == "Linux":
            item = self._read_playerctl()
        else:
            raise Unsupported()
        self.fetched_at = time.monotonic()
        return {"item": item}

    def describe_error(self, e):
        if isinstance(e, (Unsupported, ImportError)):
            return "Not available on this system"
        return "Could not read the media player"

    def _cached_art(self, key):
        return self.art_cache[1] if self.art_cache[0] == key else None

    # ------------------------------------------------------------ Windows
    async def _read_windows(self):
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as SessionManager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus)

        manager = await SessionManager.request_async()
        session = manager.get_current_session()
        if session is None:
            return None
        props = await session.try_get_media_properties_async()
        if not props.title:
            return None
        playing = session.get_playback_info().playback_status == PlaybackStatus.PLAYING

        timeline = session.get_timeline_properties()
        duration = (timeline.end_time - timeline.start_time).total_seconds() * 1000
        progress = (timeline.position - timeline.start_time).total_seconds() * 1000
        if playing and duration > 0:
            # The position is only reported now and then: add the time elapsed since it was
            updated = timeline.last_updated_time
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=timezone.utc)
            elapsed = (datetime.now(timezone.utc) - updated).total_seconds() * 1000
            if 0 < elapsed < duration:
                progress += elapsed

        key = (props.title, props.artist, props.album_title)
        if self.art_cache[0] != key:
            art = None
            try:
                art = await self._read_thumbnail(props.thumbnail)
            except Exception:
                pass  # some players publish the cover a moment after the title: retried on the next track
            self.art_cache = (key, art)
        return {"id": "|".join(key), "title": props.title, "subtitle": props.artist, "album": props.album_title,
                "duration": max(0, duration), "progress": max(0, progress), "playing": playing,
                "art": self._cached_art(key), "source": app_name(session.source_app_user_model_id)}

    @staticmethod
    async def _read_thumbnail(reference):
        if reference is None:
            return None
        from winrt.windows.storage.streams import Buffer, InputStreamOptions

        stream = await reference.open_read_async()
        if not stream.size:
            return None
        buffer = Buffer(stream.size)
        await stream.read_async(buffer, stream.size, InputStreamOptions.READ_AHEAD)
        return square(Image.open(io.BytesIO(bytes(buffer))).convert("RGB"))

    # ------------------------------------------------------------ Linux
    def _read_playerctl(self):
        exe = shutil.which("playerctl")
        if not exe:
            raise Unsupported()
        out = subprocess.run([exe, "metadata", "--format", PLAYERCTL_FORMAT], capture_output=True, text=True,
                             timeout=5)
        fields = out.stdout.rstrip("\n").split("\t")
        if out.returncode != 0 or len(fields) < 8 or not fields[1]:
            return None  # no player running
        status, title, artist, album, length, position, art_url, player = fields[:8]

        def micros_to_ms(value):
            try:
                return max(0, int(float(value)) / 1000)
            except ValueError:
                return 0

        key = (title, artist, album)
        if self.art_cache[0] != key:
            art = None
            try:
                if art_url.startswith("file://"):
                    art = Image.open(urllib.parse.unquote(urllib.parse.urlparse(art_url).path))
                elif art_url.startswith("http"):
                    r = requests.get(art_url, timeout=8)
                    r.raise_for_status()
                    art = Image.open(io.BytesIO(r.content))
                if art is not None:
                    art = square(art.convert("RGB"))
            except Exception:
                art = None
            self.art_cache = (key, art)
        return {"id": "|".join(key), "title": title, "subtitle": artist, "album": album,
                "duration": micros_to_ms(length), "progress": micros_to_ms(position), "playing": status == "Playing",
                "art": self._cached_art(key), "source": app_name(player) or player.capitalize()}
