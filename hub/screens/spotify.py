# SPDX-License-Identifier: GPL-3.0-or-later
#
# Spotify "now playing": album art, track, artist and progress bar.
#
# Setup (once): create an app at https://developer.spotify.com/dashboard with the redirect URI
# http://127.0.0.1:8888/callback (Web API), copy its Client ID in the Spotify tab of the window and click
# "Conectar conta". Login uses the PKCE flow (no client secret). The refresh token is saved in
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
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from hub.config import MAIN_DIRECTORY
from hub.screens.base import Screen, Field, font, ellipsize, FONT_BOLD, FONT_REGULAR
from library.log import logger

REDIRECT_PORT = 8888
REDIRECT_URI = f"http://127.0.0.1:{REDIRECT_PORT}/callback"
SCOPES = "user-read-currently-playing user-read-playback-state"
AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
PLAYER_URL = "https://api.spotify.com/v1/me/player/currently-playing"
TOKEN_FILE = MAIN_DIRECTORY / "spotify-token.json"
LOGIN_TIMEOUT_S = 180

BG = (12, 12, 14)
FG = (245, 245, 245)
DIM = (175, 175, 182)
GREEN = (30, 215, 96)
TRACK = (80, 80, 86)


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
        msg = "Spotify conectado! Pode fechar esta aba." if ok else "Falha ao conectar o Spotify. Tente de novo."
        self.wfile.write(f"<html><body style='font-family:sans-serif'><h2>{msg}</h2></body></html>".encode())

    def log_message(self, *args):
        pass


class SpotifyScreen(Screen):
    id = "spotify"
    name = "Spotify"
    refresh_s = 3
    rotation_default = False
    fields = [Field("client_id", "Client ID do app Spotify", "str", "")]
    actions = [("connect", "Conectar conta"), ("disconnect", "Desconectar")]
    help_text = ("1. Crie um app em developer.spotify.com/dashboard (marque Web API).\n"
                 f"2. Em Redirect URIs, adicione: {REDIRECT_URI}\n"
                 "3. Copie o Client ID para o campo acima, clique em Aplicar e depois em Conectar conta.")

    def __init__(self):
        super().__init__()
        self.session = requests.Session()
        self.access_token = None
        self.access_expires = 0.0
        self.refresh_token = None
        self.login_state = ""  # message shown in the tab during login
        self.art_cache = (None, None)  # (url, PIL image)
        self.fetched_at = time.monotonic()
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
            raise NotConnected(r.json().get("error_description", "login inválido"))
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
            self.login_state = "Preencha o Client ID e clique em Aplicar antes de conectar"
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
            self.login_state = f"Porta {REDIRECT_PORT} em uso, feche o outro programa e tente de novo"
            return
        server.timeout = 1
        _CallbackHandler.result = None
        self.login_state = "Aguardando login no navegador..."
        webbrowser.open(url)
        deadline = time.monotonic() + LOGIN_TIMEOUT_S
        try:
            while _CallbackHandler.result is None and time.monotonic() < deadline:
                server.handle_request()
        finally:
            server.server_close()

        result = _CallbackHandler.result
        if not result:
            self.login_state = "Tempo esgotado, tente de novo"
        elif result.get("state") != state or "code" not in result:
            self.login_state = f"Login recusado: {result.get('error', 'resposta inválida')}"
        else:
            try:
                self._token_request({"grant_type": "authorization_code", "code": result["code"],
                                     "redirect_uri": REDIRECT_URI, "client_id": client_id,
                                     "code_verifier": verifier})
                self.login_state = "Conectado ✓"
            except Exception as e:
                logger.warning(f"Spotify token exchange failed: {e}")
                self.login_state = f"Falha ao obter o token: {e}"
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
            self.login_state = "Desconectado"
            self.version += 1

    def on_settings_changed(self, old):
        self.access_token = None  # client id changed: get a new access token

    def status_line(self):
        if self.login_state:
            return self.login_state
        return "Conectado" if self.refresh_token else "Não conectado"

    # ------------------------------------------------------------ data
    def fetch(self):
        self._ensure_access()
        r = self.session.get(PLAYER_URL, params={"additional_types": "episode"},
                             headers={"Authorization": f"Bearer {self.access_token}"}, timeout=8)
        if r.status_code == 401:
            self.access_token = None
            raise NotConnected("sessão expirada")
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
            return "Conecte sua conta na aba Spotify"
        return super().describe_error(e)

    def _progress(self, item):
        ms = item["progress"]
        if item["playing"]:
            ms += (time.monotonic() - self.fetched_at) * 1000
        return min(ms, item["duration"])

    def frame_key(self):
        item = (self.data or {}).get("item")
        if not item or not item["playing"]:
            return None
        return int(self._progress(item) / 1000)

    def led_color(self):
        return GREEN

    # ------------------------------------------------------------ rendering
    def render(self, w, h):
        s = min(w / 480, h / 320)
        item = (self.data or {}).get("item")
        if not item:
            img = Image.new("RGB", (w, h), BG)
            d = ImageDraw.Draw(img)
            d.ellipse((w // 2 - int(30 * s), h // 2 - int(70 * s), w // 2 + int(30 * s), h // 2 - int(10 * s)),
                      fill=GREEN)
            msg = self.error or ("Nada tocando" if self.data else "Carregando...")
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
        d.text((tx, ty), "TOCANDO AGORA" if item["playing"] else "PAUSADO", font=font(FONT_BOLD, int(12 * s)),
               fill=GREEN if item["playing"] else DIM, anchor="lt")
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

        # Progress bar
        prog = self._progress(item)
        by = h - pad - int(22 * s)
        bh = max(3, int(5 * s))
        d.rounded_rectangle((pad, by, w - pad, by + bh), radius=bh // 2, fill=TRACK)
        fill_w = (w - 2 * pad) * prog / item["duration"]
        if fill_w > bh:
            d.rounded_rectangle((pad, by, pad + fill_w, by + bh), radius=bh // 2, fill=GREEN)

        def mmss(ms):
            sec = int(ms / 1000)
            return f"{sec // 60}:{sec % 60:02d}"

        f_time = font(FONT_REGULAR, int(12 * s))
        d.text((pad, by + int(10 * s)), mmss(prog), font=f_time, fill=DIM, anchor="lt")
        d.text((w - pad, by + int(10 * s)), mmss(item["duration"]), font=f_time, fill=DIM, anchor="rt")
        return img
