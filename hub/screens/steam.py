# SPDX-License-Identifier: GPL-3.0-or-later
#
# Steam: the game you are playing (cover, session time, achievements), the friends who are online and the
# games played in the last two weeks, read from the Steam Web API.
#
# Authentication: a Web API key (https://steamcommunity.com/dev/apikey) typed in the Steam page of the
# window. The key travels in the address of every request, so it is a secret here: request errors are raised
# as SteamError with a message that never contains the address, because Screen.update() logs the exception
# text.

import io
import re
from datetime import datetime

import requests
from PIL import Image, ImageDraw

from hub import prefs
from hub.screens.base import Screen, Field, font, ellipsize, FONT_BOLD, FONT_REGULAR

API = "https://api.steampowered.com"
COVER = "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg"  # 460x215
COVER_RATIO = 215 / 460
FRIENDS_EVERY_S = 600  # the list of friends (who is online is asked on every fetch)
RECENT_EVERY_S = 300
ACHIEVEMENTS_EVERY_S = 120
MAX_FRIENDS = 300  # asked for their status, 100 per request
MAX_RECENT = 8

BG = (16, 20, 28)
TILE = (26, 32, 44)
FG = (232, 238, 246)
DIM = (128, 140, 158)
RED = (235, 90, 90)
IN_GAME = (163, 207, 6)
ONLINE = (87, 203, 222)
AWAY = (150, 160, 120)
OFFLINE = (96, 104, 118)

STATES = {0: "Offline", 1: "Online", 2: "Busy", 3: "Away", 4: "Snooze", 5: "Looking to trade",
          6: "Looking to play"}


class SteamError(Exception):
    """Error whose message can be shown on the screen (never contains the API key)."""


def parse_profile(text: str):
    """("id", SteamID64) or ("name", custom profile name) from what the user typed: the number, the custom
    name or the address of the profile. (None, "") when empty."""
    text = str(text or "").strip().rstrip("/")
    match = re.search(r"steamcommunity\.com/(profiles|id)/([^/?#\s]+)", text, flags=re.IGNORECASE)
    if match:
        text = match.group(2)
        if match.group(1).lower() == "id":
            return "name", text
    if not text:
        return None, ""
    return ("id", text) if re.fullmatch(r"\d{17}", text) else ("name", text)


def hours_text(minutes) -> str:
    minutes = int(minutes or 0)
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes / 60:.1f} h" if minutes < 600 else f"{round(minutes / 60)} h"


def session_text(seconds) -> str:
    minutes = max(0, int(seconds // 60))
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d} min"


def state_color(person) -> tuple:
    if person.get("game"):
        return IN_GAME
    return {0: OFFLINE, 1: ONLINE, 5: ONLINE, 6: ONLINE}.get(person.get("state", 0), AWAY)


def person(player: dict) -> dict:
    return {"name": str(player.get("personaname") or "?"), "state": int(player.get("personastate") or 0),
            "game": player.get("gameextrainfo") or None, "appid": str(player.get("gameid") or "") or None}


def wrap(d, text, fnt, max_width, lines=2):
    """Break a text into at most `lines` lines, the last one cut with an ellipsis."""
    out, current = [], ""
    words = text.split()
    for i, word in enumerate(words):
        candidate = f"{current} {word}".strip()
        if current and d.textlength(candidate, font=fnt) > max_width:
            if len(out) == lines - 1:
                return out + [ellipsize(d, " ".join([current] + words[i:]), fnt, max_width)]
            out.append(current)
            current = word
        else:
            current = candidate
    return out + [ellipsize(d, current, fnt, max_width)] if current else out


class SteamScreen(Screen):
    id = "steam"
    name = "Steam"
    refresh_s = 30
    rotation_default = False
    fields = [Field("key", "Web API key", "secret", ""),
              Field("profile", "SteamID or profile address", "str", ""),
              Field("friends", "Show the friends who are online", "bool", True)]
    help_text = ("Create a key at steamcommunity.com/dev/apikey (any domain name works) and paste it here. "
                 "It is saved only on this computer.\n"
                 "The profile is your 17-digit SteamID, your custom profile name or the address of your "
                 "profile page. Games and playtime only appear when \"Game details\" is public in the "
                 "privacy settings of your Steam profile.")

    def __init__(self):
        super().__init__()
        self._reset()

    def _reset(self):
        self.steam_id = None
        self.friend_ids = None  # None: not read yet or private
        self.friends_at = self.recent_at = self.achievements_at = None
        self.recent = None
        self.achievements = None
        self.achievements_app = None
        self.covers = {}  # appid -> image or None (no cover)
        self.scaled = {}  # (appid, size) -> image
        self.session_app = None
        self.session_start = None  # None when the game was already running at the first fetch

    def on_settings_changed(self, old):
        self._reset()
        self.data = None

    # ------------------------------------------------------------ data
    def _get(self, path, optional=False, **params):
        """JSON answer of an API method. `optional`: None instead of an error when Steam refuses (private
        profile, game without achievements)."""
        params["key"] = str(self.settings.get("key") or "").strip()
        try:
            r = requests.get(f"{API}/{path}/", params=params, timeout=10)
        except requests.RequestException:
            raise SteamError("No connection") from None  # the original message contains the key
        if r.status_code == 429:
            raise SteamError("Too many requests, trying again later")
        if r.status_code >= 500:
            raise SteamError("Steam is not answering")
        if r.status_code >= 400:
            if optional:
                return None
            raise SteamError("Invalid Web API key" if r.status_code in (401, 403) else f"HTTP error {r.status_code}")
        try:
            return r.json()
        except ValueError:
            raise SteamError("Unexpected answer from Steam") from None

    def _resolve(self):
        kind, value = parse_profile(self.settings.get("profile"))
        if not str(self.settings.get("key") or "").strip():
            raise SteamError("Set a Web API key in the Steam page")
        if kind is None:
            raise SteamError("Set your profile in the Steam page")
        if kind == "id":
            return value
        answer = self._get("ISteamUser/ResolveVanityURL/v1", vanityurl=value).get("response", {})
        if answer.get("success") != 1 or not answer.get("steamid"):
            raise SteamError("Steam profile not found")
        return str(answer["steamid"])

    def _players(self, ids):
        players = []
        for i in range(0, len(ids), 100):
            answer = self._get("ISteamUser/GetPlayerSummaries/v2", steamids=",".join(ids[i:i + 100]))
            players += answer.get("response", {}).get("players", [])
        return players

    @staticmethod
    def _due(last, every, now):
        return last is None or (now - last).total_seconds() >= every

    def _cover(self, appid):
        if appid not in self.covers:
            image = None
            try:
                r = requests.get(COVER.format(appid=appid), timeout=10)
                if r.status_code == 200:
                    image = Image.open(io.BytesIO(r.content)).convert("RGB")
            except Exception:
                pass  # games that are not from the store have no cover
            self.covers = {appid: image}  # only the current game is kept
            self.scaled = {}
        return self.covers[appid]

    def fetch(self):
        now = datetime.now()
        if self.steam_id is None:
            self.steam_id = self._resolve()
        players = self._players([self.steam_id])
        if not players:
            raise SteamError("Steam profile not found")
        me = person(players[0])

        friends = None
        if self.settings.get("friends"):
            if self._due(self.friends_at, FRIENDS_EVERY_S, now):
                answer = self._get("ISteamUser/GetFriendList/v1", optional=True, steamid=self.steam_id,
                                   relationship="friend")
                self.friend_ids = None if answer is None else [
                    str(f["steamid"]) for f in answer.get("friendslist", {}).get("friends", [])][:MAX_FRIENDS]
                self.friends_at = now
            if self.friend_ids is not None:
                friends = [p for p in map(person, self._players(self.friend_ids)) if p["state"] or p["game"]]
                friends.sort(key=lambda p: (not p["game"], p["state"] != 1, p["name"].lower()))

        if self._due(self.recent_at, RECENT_EVERY_S, now):
            answer = self._get("IPlayerService/GetRecentlyPlayedGames/v1", optional=True, steamid=self.steam_id,
                               count=MAX_RECENT)
            body = (answer or {}).get("response", {})
            self.recent = None if not body else [
                {"appid": str(g.get("appid")), "name": str(g.get("name") or "?"),
                 "two_weeks": int(g.get("playtime_2weeks") or 0), "total": int(g.get("playtime_forever") or 0)}
                for g in body.get("games", [])]
            self.recent_at = now

        appid = me["appid"] if me["game"] else None
        if appid != self.session_app:  # only a start seen by the hub can be timed
            self.session_start = now if (appid and self.data is not None) else None
            self.session_app = appid
        cover = None
        if appid:
            if appid != self.achievements_app or self._due(self.achievements_at, ACHIEVEMENTS_EVERY_S, now):
                answer = self._get("ISteamUserStats/GetPlayerAchievements/v1", optional=True,
                                   steamid=self.steam_id, appid=appid) if appid.isdigit() else None
                items = (answer or {}).get("playerstats", {}).get("achievements") or []
                self.achievements = (sum(1 for a in items if a.get("achieved")), len(items)) if items else None
                self.achievements_app, self.achievements_at = appid, now
            cover = self._cover(appid)
        total = next((g["total"] for g in self.recent or [] if g["appid"] == appid), None) if appid else None
        return {"me": me, "friends": friends, "recent": self.recent, "cover": cover, "total": total,
                "achievements": self.achievements if appid else None}

    def describe_error(self, e):
        return str(e) if isinstance(e, SteamError) else "Failed to read Steam"

    def has_content(self):
        if not self.data:
            return False
        return bool(self.data["me"]["game"] or self.data["friends"])

    def frame_key(self):
        if self.data and self.data["me"]["game"] and self.session_start:
            return int((datetime.now() - self.session_start).total_seconds() // 60)
        return None

    def status_line(self):
        if not self.data:
            return self.error or ""
        me = self.data["me"]
        text = f"Playing {me['game']}" if me["game"] else STATES.get(me["state"], "Online")
        friends = self.data["friends"]
        if friends is not None:
            text += f" · {len(friends)} friend{'' if len(friends) == 1 else 's'} online"
        return f"{me['name']}: {text}"

    # ------------------------------------------------------------ rendering
    def _scaled_cover(self, appid, image, size):
        key = (appid, size)
        if key not in self.scaled:
            self.scaled = {key: image.resize(size, Image.LANCZOS)}
        return self.scaled[key]

    def _draw_playing(self, img, d, data, box, s):
        x0, y0, x1, y1 = box
        me = data["me"]
        d.rounded_rectangle(box, radius=int(8 * s), fill=TILE)
        inner = int(8 * s)
        ch = y1 - y0 - 2 * inner
        cw = int(ch / COVER_RATIO)
        cx, cy = x0 + inner, y0 + inner
        if data["cover"] is not None:
            img.paste(self._scaled_cover(me["appid"], data["cover"], (cw, ch)), (cx, cy))
        else:
            d.rectangle((cx, cy, cx + cw, cy + ch), fill=BG)
            d.text((cx + cw // 2, cy + ch // 2), "STEAM", font=font(FONT_BOLD, int(18 * s)), fill=OFFLINE,
                   anchor="mm")

        tx = cx + cw + int(12 * s)
        width = x1 - inner - tx
        accent = prefs.accent(IN_GAME)
        d.text((tx, cy), "NOW PLAYING", font=font(FONT_BOLD, int(11 * s)), fill=accent, anchor="lt")
        f_name = font(FONT_BOLD, int(19 * s))
        y = cy + int(17 * s)
        for line in wrap(d, me["game"], f_name, width):
            d.text((tx, y), line, font=f_name, fill=FG, anchor="lt")
            y += int(23 * s)
        parts = []
        if self.session_start:
            parts.append(session_text((datetime.now() - self.session_start).total_seconds()))
        if data["total"]:
            parts.append(f"{hours_text(data['total'])} total")
        f_small = font(FONT_REGULAR, int(12 * s))
        d.text((tx, cy + int(65 * s)), ellipsize(d, " · ".join(parts), f_small, width), font=f_small, fill=DIM,
               anchor="lt")
        if data["achievements"]:
            done, total = data["achievements"]
            d.text((tx, cy + ch - int(11 * s)), ellipsize(d, f"{done} / {total} achievements", f_small, width),
                   font=f_small, fill=DIM, anchor="lb")
            by0, by1 = cy + ch - int(6 * s), cy + ch
            d.rounded_rectangle((tx, by0, tx + width, by1), radius=int(3 * s), fill=BG)
            if done:
                d.rounded_rectangle((tx, by0, tx + max(by1 - by0, width * done / total), by1), radius=int(3 * s),
                                    fill=accent)

    @staticmethod
    def _draw_list(d, box, title, rows, empty, s):
        """rows: (text, detail, detail color, dot color or None)."""
        x0, y0, x1, y1 = box
        d.rounded_rectangle(box, radius=int(8 * s), fill=TILE)
        inner = int(9 * s)
        f_title = font(FONT_BOLD, int(11 * s))
        d.text((x0 + inner, y0 + int(13 * s)), ellipsize(d, title, f_title, x1 - x0 - 2 * inner), font=f_title,
               fill=DIM, anchor="lm")
        y = y0 + int(25 * s)
        row_h = int(33 * s)
        if not rows:
            f_empty = font(FONT_REGULAR, int(13 * s))
            d.text((x0 + inner, y + int(4 * s)), ellipsize(d, empty, f_empty, x1 - x0 - 2 * inner), font=f_empty,
                   fill=OFFLINE, anchor="lt")
        f_text = font(FONT_REGULAR, int(14 * s))
        f_detail = font(FONT_REGULAR, int(11 * s))
        for text, detail, color, dot in rows:
            if y + row_h > y1 - int(3 * s):
                break
            tx = x0 + inner
            if dot:
                r = int(4 * s)
                d.ellipse((tx, y + int(9 * s) - r, tx + 2 * r, y + int(9 * s) + r), fill=dot)
                tx += 2 * r + int(7 * s)
            width = x1 - inner - tx
            d.text((tx, y), ellipsize(d, text, f_text, width), font=f_text, fill=FG, anchor="lt")
            d.text((tx, y + int(17 * s)), ellipsize(d, detail, f_detail, width), font=f_detail, fill=color,
                   anchor="lt")
            y += row_h

    def render(self, w, h):
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        s = min(w / 480, h / 320)
        pad = int(10 * s)
        data = self.data

        # Header
        hy = pad + int(12 * s)
        f_title = font(FONT_BOLD, int(20 * s))
        d.text((pad, hy), "Steam", font=f_title, fill=FG, anchor="lm")
        status = prefs.clock(self.last_ok) if self.last_ok else "--:--"
        f_status = font(FONT_REGULAR, int(14 * s))
        status = ("! " if self.error else "") + status
        d.text((w - pad, hy), status, font=f_status, fill=RED if self.error else DIM, anchor="rm")
        if data:
            me = data["me"]
            x = pad + d.textlength("Steam", font=f_title) + int(10 * s)
            r = int(4 * s)
            d.ellipse((x, hy - r, x + 2 * r, hy + r), fill=state_color(me))
            x += 2 * r + int(6 * s)
            f_name = font(FONT_REGULAR, int(15 * s))
            label = me["name"] if me["game"] else f"{me['name']} · {STATES.get(me['state'], 'Online')}"
            room = w - pad - d.textlength(status, font=f_status) - int(10 * s) - x
            d.text((x, hy), ellipsize(d, label, f_name, room), font=f_name, fill=DIM, anchor="lm")

        top = pad + int(30 * s)
        if not data:
            f_msg = font(FONT_BOLD, int(18 * s))
            msg = self.error or "Loading..."
            d.text((w // 2, h // 2), ellipsize(d, msg, f_msg, w - 2 * pad), font=f_msg,
                   fill=RED if self.error else DIM, anchor="mm")
            return img

        gap = int(6 * s)
        if data["me"]["game"]:
            bottom = top + int(121 * s)
            self._draw_playing(img, d, data, (pad, top, w - pad, bottom), s)
            top = bottom + gap

        lists = []
        if data["recent"] is not None:
            rows = [(g["name"], f"{hours_text(g['two_weeks'])} in 2 weeks · {hours_text(g['total'])} total", DIM,
                     None) for g in data["recent"]]
            lists.append(("RECENTLY PLAYED", rows, "Nothing in the last 2 weeks"))
        if data["friends"] is not None:
            rows = [(p["name"], p["game"] or STATES.get(p["state"], "Online"), state_color(p), state_color(p))
                    for p in data["friends"]]
            lists.append((f"FRIENDS · {len(rows)} ONLINE", rows, "Nobody is online"))
        if not lists:
            if not data["me"]["game"]:
                f_msg = font(FONT_REGULAR, int(15 * s))
                msg = "Not playing" if not self.settings.get("friends") else "Game details and friends are private"
                d.text((w // 2, (top + h) // 2), ellipsize(d, msg, f_msg, w - 2 * pad), font=f_msg, fill=DIM,
                       anchor="mm")
            return img

        bottom = h - pad
        stacked = w < h  # portrait: one list above the other
        for i, (title, rows, empty) in enumerate(lists):
            n = len(lists)
            if stacked:
                size = (bottom - top - gap * (n - 1)) / n
                box = (pad, int(top + i * (size + gap)), w - pad, int(top + i * (size + gap) + size))
            else:
                size = (w - 2 * pad - gap * (n - 1)) / n
                box = (int(pad + i * (size + gap)), top, int(pad + i * (size + gap) + size), bottom)
            self._draw_list(d, box, title, rows, empty, s)
        return img
