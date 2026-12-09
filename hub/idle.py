# SPDX-License-Identifier: GPL-3.0-or-later
#
# Time since the user last touched the keyboard or the mouse. Windows only for now: the other systems
# have no way to ask that works everywhere, so they report None ("unknown") and nothing is done.

import platform


def idle_seconds():
    """Seconds without keyboard / mouse input, or None when the system cannot tell."""
    if platform.system() != "Windows":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class LastInput(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        info = LastInput()
        info.cbSize = ctypes.sizeof(info)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        ticks = ctypes.windll.kernel32.GetTickCount()
        return ((ticks - info.dwTime) & 0xFFFFFFFF) / 1000  # both wrap around every 49 days
    except Exception:
        return None


def supported() -> bool:
    return idle_seconds() is not None
