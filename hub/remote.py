# SPDX-License-Identifier: GPL-3.0-or-later
#
# Local control: a small HTTP server on 127.0.0.1 so that scripts, shortcuts or a Stream Deck can change the
# screen or press the buttons of a screen. Off by default (Preferences page).
#
# It only listens on the loopback address, and it refuses what a web page open in a browser could send: a
# request with an Origin, one marked as coming from another site, or one addressed to a name that is not
# this computer (DNS rebinding). Opening an address by hand or from a program has none of these.

import json
import platform
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from library.log import logger

HOST = "127.0.0.1"
LOCAL_NAMES = ("127.0.0.1", "localhost")
COMMANDS = (("status", "what is showing, the screens and their actions"),
            ("next", "next screen of the rotation"),
            ("screen/<id>", "show one screen"),
            ("rotate", "back to the automatic rotation"),
            ("action/<id>/<action>", "press a button of a screen, e.g. action/pomodoro/toggle"),
            ("reconnect", "start the display again"))


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows "reuse address" would let two programs listen on the same port at the same time
    allow_reuse_address = platform.system() != "Windows"


def allowed(headers) -> bool:
    """False for a request that a web page made (or one that reached us through another host name)."""
    host = (headers.get("Host") or "").rsplit(":", 1)[0].strip().lower()
    if host not in LOCAL_NAMES:
        return False
    if headers.get("Origin"):
        return False
    return (headers.get("Sec-Fetch-Site") or "none").lower() in ("none", "same-origin")


class Remote:
    def __init__(self, handle):
        self.handle = handle  # handle(["screen", "clock"]) -> (HTTP status, dict), called from a server thread
        self.server = None
        self.port = None
        self.error = ""  # why the server is not running although it is enabled

    def address(self) -> str:
        return f"http://{HOST}:{self.port}" if self.server else ""

    def configure(self, enabled: bool, port: int):
        if self.server and (not enabled or port != self.port):
            self.stop()
        if not enabled:
            self.error = ""
        elif self.server is None:
            self._start(port)

    def _start(self, port):
        remote = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if not allowed(self.headers):
                    return self._answer(403, {"ok": False, "error": "Requests from web pages are refused"})
                parts = [unquote(part) for part in urlsplit(self.path).path.split("/") if part]
                try:
                    status, body = remote.handle(parts)
                except Exception as e:
                    logger.warning(f"Local control failed: {type(e).__name__}")
                    status, body = 500, {"ok": False, "error": "Internal error"}
                self._answer(status, body)

            do_POST = do_GET

            def _answer(self, status, body):
                data = json.dumps(body, ensure_ascii=False, indent=1).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):  # not to the console
                pass

        try:
            self.server = Server((HOST, port), Handler)
        except OSError:
            self.server, self.error = None, f"Port {port} is in use by another program"
            logger.warning(f"Local control: {self.error}")
            return
        self.port, self.error = self.server.server_address[1], ""
        threading.Thread(target=self.server.serve_forever, name="remote", daemon=True).start()
        logger.info(f"Local control listening on {self.address()}")

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
