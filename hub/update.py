# SPDX-License-Identifier: GPL-3.0-or-later
#
# New version notice: asks GitHub for the latest release once a day and tells the window when it is newer
# than the running version. Nothing is downloaded or installed: the user is sent to the release page.

import threading

import requests

from hub import __version__
from library.log import logger

REPO = "MuriloTeshima/screen-hub"
PROJECT_URL = f"https://github.com/{REPO}"
LATEST_RELEASE_API = f"https://api.github.com/repos/{REPO}/releases/latest"
CHECK_EVERY_S = 24 * 3600
FIRST_CHECK_DELAY_S = 10  # let the hub start before using the network


def parse_version(text: str):
    """'v1.2.3' -> (1, 2, 3). None when it does not look like a version."""
    try:
        return tuple(int(part) for part in text.strip().lstrip("vV").split("."))
    except (AttributeError, ValueError):
        return None


def is_newer(candidate: str, current: str = __version__) -> bool:
    new, cur = parse_version(candidate), parse_version(current)
    return bool(new and cur and new > cur)


class UpdateChecker:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self.available = None  # version string of a newer release, or None
        self.url = f"{PROJECT_URL}/releases/latest"  # page to open for the download
        self.status = ""  # shown in the About page
        self.wake = threading.Event()
        self.forced = False

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="update-check").start()

    def check_now(self):
        """Check right away, even when the automatic check is off."""
        self.forced = True
        self.wake.set()

    def _loop(self):
        self.wake.wait(FIRST_CHECK_DELAY_S)
        while True:
            self.wake.clear()
            if self.enabled or self.forced:
                self.forced = False
                self.check()
            self.wake.wait(CHECK_EVERY_S)

    def check(self):
        self.status = "Checking..."
        try:
            r = requests.get(LATEST_RELEASE_API, timeout=10, headers={"Accept": "application/vnd.github+json",
                                                                      "User-Agent": "screen-hub"})
            r.raise_for_status()
            release = r.json()
            tag = release.get("tag_name", "")
            if is_newer(tag):
                self.available = tag.lstrip("vV")
                self.url = release.get("html_url") or self.url
                self.status = f"Version {self.available} is available"
            else:
                self.available = None
                self.status = "You have the latest version"
        except Exception as e:
            logger.warning(f"Update check failed: {e}")
            self.status = "Could not check for a new version"
