# SPDX-License-Identifier: GPL-3.0-or-later
#
# GitHub status: your open PRs with CI status, PRs waiting for your review, unread notifications.
#
# Authentication: a classic personal access token (https://github.com/settings/tokens), scopes
# "notifications" (+ "repo" to see private repos), typed in the GitHub page of the window or, when that field
# is empty, taken from the GITHUB_TOKEN environment variable.
# Fallbacks: on Windows the user-level GITHUB_TOKEN saved with setx (even if this process was started
# before it was set), then the GitHub CLI token ("gh auth token").

import os
import platform
import shutil
import subprocess

import requests
from PIL import Image, ImageDraw

from hub import prefs
from hub.screens.base import Screen, Field, font, ellipsize, FONT_BOLD, FONT_REGULAR
from library.log import logger

API = "https://api.github.com"
MAX_PRS = 20  # PRs fetched per category

BG = (13, 17, 23)
TILE = (22, 27, 34)
FG = (230, 237, 243)
DIM = (125, 133, 144)
GREEN = (63, 185, 80)
RED = (248, 81, 73)
YELLOW = (210, 153, 34)
PURPLE = (163, 113, 247)
BLUE = (88, 166, 255)

PR_FIELDS = """
  ... on PullRequest {
    number title isDraft reviewDecision
    repository { name }
    commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }
  }
"""
QUERY = """
query($mine: String!, $review: String!, $n: Int!) {
  mine: search(query: $mine, type: ISSUE, first: $n) { issueCount nodes { %s } }
  review: search(query: $review, type: ISSUE, first: $n) { issueCount nodes { %s } }
}
""" % (PR_FIELDS, PR_FIELDS)

CI_ORDER = {"FAILURE": 0, "ERROR": 0, "PENDING": 1, "EXPECTED": 1, None: 2, "SUCCESS": 3}


class TokenMissing(Exception):
    pass


def get_token() -> str:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token and platform.system() == "Windows":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                token = str(winreg.QueryValueEx(key, "GITHUB_TOKEN")[0]).strip()
        except OSError:
            pass
    if not token and shutil.which("gh"):
        try:
            kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if platform.system() == "Windows" else {}
            token = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10,
                                   **kwargs).stdout.strip()
        except Exception:
            pass
    return token


def ci_color(state):
    if state in ("FAILURE", "ERROR"):
        return RED
    if state in ("PENDING", "EXPECTED"):
        return YELLOW
    if state == "SUCCESS":
        return GREEN
    return DIM


def draw_ci_icon(d, cx, cy, r, state):
    color = ci_color(state)
    if state in ("FAILURE", "ERROR"):  # X
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)
        k = r * 0.45
        d.line((cx - k, cy - k, cx + k, cy + k), fill=BG, width=max(2, r // 3))
        d.line((cx - k, cy + k, cx + k, cy - k), fill=BG, width=max(2, r // 3))
    elif state == "SUCCESS":  # check mark
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)
        d.line([(cx - r * 0.5, cy), (cx - r * 0.1, cy + r * 0.4), (cx + r * 0.5, cy - r * 0.35)],
               fill=BG, width=max(2, r // 3))
    elif state in ("PENDING", "EXPECTED"):  # ring with dot
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=color, width=max(2, r // 3))
        d.ellipse((cx - r * 0.3, cy - r * 0.3, cx + r * 0.3, cy + r * 0.3), fill=color)
    else:  # no CI
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=color, width=max(1, r // 4))


class GitHubScreen(Screen):
    id = "github"
    name = "GitHub"
    refresh_s = 60  # GitHub asks clients not to poll notifications more often than this
    fields = [Field("token", "Personal access token", "secret", "")]
    help_text = ("Create a classic token at github.com/settings/tokens with the \"notifications\" scope (add \"repo\" "
                 "to see private repositories) and paste it here. It is saved only on this computer.\n"
                 "Leave it empty to use the GITHUB_TOKEN environment variable or the GitHub CLI login.")

    def __init__(self):
        super().__init__()
        self.token = None
        self.session = None
        self.login = None
        self.notif_cache = None
        self.notif_last_modified = None

    # ------------------------------------------------------------ data
    def _connect(self):
        token = str(self.settings.get("token") or "").strip() or get_token()
        if not token:
            raise TokenMissing()
        if token != self.token:  # (re)create the session when the token changes
            self.token = token
            self.session = requests.Session()
            self.session.headers.update({"Authorization": f"Bearer {token}",
                                         "Accept": "application/vnd.github+json",
                                         "User-Agent": "turing-smart-screen-hub"})
            self.login = None
            self.notif_cache = self.notif_last_modified = None

    @staticmethod
    def _pr(node, review=False):
        rollup = None
        commits = node.get("commits", {}).get("nodes") or []
        if commits and commits[0]["commit"]["statusCheckRollup"]:
            rollup = commits[0]["commit"]["statusCheckRollup"]["state"]
        return {"repo": node["repository"]["name"], "number": node["number"], "title": node["title"],
                "draft": node["isDraft"], "ci": rollup, "decision": node.get("reviewDecision"), "review": review}

    def fetch(self):
        self._connect()
        if self.login is None:
            r = self.session.get(f"{API}/user", timeout=10)
            r.raise_for_status()
            self.login = r.json()["login"]

        variables = {"mine": f"is:pr is:open archived:false author:{self.login} sort:updated-desc",
                     "review": f"is:pr is:open archived:false review-requested:{self.login} sort:updated-desc",
                     "n": MAX_PRS}
        r = self.session.post(f"{API}/graphql", json={"query": QUERY, "variables": variables}, timeout=15)
        r.raise_for_status()
        body = r.json()
        if "errors" in body:
            raise RuntimeError(body["errors"][0].get("message"))
        data = body["data"]
        return {"login": self.login,
                "mine": [self._pr(n) for n in data["mine"]["nodes"] if n],
                "mine_count": data["mine"]["issueCount"],
                "review": [self._pr(n, review=True) for n in data["review"]["nodes"] if n],
                "review_count": data["review"]["issueCount"],
                "notifications": self._fetch_notifications()}

    def _fetch_notifications(self):
        # Conditional request: a 304 answer does not count against the rate limit
        headers = {"If-Modified-Since": self.notif_last_modified} if self.notif_last_modified else {}
        r = self.session.get(f"{API}/notifications", params={"per_page": 50}, headers=headers, timeout=10)
        if r.status_code == 304 and self.notif_cache is not None:
            return self.notif_cache
        if r.status_code in (401, 403):
            logger.warning("Cannot read notifications: token needs the 'notifications' scope (classic token)")
            return None
        r.raise_for_status()
        self.notif_last_modified = r.headers.get("Last-Modified")
        count = len(r.json())
        self.notif_cache = f"{count}+" if 'rel="next"' in r.headers.get("Link", "") else str(count)
        return self.notif_cache

    def describe_error(self, e):
        if isinstance(e, TokenMissing):
            return "Set a token in the GitHub page"
        if isinstance(e, requests.HTTPError):
            code = e.response.status_code
            return "Invalid or expired token" if code == 401 else f"HTTP error {code}"
        if isinstance(e, requests.RequestException):
            return "No connection"
        return "Failed to read GitHub"

    def led_color(self):
        if not self.data:
            return None
        return RED if any(p["ci"] in ("FAILURE", "ERROR") for p in self.data["mine"]) else GREEN

    # ------------------------------------------------------------ rendering
    def render(self, w, h):
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        s = w / 480
        pad = int(10 * s)
        data = self.data

        # Header
        hy = pad + int(12 * s)
        f_title = font(FONT_BOLD, int(20 * s))
        d.text((pad, hy), "GitHub", font=f_title, fill=FG, anchor="lm")
        if data:
            x = pad + d.textlength("GitHub", font=f_title) + int(8 * s)
            d.text((x, hy), f"@{data['login']}", font=font(FONT_REGULAR, int(15 * s)), fill=DIM, anchor="lm")
        status = prefs.clock(self.last_ok) if self.last_ok else "--:--"
        d.text((w - pad, hy), ("! " if self.error else "") + status, font=font(FONT_REGULAR, int(14 * s)),
               fill=RED if self.error else DIM, anchor="rm")

        if not data:
            f_msg = font(FONT_BOLD, int(18 * s))
            msg = self.error or "Loading..."
            d.text((w // 2, h // 2), ellipsize(d, msg, f_msg, w - 2 * pad), font=f_msg,
                   fill=RED if self.error else DIM, anchor="mm")
            return img

        # Stat tiles
        failing = sum(1 for p in data["mine"] if p["ci"] in ("FAILURE", "ERROR"))
        notif = data["notifications"]
        tiles = [("MY PRS", str(data["mine_count"]), prefs.accent(BLUE)),
                 ("CI FAILING", str(failing), RED if failing else GREEN),
                 ("REVIEWS", str(data["review_count"]), PURPLE if data["review_count"] else DIM),
                 ("NOTIFICATIONS", notif if notif is not None else "?", YELLOW if notif not in (None, "0") else DIM)]
        ty = pad + int(28 * s)
        th = int(62 * s)
        gap = int(6 * s)
        tw = (w - 2 * pad - gap * (len(tiles) - 1)) / len(tiles)
        for i, (label, value, color) in enumerate(tiles):
            x0 = pad + i * (tw + gap)
            d.rounded_rectangle((x0, ty, x0 + tw, ty + th), radius=int(6 * s), fill=TILE)
            d.text((x0 + tw / 2, ty + int(24 * s)), value, font=font(FONT_BOLD, int(30 * s)), fill=color,
                   anchor="mm")
            f_label = font(FONT_BOLD, int(11 * s))
            d.text((x0 + tw / 2, ty + th - int(11 * s)), ellipsize(d, label, f_label, tw - 4), font=f_label,
                   fill=DIM, anchor="mm")

        # PR list: my PRs (failing CI first), then review requests
        prs = sorted(data["mine"], key=lambda p: CI_ORDER.get(p["ci"], 2)) + data["review"]
        y = ty + th + int(8 * s)
        row_h = int(30 * s)
        f_repo = font(FONT_REGULAR, int(11 * s))
        f_pr = font(FONT_REGULAR, int(15 * s))
        f_tag = font(FONT_BOLD, int(10 * s))
        if not prs:
            d.text((w // 2, (y + h) // 2), "No open PRs", font=font(FONT_REGULAR, int(16 * s)), fill=DIM,
                   anchor="mm")
        for p in prs:
            if y + row_h > h - pad // 2:
                break
            cy = y + row_h // 2
            draw_ci_icon(d, pad + int(9 * s), cy, int(8 * s), p["ci"])
            tx = pad + int(26 * s)
            right = w - pad

            tag, tag_color = None, None
            if p["review"]:
                tag, tag_color = "REVIEW", PURPLE
            elif p["draft"]:
                tag, tag_color = "DRAFT", DIM
            elif p["decision"] == "APPROVED":
                tag, tag_color = "APPROVED", GREEN
            elif p["decision"] == "CHANGES_REQUESTED":
                tag, tag_color = "CHANGES", RED
            if tag:
                tw_tag = d.textlength(tag, font=f_tag) + int(10 * s)
                d.rounded_rectangle((right - tw_tag, cy - int(8 * s), right, cy + int(8 * s)), radius=int(4 * s),
                                    outline=tag_color, width=1)
                d.text((right - tw_tag / 2, cy), tag, font=f_tag, fill=tag_color, anchor="mm")
                right -= tw_tag + int(6 * s)

            d.text((tx, y + int(1 * s)), ellipsize(d, f"{p['repo']} #{p['number']}", f_repo, right - tx),
                   font=f_repo, fill=DIM, anchor="lt")
            d.text((tx, y + int(13 * s)), ellipsize(d, p["title"], f_pr, right - tx), font=f_pr,
                   fill=DIM if p["draft"] else FG, anchor="lt")
            y += row_h

        return img
