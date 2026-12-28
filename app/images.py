"""Player headshots and team logos from Sleeper's image server (and, for college
prospects, ESPN's), saved locally.

Each image is downloaded the first time it's asked for and kept in data/img, so
after that the app shows it without going online. Headshots that Sleeper doesn't
have are remembered for a week so we don't keep asking.
"""
import os
import re
import threading
import time
import urllib.error
import urllib.request

import db
import sleeper

IMG_DIR = os.path.join(db.ROOT, "data", "img")
MISSING_RETRY = 7 * 24 * 3600   # retry a missing image after a week
STALE = 60 * 24 * 3600          # refresh headshots after ~2 months (new team photos)

KINDS = {
    # kind: (id pattern, Sleeper URL, file extension, content type)
    "player": (re.compile(r"^\d{1,10}$"), "https://sleepercdn.com/content/nfl/players/thumb/{id}.jpg", "jpg", "image/jpeg"),
    "team": (re.compile(r"^[A-Za-z]{2,3}$"), "https://sleepercdn.com/images/team_logos/nfl/{id}.png", "png", "image/png"),
    # College prospects (ESPN): headshot by ESPN college athlete ID, school logo by ESPN team ID.
    # Sleeper user avatars (league members' team pictures).
    "avatar": (re.compile(r"^[0-9a-f]{8,40}$"), "https://sleepercdn.com/avatars/thumbs/{id}", "png", "image/png"),
    "cfbp": (re.compile(r"^\d{1,10}$"), "https://a.espncdn.com/i/headshots/college-football/players/full/{id}.png", "png", "image/png"),
    "cfbt": (re.compile(r"^\d{1,6}$"), "https://a.espncdn.com/i/teamlogos/ncaa/500/{id}.png", "png", "image/png"),
    # Fantasy sites' own icons, for the league pills: /img/site/sleeper, /img/site/espn, /img/site/cbs
    "site": (re.compile(r"^(sleeper|espn|cbs)$"), "{id}", "img", None),
}
SITE_ICONS = {  # (address, content type)
    "sleeper": ("https://sleeper.com/favicon.ico", "image/x-icon"),
    "espn": ("https://a.espncdn.com/wireless/mw5/r1/images/bookmark-icons-v2/espn-icon-180x180.png", "image/png"),
    "cbs": ("https://www.cbssports.com/apple-touch-icon.png", "image/png"),
}
LOGOS = ("team", "cfbt", "site")  # logos don't change, so they're never refreshed

_locks = {}
_locks_guard = threading.Lock()


def _lock(key):
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def get(kind, ident):
    """Return (bytes, content_type), or None if there's no such image."""
    if kind not in KINDS:
        return None
    pattern, url, ext, ctype = KINDS[kind]
    if not pattern.match(ident or ""):
        return None
    ident = ident.lower()
    if kind == "site":
        url, ctype = SITE_ICONS[ident]
    folder = os.path.join(IMG_DIR, kind)
    path = os.path.join(folder, f"{ident}.{ext}")
    missing = path + ".missing"

    with _lock(path):
        now = time.time()
        if os.path.isfile(missing) and now - os.path.getmtime(missing) < MISSING_RETRY:
            return None
        fresh = os.path.isfile(path) and (kind in LOGOS or now - os.path.getmtime(path) < STALE)
        if not fresh:
            os.makedirs(folder, exist_ok=True)
            try:
                req = urllib.request.Request(url.format(id=ident), headers={"User-Agent": sleeper.USER_AGENT})
                with urllib.request.urlopen(req, timeout=20, context=sleeper._SSL) as resp:
                    data = resp.read()
                tmp = path + ".tmp"
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, path)
                if os.path.exists(missing):
                    os.remove(missing)
            except urllib.error.HTTPError as e:
                if e.code in (403, 404):
                    open(missing, "w").close()
                    if os.path.isfile(path):
                        os.remove(path)
                    return None
                if not os.path.isfile(path):  # temporary error: no cache to fall back on
                    return None
            except OSError:
                if not os.path.isfile(path):  # offline: use the old copy if we have one
                    return None
        with open(path, "rb") as f:
            return f.read(), ctype
