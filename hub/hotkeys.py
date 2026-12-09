# SPDX-License-Identifier: GPL-3.0-or-later
#
# Global keyboard shortcuts (they work while another program has the focus). Windows only: the system
# offers RegisterHotKey there, while the other systems would need an extra library or special permissions.

import platform
import threading

from library.log import logger

MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x0001, 0x0002, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012

# action -> (label shown in the window, virtual key code): all with Ctrl + Alt
SHORTCUTS = {"next": ("Ctrl + Alt + N: next screen", ord("N")),
             "pomodoro": ("Ctrl + Alt + P: start / pause the Pomodoro", ord("P")),
             "timer": ("Ctrl + Alt + T: start / pause the timer or stopwatch", ord("T"))}


def supported() -> bool:
    return platform.system() == "Windows"


class Hotkeys:
    """Registers the shortcuts in its own thread (Windows delivers them to the thread that registered)."""

    def __init__(self, on_action):
        self.on_action = on_action  # called with the action name, from the hotkey thread
        self.thread = None
        self.thread_id = None
        self.failed = []  # labels of the shortcuts another program already uses

    def set_enabled(self, enabled: bool):
        if not supported():
            return
        if enabled and self.thread is None:
            self.thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)
            self.thread.start()
        elif not enabled and self.thread is not None:
            import ctypes
            if self.thread_id:
                ctypes.windll.user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
            self.thread.join(timeout=2)
            self.thread, self.thread_id = None, None

    def _run(self):
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        self.thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        ids, self.failed = {}, []
        for number, (action, (label, key)) in enumerate(SHORTCUTS.items(), start=1):
            if user32.RegisterHotKey(None, number, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, key):
                ids[number] = action
            else:
                self.failed.append(label)
                logger.warning(f"Shortcut already in use by another program: {label}")
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in ids:
                try:
                    self.on_action(ids[msg.wParam])
                except Exception as e:
                    logger.warning(f"Shortcut failed: {type(e).__name__}")
        for number in ids:
            user32.UnregisterHotKey(None, number)
