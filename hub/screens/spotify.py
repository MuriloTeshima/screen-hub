# SPDX-License-Identifier: GPL-3.0-or-later
#
# Spotify "now playing": album art, track, artist and progress bar.
#
# Setup (once): create an app at https://developer.spotify.com/dashboard with the redirect URI
# http://127.0.0.1:8888/callback (Web API), copy its Client ID in the Spotify page of the window and click
# "Connect account". Login uses the PKCE flow (no client secret). The refresh token is saved in
# spotify-token.json (not versioned).

import base64
import hashlib
import io
import json
import secrets
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

import requests
from PIL import Image

from hub.paths import DATA_DIRECTORY
from hub.screens.base import Field
from hub.screens.nowplaying import NowPlayingScreen
from library.log import logger

REDIRECT_PORT = 8888
REDIRECT_URI = f"http://127.0.0.1:{REDIRECT_PORT}/callback"
SCOPES = "user-read-currently-playing user-read-playback-state"
AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
PLAYER_URL = "https://api.spotify.com/v1/me/player/currently-playing"
TOKEN_FILE = DATA_DIRECTORY / "spotify-token.json"
LOGIN_TIMEOUT_S = 180

GREEN = (30, 215, 96)


class NotConnected(Exception):
    pass


class _CallbackHandler(BaseHTTPRequestHandler):
    result = None

    def do_GET(self):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        _CallbackHandler.result = {k: v[0] for k, v in query.items()}
        ok = "code" in _CallbackHandler.result
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        msg = "Spotify connected! You can close this tab." if ok else "Could not connect Spotify. Please try again."
        self.wfile.write(f"<html><body style='font-family:sans-serif'><h2>{msg}</h2></body></html>".encode())

    def log_message(self, *args):
        pass


class SpotifyScreen(NowPlayingScreen):
    id = "spotify"
    name = "Spotify"
    refresh_s = 3
    rotation_default = False
    accent = GREEN
    fields = [Field("client_id", "Spotify app Client ID", "str", "")]
    actions = [("connect", "Connect account"), ("disconnect", "Disconnect")]
    help_text = ("1. Create an app at developer.spotify.com/dashboard (check Web API).\n"
                 f"2. In Redirect URIs, add: {REDIRECT_URI}\n"
                 "3. Copy the Client ID into the field above and click Connect account.")

    def __init__(self):
        super().__init__()
        self.session = requests.Session()
        self.access_token = None
        self.access_expires = 0.0
        self.refresh_token = None
        self.login_state = ""  # message shown in the page during login
        self.art_cache = (None, None)  # (url, PIL image)
        self._load_token()

    # ------------------------------------------------------------ auth
    def _load_token(self):
        try:
            saved = json.loads(TOKEN_FILE.read_text(encoding="utf8"))
            self.refresh_token = saved.get("refresh_token")
        except (OSError, ValueError):
            self.refresh_token = None

    def _save_token(self):
        TOKEN_FILE.write_text(json.dumps({"refresh_token": self.refresh_token}), encoding="utf8")

    def _token_request(self, data):
        r = self.session.post(TOKEN_URL, data=data, timeout=10)
        if r.status_code == 400:
            raise NotConnected(r.json().get("error_description", "invalid login"))
        r.raise_for_status()
        tok = r.json()
        self.access_token = tok["access_token"]
        self.access_expires = time.monotonic() + tok.get("expires_in", 3600) - 60
        if tok.get("refresh_token"):
            self.refresh_token = tok["refresh_token"]
            self._save_token()

    def _ensure_access(self):
        if not self.refresh_token:
            raise NotConnected()
        if self.access_token is None or time.monotonic() >= self.access_expires:
            self._token_request({"grant_type": "refresh_token", "refresh_token": self.refresh_token,
                                 "client_id": self.settings["client_id"].strip()})

    def _login(self):
        client_id = str(self.settings["client_id"]).strip()
        if not client_id:
            self.login_state = "Fill in the Client ID before connecting"
            return
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(16)
        url = AUTH_URL + "?" + urllib.parse.urlencode({
            "client_id": client_id, "response_type": "code", "redirect_uri": REDIRECT_URI, "scope": SCOPES,
            "code_challenge_method": "S256", "code_challenge": challenge, "state": state})
        try:
            server = HTTPServer(("127.0.0.1", REDIRECT_PORT), _CallbackHandler)
        except OSError:
            self.login_state = f"Port {REDIRECT_PORT} is in use, close the other program and try again"
            return
        server.timeout = 1
        _CallbackHandler.result = None
        self.login_state = "Waiting for the login in the browser..."
        webbrowser.open(url)
        deadline = time.monotonic() + LOGIN_TIMEOUT_S
        try:
            while _CallbackHandler.result is None and time.monotonic() < deadline:
                server.handle_request()
        finally:
            server.server_close()

        result = _CallbackHandler.result
        if not result:
            self.login_state = "Timed out, please try again"
        elif result.get("state") != state or "code" not in result:
            self.login_state = f"Login refused: {result.get('error', 'invalid response')}"
        else:
            try:
                self._token_request({"grant_type": "authorization_code", "code": result["code"],
                                     "redirect_uri": REDIRECT_URI, "client_id": client_id,
                                     "code_verifier": verifier})
                self.login_state = "Connected ✓"
            except Exception as e:
                logger.warning(f"Spotify token exchange failed: {e}")
                self.login_state = f"Could not get the token: {e}"
        self.version += 1

    def run_action(self, action_id):
        if action_id == "connect":
            threading.Thread(target=self._login, daemon=True, name="spotify-login").start()
        elif action_id == "disconnect":
            self.refresh_token = self.access_token = None
            try:
                TOKEN_FILE.unlink()
            except OSError:
                pass
            self.data = None
            self.login_state = "Disconnected"
            self.version += 1

    def on_settings_changed(self, old):
        self.access_token = None  # client id changed: get a new access token

    def status_line(self):
        if self.login_state:
            return self.login_state
        return "Connected" if self.refresh_token else "Not connected"

    # ------------------------------------------------------------ data
    def fetch(self):
        self._ensure_access()
        r = self.session.get(PLAYER_URL, params={"additional_types": "episode"},
                             headers={"Authorization": f"Bearer {self.access_token}"}, timeout=8)
        if r.status_code == 401:
            self.access_token = None
            raise NotConnected("session expired")
        if r.status_code == 204 or not r.content:
            self.fetched_at = time.monotonic()
            return {"item": None}
        r.raise_for_status()
        body = r.json()
        item = body.get("item")
        self.fetched_at = time.monotonic()
        if not item:
            return {"item": None}

        if item.get("type") == "episode":
            subtitle, album, images = item.get("show", {}).get("name", ""), "Podcast", item.get("images") or []
        else:
            subtitle = ", ".join(a["name"] for a in item.get("artists", []))
            album = item.get("album", {}).get("name", "")
            images = item.get("album", {}).get("images") or []
        art_url = images[1]["url"] if len(images) > 1 else (images[0]["url"] if images else None)
        return {"item": {"id": item.get("id"), "title": item.get("name", ""), "subtitle": subtitle, "album": album,
                         "duration": item.get("duration_ms") or 1, "progress": body.get("progress_ms") or 0,
                         "playing": body.get("is_playing", False), "art": self._art(art_url)}}

    def _art(self, url):
        if not url:
            return None
        if self.art_cache[0] != url:
            r = self.session.get(url, timeout=8)
            r.raise_for_status()
            self.art_cache = (url, Image.open(io.BytesIO(r.content)).convert("RGB"))
        return self.art_cache[1]

    def describe_error(self, e):
        if isinstance(e, NotConnected):
            return "Connect your account in the Spotify page"
        return super().describe_error(e)

    def led_color(self):
        return GREEN
