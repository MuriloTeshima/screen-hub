# SPDX-License-Identifier: GPL-3.0-or-later
#
# Discord: the voice channel you are in (who is there, who is speaking, who is muted) and your own
# microphone, read from the Discord desktop client of this computer through its local RPC pipe.
#
# Setup (once): create an app at https://discord.com/developers/applications, add the redirect
# http://127.0.0.1 in OAuth2, copy the Client ID and the Client Secret into the Discord page of the window
# and click "Connect account": Discord itself asks for the approval. The voice scopes are restricted by
# Discord to the owner of the app and its testers, so every user needs an app of their own.
#
# One thread ("discord-rpc") owns the pipe: it connects, keeps the state up to date from the events and
# publishes it as the data of the screen, so who is speaking shows without waiting for the next fetch().
# fetch() only keeps that thread alive and reports its problems. The Client Secret and the tokens are
# secrets: every error raised here has a fixed message (Screen.update() logs the exception text).

import io
import json
import os
import platform
import queue
import select
import socket
import struct
import threading
import time
import uuid
from datetime import datetime

import requests
from PIL import Image, ImageDraw

from hub import prefs
from hub.paths import DATA_DIRECTORY
from hub.screens.base import Screen, Field, font, ellipsize, FONT_BOLD, FONT_REGULAR
from library.log import logger

TOKEN_URL = "https://discord.com/api/oauth2/token"
AVATAR_URL = "https://cdn.discordapp.com/avatars/{id}/{hash}.png?size=64"
REDIRECT_URI = "http://127.0.0.1"  # never opened: it only has to match one registered in the app
SCOPES = ["rpc", "rpc.voice.read", "rpc.voice.write"]
TOKEN_FILE = DATA_DIRECTORY / "discord-token.json"
GLOBAL_EVENTS = ("VOICE_CHANNEL_SELECT", "VOICE_SETTINGS_UPDATE")
CHANNEL_EVENTS = ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE", "VOICE_STATE_DELETE", "SPEAKING_START",
                  "SPEAKING_STOP")
HANDSHAKE, FRAME, CLOSE, PING, PONG = range(5)
LOGIN_TIMEOUT_S = 180
CALL_TIMEOUT_S = 10
RETRY_S = 5
RESYNC_S = 30  # the channel is read again from time to time, in case an event was missed
REFRESH_BEFORE_S = 86400
MAX_FRAME = 4 * 1024 * 1024
MAX_AVATARS = 40

BG = (16, 18, 26)
TILE = (28, 31, 44)
FG = (236, 238, 246)
DIM = (132, 138, 158)
OFF = (92, 98, 118)
RED = (237, 92, 92)
GREEN = (67, 196, 110)  # speaking / microphone on
BLURPLE = (120, 132, 255)


class DiscordError(Exception):
    """Error whose message can be shown on the screen (never contains a secret)."""


class RpcError(Exception):
    """Discord answered a command with an error."""

    def __init__(self, code, message):
        super().__init__(f"RPC error {code}")
        self.code, self.message = code, str(message or "")


def pipe_paths():
    if platform.system() == "Windows":
        return [rf"\\?\pipe\discord-ipc-{n}" for n in range(10)]
    folders = [os.environ.get(name) for name in ("XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP")] + ["/tmp"]
    folder = next(f for f in folders if f)
    # Flatpak and Snap keep the socket in a folder of their own
    places = [folder, os.path.join(folder, "app", "com.discordapp.Discord"),
              os.path.join(folder, "snap.discord")]
    return [os.path.join(place, f"discord-ipc-{n}") for place in places for n in range(10)]


class WindowsPipe:
    def __init__(self, path):
        import ctypes
        import msvcrt
        self.file = open(path, "r+b", buffering=0)
        self.handle = ctypes.c_void_p(msvcrt.get_osfhandle(self.file.fileno()))
        self.count = ctypes.c_ulong(0)
        self.count_ref = ctypes.byref(self.count)
        self.peek = ctypes.windll.kernel32.PeekNamedPipe

    def available(self) -> bool:
        """Reading blocks (and blocks the writes), so the pipe is asked first."""
        if not self.peek(self.handle, None, 0, None, self.count_ref, None):
            raise OSError("pipe closed")
        return self.count.value > 0

    def read(self, size) -> bytes:
        return self.file.read(size)

    def write(self, data):
        self.file.write(data)

    def close(self):
        try:
            self.file.close()
        except OSError:
            pass


class UnixPipe:
    def __init__(self, path):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.sock.connect(path)
        except OSError:
            self.sock.close()
            raise

    def available(self) -> bool:
        return bool(select.select([self.sock], [], [], 0)[0])

    def read(self, size) -> bytes:
        return self.sock.recv(size)

    def write(self, data):
        self.sock.sendall(data)

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def open_pipe():
    kind = WindowsPipe if platform.system() == "Windows" else UnixPipe
    for path in pipe_paths():
        try:
            return kind(path)
        except OSError:
            pass
    raise DiscordError("Discord is not running")


def member(entry: dict) -> dict:
    """A person of the voice channel, from a voice state of the RPC."""
    user = entry.get("user") or {}
    state = entry.get("voice_state") or {}
    name = entry.get("nick") or user.get("global_name") or user.get("username") or "?"
    deaf = bool(state.get("self_deaf") or state.get("deaf"))
    return {"id": str(user.get("id") or ""), "name": str(name), "avatar": user.get("avatar") or None,
            "deaf": deaf, "muted": deaf or bool(state.get("self_mute") or state.get("mute") or state.get("suppress"))}


def close_text(payload: dict) -> str:
    code = payload.get("code") if isinstance(payload, dict) else None
    return "Discord does not know this Client ID" if code == 4000 else "Discord closed the connection"


class DiscordScreen(Screen):
    id = "discord"
    name = "Discord"
    refresh_s = 2
    rotation_default = False
    fields = [Field("client_id", "Discord app Client ID", "str", ""),
              Field("client_secret", "Client Secret", "secret", ""),
              Field("takeover", "Show while I am in a voice channel", "bool", False)]
    actions = [("mute", "Mute"), ("deafen", "Deafen"), ("connect", "Connect account"),
               ("disconnect", "Disconnect")]
    help_text = ("1. Create an app at discord.com/developers/applications.\n"
                 f"2. In OAuth2, add the redirect {REDIRECT_URI} and copy the Client ID and the Client Secret "
                 "(Reset Secret) into the fields above.\n"
                 "3. With the Discord desktop app open, click Connect account and approve the request that "
                 "appears in Discord.\n"
                 "Discord only allows this for the owner of the app, and it does not work with Discord in the "
                 "browser. Muting from here lasts while the hub stays connected to Discord. The secret is "
                 "saved only on this computer.")
    open_pipe = staticmethod(open_pipe)

    def __init__(self):
        super().__init__()
        self.lock = threading.Lock()
        self.thread = None
        self.wake = threading.Event()
        self.commands = queue.Queue()
        self.wanted_until = 0.0
        self.hold = False  # the hub changed the voice settings: Discord undoes them when the pipe closes
        self.login_requested = False
        self.restart = False
        self.login_state = ""
        self.problem = None
        self.snapshot = None
        self.pipe = None
        self.avatars = {}  # user id -> (avatar hash, image or None)
        self.scaled = {}  # (user id, avatar hash, size) -> round image
        self.token = self._load_token()
        self._forget()

    def _forget(self):
        self.user = self.me = None
        self.channel_id = None
        self.channel = None
        self.members = {}
        self.speaking = set()
        self.mute = self.deaf = False
        self.guilds = {}
        self.resync = False
        self.synced_at = 0.0

    # ------------------------------------------------------------ token
    @staticmethod
    def _load_token():
        try:
            saved = json.loads(TOKEN_FILE.read_text(encoding="utf8"))
            return saved if saved.get("access_token") else None
        except (OSError, ValueError, AttributeError):
            return None

    def _drop_token(self):
        self.token = None
        try:
            TOKEN_FILE.unlink()
        except OSError:
            pass

    def _exchange(self, grant: dict):
        """Ask discord.com for the tokens (login code or refresh) and save them."""
        data = dict(grant, client_id=str(self.settings["client_id"]).strip(),
                    client_secret=str(self.settings["client_secret"]).strip())
        try:
            r = requests.post(TOKEN_URL, data=data, timeout=10)
        except requests.RequestException:
            raise DiscordError("No connection to discord.com") from None
        if r.status_code in (400, 401, 403):
            if grant["grant_type"] == "refresh_token":
                self._drop_token()
                raise DiscordError("Login expired: click Connect account in the Discord page")
            raise DiscordError("Discord refused the login: check the Client Secret and the redirect")
        if r.status_code != 200:
            raise DiscordError("discord.com is not answering")
        try:
            body = r.json()
            self.token = {"client_id": data["client_id"], "access_token": str(body["access_token"]),
                          "refresh_token": body.get("refresh_token"),
                          "expires_at": time.time() + float(body.get("expires_in") or 604800)}
        except (ValueError, KeyError, TypeError):
            raise DiscordError("Unexpected answer from discord.com") from None
        try:
            TOKEN_FILE.write_text(json.dumps(self.token), encoding="utf8")
        except OSError:
            pass  # still connected until the hub closes

    def _access_token(self) -> str:
        if self.token and self.token.get("client_id") != str(self.settings["client_id"]).strip():
            self._drop_token()  # the login belongs to another app
        if self.login_requested:
            self.login_requested = False
            self._say("Approve the request in the Discord window...")
            try:
                answer = self._call("AUTHORIZE", {"client_id": str(self.settings["client_id"]).strip(),
                                                  "scopes": SCOPES}, timeout=LOGIN_TIMEOUT_S)
            except RpcError:
                raise DiscordError("The request was not approved in Discord") from None
            self._exchange({"grant_type": "authorization_code", "code": str((answer or {}).get("code") or ""),
                            "redirect_uri": REDIRECT_URI})
        elif not self.token:
            raise DiscordError("Click Connect account in the Discord page")
        elif self.token.get("refresh_token") and time.time() > float(self.token.get("expires_at") or 0) - REFRESH_BEFORE_S:
            self._exchange({"grant_type": "refresh_token", "refresh_token": self.token["refresh_token"]})
        return self.token["access_token"]

    # ------------------------------------------------------------ pipe
    def _send(self, opcode, payload):
        body = json.dumps(payload).encode("utf8")
        self.pipe.write(struct.pack("<II", opcode, len(body)) + body)

    def _read_exact(self, size) -> bytes:
        data = b""
        while len(data) < size:
            chunk = self.pipe.read(size - len(data))
            if not chunk:
                raise OSError("pipe closed")
            data += chunk
        return data

    def _read(self, timeout):
        """Next message of Discord (a dict), or None when nothing arrives in `timeout` seconds."""
        deadline = time.monotonic() + timeout
        while True:
            if self.pipe.available():
                opcode, size = struct.unpack("<II", self._read_exact(8))
                if size > MAX_FRAME:
                    raise OSError("frame too large")
                payload = json.loads(self._read_exact(size).decode("utf8")) if size else {}
                if opcode == CLOSE:
                    raise DiscordError(close_text(payload))
                if opcode == PING:
                    self._send(PONG, payload)
                elif opcode == FRAME and isinstance(payload, dict):
                    return payload
                continue
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.02)

    def _call(self, cmd, args=None, evt=None, timeout=CALL_TIMEOUT_S):
        """Send a command and wait for its answer; the events that arrive meanwhile are handled."""
        nonce = str(uuid.uuid4())
        payload = {"cmd": cmd, "args": args or {}, "nonce": nonce}
        if evt:
            payload["evt"] = evt
        self._send(FRAME, payload)
        deadline = time.monotonic() + timeout
        while True:
            message = self._read(max(0.0, deadline - time.monotonic()))
            if message is None:
                raise DiscordError("Discord took too long to answer")
            if message.get("nonce") == nonce:
                data = message.get("data")
                if message.get("evt") == "ERROR":
                    data = data if isinstance(data, dict) else {}
                    raise RpcError(data.get("code"), data.get("message"))
                return data
            self._on_event(message)

    def _close(self):
        if self.pipe is not None:
            self.pipe.close()
            self.pipe = None
        self._forget()
        self.hold = False

    # ------------------------------------------------------------ state
    def _open(self):
        client_id = str(self.settings["client_id"]).strip()
        if not client_id:
            raise DiscordError("Set the Client ID in the Discord page")
        if not str(self.settings["client_secret"]).strip():
            raise DiscordError("Set the Client Secret in the Discord page")
        self.pipe = self.open_pipe()
        self._send(HANDSHAKE, {"v": 1, "client_id": client_id})
        if self._read(CALL_TIMEOUT_S) is None:  # READY
            raise DiscordError("Discord took too long to answer")
        token = self._access_token()
        try:
            answer = self._call("AUTHENTICATE", {"access_token": token})
        except RpcError:
            self._drop_token()
            raise DiscordError("Login refused: click Connect account in the Discord page") from None
        user = (answer or {}).get("user") or {}
        self.me = str(user.get("id") or "")
        self.user = str(user.get("global_name") or user.get("username") or "?")
        for evt in GLOBAL_EVENTS:
            self._call("SUBSCRIBE", evt=evt)
        self._voice_settings(self._call("GET_VOICE_SETTINGS"))
        self._sync()
        self._say(f"Connected as {self.user}")

    def _voice_settings(self, data):
        if isinstance(data, dict):
            if "mute" in data:
                self.mute = bool(data["mute"])
            if "deaf" in data:
                self.deaf = bool(data["deaf"])

    def _guild(self, guild_id) -> str:
        if not guild_id:
            return ""
        if guild_id not in self.guilds:
            try:
                self.guilds[guild_id] = str((self._call("GET_GUILD", {"guild_id": guild_id, "timeout": 5}) or {})
                                            .get("name") or "")
            except RpcError:
                self.guilds[guild_id] = ""
        return self.guilds[guild_id]

    def _sync(self):
        """Read the voice channel of the user and follow its events."""
        channel = self._call("GET_SELECTED_VOICE_CHANNEL") or None
        channel_id = str(channel.get("id")) if channel else None
        if channel_id != self.channel_id:
            for target, cmd in ((self.channel_id, "UNSUBSCRIBE"), (channel_id, "SUBSCRIBE")):
                for evt in CHANNEL_EVENTS if target else ():
                    try:
                        self._call(cmd, {"channel_id": target}, evt=evt)
                    except RpcError:
                        pass  # e.g. the old channel is gone
            self.speaking = set()
        self.channel_id = channel_id
        if channel:
            self.channel = {"name": str(channel.get("name") or "Call"), "guild": self._guild(channel.get("guild_id"))}
            people = [member(entry) for entry in channel.get("voice_states") or []]
            self.members = {p["id"]: p for p in people if p["id"]}
            self.speaking &= set(self.members)
        else:
            self.channel, self.members, self.speaking = None, {}, set()
            self.hold = False
        self.resync = False
        self.synced_at = time.monotonic()

    def _on_event(self, message):
        evt, data = message.get("evt"), message.get("data")
        data = data if isinstance(data, dict) else {}
        if evt == "VOICE_CHANNEL_SELECT":
            self.resync = True  # read by the thread loop: a command may be waiting for its answer right now
        elif evt == "VOICE_SETTINGS_UPDATE":
            self._voice_settings(data)
        elif evt in ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE"):
            person = member(data)
            if person["id"]:
                self.members[person["id"]] = person
        elif evt == "VOICE_STATE_DELETE":
            gone = member(data)["id"]
            self.members.pop(gone, None)
            self.speaking.discard(gone)
        elif evt == "SPEAKING_START":
            self.speaking.add(str(data.get("user_id") or ""))
        elif evt == "SPEAKING_STOP":
            self.speaking.discard(str(data.get("user_id") or ""))

    def _run_commands(self):
        while True:
            try:
                command = self.commands.get_nowait()
            except queue.Empty:
                return
            change = {"mute": not self.mute} if command == "mute" else {"deaf": not self.deaf}
            try:
                self._voice_settings(self._call("SET_VOICE_SETTINGS", change))
                self.hold = self.channel_id is not None
            except RpcError:
                self._say("Discord refused the change")

    def _avatar(self, person):
        """Image of a person, downloaded once (None when there is none)."""
        key = person["avatar"]
        cached = self.avatars.get(person["id"])
        if cached is None or cached[0] != key:
            image = None
            if key:
                try:
                    r = requests.get(AVATAR_URL.format(id=person["id"], hash=key), timeout=5)
                    if r.status_code == 200:
                        image = Image.open(io.BytesIO(r.content)).convert("RGB")
                except Exception:
                    pass
            if len(self.avatars) >= MAX_AVATARS:
                self.avatars.clear()
                self.scaled.clear()
            self.avatars[person["id"]] = (key, image)

    def _publish(self):
        people = sorted(self.members.values(), key=lambda p: (p["id"] != self.me, p["name"].lower()))
        snapshot = {"user": self.user, "channel": self.channel, "mute": self.mute, "deaf": self.deaf,
                    "members": [dict(p, speaking=p["id"] in self.speaking) for p in people]}
        if snapshot == self.snapshot and self.problem is None:
            return
        for person in people[:MAX_AVATARS]:
            self._avatar(person)
        self.snapshot, self.problem = snapshot, None
        self.data, self.error, self.last_ok = snapshot, None, datetime.now()
        self.version += 1

    def _fail(self, text):
        self._close()
        while not self.commands.empty():
            self.commands.get_nowait()
        if text != self.problem:
            logger.warning(f"[Discord] {text}")
            self.problem, self.snapshot = text, None
            self.data, self.error = None, text
            self.login_state = ""
            self.version += 1

    def _say(self, text):
        self.login_state = text
        self.version += 1

    # ------------------------------------------------------------ thread
    def _credentials(self) -> bool:
        return bool(str(self.settings["client_id"]).strip() and str(self.settings["client_secret"]).strip())

    def _wanted(self) -> bool:
        if self.login_requested or self.hold or time.monotonic() < self.wanted_until:
            return True
        return bool(self.settings.get("takeover") and self.token and self._credentials())

    def _step(self):
        """One round of the thread: connect if needed, handle what arrived, publish the changes."""
        if self.restart:
            self.restart = False
            self._close()
        if self.pipe is None:
            self._open()
        message = self._read(0.25)
        while message is not None:
            self._on_event(message)
            message = self._read(0)
        self._run_commands()
        if self.resync or time.monotonic() - self.synced_at > RESYNC_S:
            self._sync()
        self._publish()

    def _safe_step(self) -> bool:
        """A round of the thread; False when it failed (the problem is then what the screen shows)."""
        try:
            self._step()
            return True
        except DiscordError as e:
            self._fail(str(e))
        except Exception as e:  # pipe closed, unexpected answer...
            logger.warning(f"[Discord] connection lost ({type(e).__name__})")
            self._fail("Discord is not running" if isinstance(e, OSError) else "Lost the connection to Discord")
        return False

    def _run(self):
        while self._wanted():
            if not self._safe_step():
                self.wake.wait(RETRY_S)
                self.wake.clear()
        self._close()
        self.snapshot = self.data = None
        self.version += 1

    def _start(self):
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, daemon=True, name="discord-rpc")
                self.thread.start()
        self.wake.set()

    # ------------------------------------------------------------ screen
    def update(self):
        """The thread publishes the data and the errors itself: the periodic update only keeps it alive (and a
        closed Discord is not written to the log every other second)."""
        self.wanted_until = time.monotonic() + self.refresh_s * 3
        self._start()

    def fetch(self):
        return self.snapshot

    def on_settings_changed(self, old):
        if any(old.get(k) != self.settings[k] for k in ("client_id", "client_secret")):
            self.restart = True
            self.problem = None
        if self._wanted():
            self._start()

    def run_action(self, action_id):
        if action_id == "connect":
            self.login_requested = self.restart = True
            self.problem = None
            self._say("Connecting to Discord...")
        elif action_id == "disconnect":
            self._drop_token()
            self.restart = True
            self._say("Disconnected")
        elif action_id in ("mute", "deafen"):
            self.commands.put(action_id)
            self.wanted_until = max(self.wanted_until, time.monotonic() + 10)
        else:
            return
        self._start()

    def has_content(self):
        return bool(self.data and self.data["channel"])

    def takeover(self):
        return bool(self.settings.get("takeover") and self.has_content())

    def status_line(self):
        if self.login_state:
            return self.login_state
        if self.problem:
            return self.problem
        return "Connected" if self.token else "Not connected"

    # ------------------------------------------------------------ rendering
    def _round(self, person, size):
        cached = self.avatars.get(person["id"])
        if not cached or cached[1] is None:
            return None
        key = (person["id"], cached[0], size)
        if key not in self.scaled:
            if len(self.scaled) > 2 * MAX_AVATARS:
                self.scaled.clear()
            mask = Image.new("L", (size * 4, size * 4), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
            self.scaled[key] = (cached[1].resize((size, size), Image.LANCZOS), mask.resize((size, size), Image.LANCZOS))
        return self.scaled[key]

    def _draw_person(self, img, d, person, box, s):
        x0, y0, x1, y1 = box
        d.rounded_rectangle(box, radius=int(8 * s), fill=TILE)
        size = min(y1 - y0 - int(12 * s), int(44 * s))
        ax, ay = x0 + int(8 * s), (y0 + y1 - size) // 2
        ring = int(3 * s)
        if person["speaking"]:
            d.ellipse((ax - ring, ay - ring, ax + size + ring, ay + size + ring), fill=GREEN)
            d.ellipse((ax - 1, ay - 1, ax + size + 1, ay + size + 1), fill=TILE)
        avatar = self._round(person, size)
        if avatar:
            img.paste(avatar[0], (ax, ay), avatar[1])
        else:
            d.ellipse((ax, ay, ax + size, ay + size), fill=prefs.accent(BLURPLE))
            d.text((ax + size // 2, ay + size // 2), person["name"][:1].upper(), font=font(FONT_BOLD, int(size * 0.5)),
                   fill=FG, anchor="mm")
        tx = ax + size + int(10 * s)
        width = x1 - int(8 * s) - tx
        middle = (y0 + y1) // 2
        f_name = font(FONT_BOLD if person["speaking"] else FONT_REGULAR, int(16 * s))
        state, color = "", DIM
        if person["deaf"]:
            state, color = "Deafened", RED
        elif person["muted"]:
            state, color = "Muted", RED
        elif person["speaking"]:
            state, color = "Speaking", GREEN
        if state:
            d.text((tx, middle - int(9 * s)), ellipsize(d, person["name"], f_name, width), font=f_name, fill=FG,
                   anchor="lm")
            d.text((tx, middle + int(11 * s)), state, font=font(FONT_REGULAR, int(12 * s)), fill=color, anchor="lm")
        else:
            d.text((tx, middle), ellipsize(d, person["name"], f_name, width), font=f_name, fill=FG, anchor="lm")

    def render(self, w, h):
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        s = min(w / 480, h / 320)
        pad = int(10 * s)
        data = self.data
        hy = pad + int(12 * s)
        f_title = font(FONT_BOLD, int(20 * s))
        d.text((pad, hy), "Discord", font=f_title, fill=FG, anchor="lm")
        left = pad + d.textlength("Discord", font=f_title) + int(10 * s)

        if not data:
            f_msg = font(FONT_BOLD, int(17 * s))
            msg = self.error or "Connecting..."
            d.text((w // 2, h // 2), ellipsize(d, msg, f_msg, w - 2 * pad), font=f_msg,
                   fill=RED if self.error else DIM, anchor="mm")
            return img

        # Own microphone, on the right of the header
        label, color = ("DEAFENED", RED) if data["deaf"] else ("MUTED", RED) if data["mute"] else ("MIC ON", GREEN)
        f_pill = font(FONT_BOLD, int(12 * s))
        pill_w = int(d.textlength(label, font=f_pill)) + int(18 * s)
        pill = (w - pad - pill_w, hy - int(11 * s), w - pad, hy + int(11 * s))
        d.rounded_rectangle(pill, radius=int(11 * s), fill=color)
        d.text(((pill[0] + pill[2]) // 2, hy), label, font=f_pill, fill=BG, anchor="mm")

        channel = data["channel"]
        f_sub = font(FONT_REGULAR, int(15 * s))
        room = pill[0] - int(10 * s) - left
        if not channel:
            d.text((left, hy), ellipsize(d, data["user"] or "", f_sub, room), font=f_sub, fill=DIM, anchor="lm")
            d.text((w // 2, (h + hy) // 2), "Not in a voice channel", font=font(FONT_REGULAR, int(17 * s)), fill=DIM,
                   anchor="mm")
            return img
        where = channel["name"] + (f" · {channel['guild']}" if channel["guild"] else "")
        d.text((left, hy), ellipsize(d, where, f_sub, room), font=f_sub, fill=prefs.accent(BLURPLE), anchor="lm")

        # People: two columns in landscape, one in portrait
        people = data["members"]
        top = pad + int(30 * s)
        gap = int(6 * s)
        columns = 1 if w < h else 2
        rows = max(1, int((h - pad - top + gap) // (int(62 * s) + gap)))
        if len(people) > columns * rows:  # more rows, smaller, before leaving people out
            rows = max(rows, int((h - pad - top + gap) // (int(44 * s) + gap)))
        slots = columns * rows
        shown = people if len(people) <= slots else people[:slots - 1]
        tile_w = (w - 2 * pad - gap * (columns - 1)) / columns
        tile_h = min((h - pad - top - gap * (rows - 1)) / rows, 66 * s)
        for i in range(slots if len(people) > slots else len(shown)):
            x = pad + (i % columns) * (tile_w + gap)
            y = top + (i // columns) * (tile_h + gap)
            box = (int(x), int(y), int(x + tile_w), int(y + tile_h))
            if i < len(shown):
                self._draw_person(img, d, shown[i], box, s)
            else:
                d.rounded_rectangle(box, radius=int(8 * s), fill=TILE)
                d.text(((box[0] + box[2]) // 2, (box[1] + box[3]) // 2), f"+{len(people) - len(shown)} more",
                       font=font(FONT_REGULAR, int(15 * s)), fill=DIM, anchor="mm")
        return img
