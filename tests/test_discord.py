# SPDX-License-Identifier: GPL-3.0-or-later
#
# Discord screen against a stand-in for the RPC pipe of the Discord client: login, voice channel, events,
# mute and the errors. The thread of the screen is not started: the tests run its rounds themselves.

import json
import struct

import pytest

from hub.screens import discord

SIZES = [(480, 320), (320, 480), (800, 480)]
SETTINGS = {"client_id": "1234", "client_secret": "s3cret-value"}


def state(user_id, name, **voice):
    return {"nick": None, "user": {"id": user_id, "username": name, "avatar": None},
            "voice_state": {"mute": False, "deaf": False, "self_mute": False, "self_deaf": False, **voice}}


class FakeDiscord:
    """What the screen sees as the pipe: answers the commands like the Discord client does."""

    def __init__(self):
        self.buffer = b""
        self.calls = []
        self.subscribed = set()
        self.voice = {"mute": False, "deaf": False}
        self.channel = {"id": "77", "name": "General", "guild_id": "5",
                        "voice_states": [state("1", "Murilo"), state("2", "Ana"), state("3", "Bia", self_mute=True)]}
        self.approve = True
        self.broken = False
        self.closed = False

    def push(self, payload, opcode=discord.FRAME):
        body = json.dumps(payload).encode("utf8")
        self.buffer += struct.pack("<II", opcode, len(body)) + body

    def emit(self, evt, data):
        self.push({"cmd": "DISPATCH", "evt": evt, "data": data})

    def available(self):
        if self.broken:
            raise OSError("pipe closed")
        return bool(self.buffer)

    def read(self, size):
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data

    def close(self):
        self.closed = True

    def write(self, data):
        opcode, size = struct.unpack("<II", data[:8])
        payload = json.loads(data[8:8 + size])
        if opcode == discord.HANDSHAKE:
            assert payload == {"v": 1, "client_id": "1234"}
            return self.emit("READY", {"v": 1})
        cmd, args, evt = payload["cmd"], payload["args"], payload.get("evt")
        self.calls.append(cmd)
        answer, error = None, None
        if cmd == "AUTHORIZE":
            assert args == {"client_id": "1234", "scopes": discord.SCOPES}
            answer, error = {"code": "login-code"}, None if self.approve else (5000, "User cancelled")
        elif cmd == "AUTHENTICATE":
            answer = {"user": {"id": "1", "username": "murilo", "global_name": "Murilo"}}
            error = None if args["access_token"] == "access-1" else (4009, "Invalid token")
        elif cmd in ("SUBSCRIBE", "UNSUBSCRIBE"):
            key = (evt, args.get("channel_id"))
            self.subscribed.add(key) if cmd == "SUBSCRIBE" else self.subscribed.discard(key)
            answer = {"evt": evt}
        elif cmd == "GET_VOICE_SETTINGS":
            answer = dict(self.voice)
        elif cmd == "SET_VOICE_SETTINGS":
            self.voice.update(args)
            answer = dict(self.voice)
        elif cmd == "GET_SELECTED_VOICE_CHANNEL":
            answer = self.channel
        elif cmd == "GET_GUILD":
            self.emit("SPEAKING_START", {"user_id": "2"})  # an event arriving before the answer
            answer = {"id": args["guild_id"], "name": "Friends"}
        else:
            raise AssertionError(cmd)
        if error:
            self.push({"cmd": cmd, "evt": "ERROR", "nonce": payload["nonce"],
                       "data": {"code": error[0], "message": error[1]}})
        else:
            self.push({"cmd": cmd, "evt": None, "nonce": payload["nonce"], "data": answer})


class Answer:
    def __init__(self, status, body=None):
        self.status_code, self.body = status, body

    def json(self):
        return self.body


@pytest.fixture
def setup(monkeypatch):
    """(screen, fake Discord, token requests made); no thread, no network, no saved login."""
    discord.TOKEN_FILE.unlink(missing_ok=True)
    fake, posts = FakeDiscord(), []

    def post(url, data=None, timeout=None):
        posts.append(dict(data))
        if data["client_secret"] != "s3cret-value":
            return Answer(401, {"error": "invalid_client"})
        return Answer(200, {"access_token": "access-1", "refresh_token": "refresh-1", "expires_in": 604800})

    def no_avatar(url, timeout=None):
        raise discord.requests.ConnectionError(url)
    monkeypatch.setattr(discord.requests, "post", post)
    monkeypatch.setattr(discord.requests, "get", no_avatar)
    screen = discord.DiscordScreen()
    screen._start = lambda: None
    screen.open_pipe = lambda: fake
    screen.configure(SETTINGS)
    yield screen, fake, posts
    discord.TOKEN_FILE.unlink(missing_ok=True)


def names(screen):
    return [p["name"] for p in screen.data["members"]]


def test_login_channel_and_events(setup):
    screen, fake, posts = setup
    assert not screen._safe_step() and screen.error == "Click Connect account in the Discord page"
    assert fake.closed and not screen._wanted()

    screen.run_action("connect")
    assert screen._wanted() and screen._safe_step()
    assert posts == [{"grant_type": "authorization_code", "code": "login-code", "redirect_uri": discord.REDIRECT_URI,
                      "client_id": "1234", "client_secret": "s3cret-value"}]
    assert json.loads(discord.TOKEN_FILE.read_text(encoding="utf8"))["refresh_token"] == "refresh-1"
    assert screen.error is None and screen.status_line() == "Connected as Murilo"
    data = screen.data
    assert data["channel"] == {"name": "General", "guild": "Friends"} and names(screen) == ["Murilo", "Ana", "Bia"]
    assert [p["speaking"] for p in data["members"]] == [False, True, False]  # the event before the answer
    assert data["members"][2]["muted"] and not data["mute"] and screen.has_content() and not screen.takeover()
    assert fake.subscribed == {(e, None) for e in discord.GLOBAL_EVENTS} | {(e, "77") for e in discord.CHANNEL_EVENTS}
    for size in SIZES:
        assert screen.render(*size).size == size

    version = screen.version
    assert screen._safe_step() and screen.version == version  # nothing new: nothing to redraw
    fake.emit("SPEAKING_STOP", {"user_id": "2"})
    fake.emit("VOICE_STATE_UPDATE", state("2", "Ana", self_deaf=True))
    fake.emit("VOICE_STATE_CREATE", state("4", "Caio"))
    fake.emit("VOICE_STATE_DELETE", state("3", "Bia"))
    assert screen._safe_step() and screen.version == version + 1
    assert names(screen) == ["Murilo", "Ana", "Caio"]
    ana = screen.data["members"][1]
    assert ana["deaf"] and ana["muted"] and not ana["speaking"]

    fake.channel = None  # leaving the channel
    fake.emit("VOICE_CHANNEL_SELECT", {"channel_id": None, "guild_id": None})
    assert screen._safe_step()
    assert screen.data["channel"] is None and not screen.has_content()
    assert fake.subscribed == {(e, None) for e in discord.GLOBAL_EVENTS}
    for size in SIZES:
        assert screen.render(*size).size == size


def test_saved_login_mute_and_takeover(setup):
    screen, fake, posts = setup
    discord.TOKEN_FILE.write_text(json.dumps({"client_id": "1234", "access_token": "access-1",
                                              "refresh_token": "refresh-1", "expires_at": 4102444800}),
                                  encoding="utf8")
    screen = discord.DiscordScreen()  # as when the hub starts: the login is read, then the settings arrive
    screen._start = lambda: None
    screen.open_pipe = lambda: fake
    screen.configure({**SETTINGS, "takeover": True})
    assert screen._wanted() and screen._safe_step()
    assert posts == [] and "AUTHORIZE" not in fake.calls and screen.takeover()

    screen.run_action("mute")
    assert screen._safe_step() and fake.voice == {"mute": True, "deaf": False}
    assert screen.data["mute"] and screen.hold  # the connection is kept: Discord undoes the change otherwise
    screen.run_action("deafen")
    assert screen._safe_step() and fake.voice["deaf"] and screen.data["deaf"]

    many = [state(str(n), f"Person {n}") for n in range(1, 14)]
    fake.channel = dict(fake.channel, voice_states=many)
    fake.emit("VOICE_CHANNEL_SELECT", {"channel_id": "77", "guild_id": "5"})
    assert screen._safe_step() and len(screen.data["members"]) == 13
    for size in SIZES:
        assert screen.render(*size).size == size

    screen.run_action("disconnect")
    assert not discord.TOKEN_FILE.exists() and not screen._safe_step()
    screen.wanted_until = 0  # the buttons keep the connection for a few seconds
    assert screen.data is None and not screen.takeover() and not screen._wanted()


def test_expired_login_is_refreshed(setup):
    screen, fake, posts = setup
    screen.token = {"client_id": "1234", "access_token": "old", "refresh_token": "refresh-0", "expires_at": 0}
    assert screen._safe_step() and posts[0]["grant_type"] == "refresh_token"
    assert posts[0]["refresh_token"] == "refresh-0" and screen.token["access_token"] == "access-1"


def test_errors_never_show_the_secrets(setup, monkeypatch):
    screen, fake, posts = setup
    fake.approve = False
    screen.run_action("connect")
    assert not screen._safe_step() and screen.error == "The request was not approved in Discord"

    screen.configure({"client_id": "1234", "client_secret": "wrong-secret-9"})
    fake.approve = True
    screen.run_action("connect")
    assert not screen._safe_step() and "wrong-secret-9" not in screen.error and screen.token is None
    assert screen.error.startswith("Discord refused the login")

    def offline(url, data=None, timeout=None):  # requests would put what it sent in the message
        raise discord.requests.ConnectionError(f"cannot send {data}")
    monkeypatch.setattr(discord.requests, "post", offline)
    screen.run_action("connect")
    assert not screen._safe_step() and screen.error == "No connection to discord.com"

    screen.token = {"client_id": "1234", "access_token": "revoked", "refresh_token": None,
                    "expires_at": 4102444800}
    assert not screen._safe_step() and screen.token is None
    assert screen.error == "Login refused: click Connect account in the Discord page"

    screen.token = {"client_id": "another-app", "access_token": "access-1", "refresh_token": None,
                    "expires_at": 4102444800}
    assert not screen._safe_step() and screen.token is None  # login of another app
    screen.token = {"client_id": "1234", "access_token": "access-1", "refresh_token": None, "expires_at": 4102444800}
    assert screen._safe_step() and screen.error is None
    fake.broken = True  # Discord was closed
    assert not screen._safe_step() and screen.error == "Discord is not running" and screen.data is None

    def closed():
        raise discord.DiscordError("Discord is not running")
    screen.open_pipe = closed
    version = screen.version
    assert not screen._safe_step() and screen.version == version  # same problem: no redraw, no new log line
    for size in SIZES:
        assert screen.render(*size).size == size
    assert next(f for f in discord.DiscordScreen.fields if f.key == "client_secret").kind == "secret"
    screen.configure({})
    assert not screen._safe_step() and screen.error == "Set the Client ID in the Discord page"


def test_pipe_paths(monkeypatch):
    monkeypatch.setattr(discord.platform, "system", lambda: "Windows")
    assert discord.pipe_paths()[0] == r"\\?\pipe\discord-ipc-0" and len(discord.pipe_paths()) == 10
    monkeypatch.setattr(discord.platform, "system", lambda: "Linux")
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    assert discord.pipe_paths()[0].replace("\\", "/") == "/run/user/1000/discord-ipc-0"
