# SPDX-License-Identifier: GPL-3.0-or-later
#
# Single instance: two hubs would fight for the display's serial port. The first instance listens on a
# local TCP port; a second one finds the port taken, asks the first to show its window and exits.

import platform
import socket
import threading

from library.log import logger

PORT = 47821  # loopback only
MAGIC = b"screen-hub\n"  # sent by the running instance, so a stranger using the port is not mistaken for it


def _notify(command: bytes) -> bool:
    """Send a command to the running instance. False if whatever holds the port is not a Screen Hub."""
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=2) as conn:
            conn.settimeout(2)
            if conn.recv(len(MAGIC)) != MAGIC:
                return False
            conn.sendall(command)
            return True
    except OSError:
        return False


def _serve(server: socket.socket, on_show):
    while True:
        try:
            conn, _ = server.accept()
        except OSError:
            return
        try:
            with conn:
                conn.settimeout(2)
                conn.sendall(MAGIC)
                if conn.recv(16).strip() == b"show":
                    on_show()
        except OSError:
            pass


def acquire(on_show, show_existing: bool = True) -> bool:
    """True if this is the only instance (on_show is then called whenever another start asks for the window).
    False if another instance is already running: the caller must exit."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if platform.system() == "Windows":  # without this, Windows lets two processes bind the same port
        server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        server.bind(("127.0.0.1", PORT))
        server.listen(4)
    except OSError:
        server.close()
        if _notify(b"show\n" if show_existing else b"ping\n"):
            return False
        logger.warning(f"Port {PORT} is used by another program: cannot check for a running Screen Hub")
        return True
    threading.Thread(target=_serve, args=(server, on_show), daemon=True, name="single-instance").start()
    return True
