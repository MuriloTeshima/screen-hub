# SPDX-License-Identifier: GPL-3.0-or-later
#
# Notices from the screens to the user (e.g. "the Pomodoro focus session ended"): a screen calls send()
# from any thread; the window shows them as a notification of the tray icon. The sound is played here,
# with what each system already has (no audio library).

import os
import platform
import queue
import shutil
import subprocess
import threading

from library.log import logger

pending = queue.Queue(maxsize=20)  # (title, message), drained by the window

MAC_SOUND = "/System/Library/Sounds/Glass.aiff"
LINUX_SOUNDS = ("/usr/share/sounds/freedesktop/stereo/complete.oga",
                "/usr/share/sounds/freedesktop/stereo/bell.oga")


def send(title: str, message: str, sound: bool = False, popup: bool = True):
    if popup:
        try:
            pending.put_nowait((title, message))
        except queue.Full:  # nobody is reading (e.g. no window): drop it
            pass
    if sound:
        threading.Thread(target=play_sound, name="notify-sound", daemon=True).start()


def play_sound():
    """Short system sound; silently does nothing when the system offers no way to play one."""
    try:
        system = platform.system()
        if system == "Windows":
            import winsound
            winsound.PlaySound("SystemExclamation", winsound.SND_ALIAS)
        elif system == "Darwin":
            subprocess.run(["afplay", MAC_SOUND], timeout=10)
        else:
            player = shutil.which("paplay") or shutil.which("pw-play") or shutil.which("aplay")
            sound = next((s for s in LINUX_SOUNDS if os.path.exists(s)), None)
            if player and sound and not player.endswith("aplay"):
                subprocess.run([player, sound], timeout=10)
            else:
                print("\a", end="", flush=True)
    except Exception as e:
        logger.debug(f"Could not play the notification sound: {type(e).__name__}")
