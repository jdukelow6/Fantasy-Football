"""NFL scores ticker: this week's games from ESPN's public scoreboard.

ESPN's scoreboard with no date returns the current week: finished games with
final scores, games in progress with the clock, and upcoming kickoffs.
Cached for a minute (live scores) so the ticker can refresh without hammering ESPN.
"""
import threading
import time

from sleeper import _get
from weather import ESPN_SCOREBOARD, ESPN_TO_SLEEPER

CACHE_SECONDS = 60
SEASON_TYPES = {1: "Preseason", 2: "Week", 3: "Playoffs", 4: "Off-season"}
_cache = {"at": 0, "data": None}
_lock = threading.Lock()


def _fetch():
    data = _get(ESPN_SCOREBOARD) or {}
    games = []
    for ev in data.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        st = (ev.get("status") or {}).get("type") or {}
        sides = {}
        for c in comp.get("competitors", []):
            t = c.get("team") or {}
            abbr = t.get("abbreviation", "")
            sides[c.get("homeAway")] = {
                "team": ESPN_TO_SLEEPER.get(abbr, abbr),
                "name": t.get("shortDisplayName") or t.get("displayName") or abbr,
                "score": c.get("score"),
                "winner": bool(c.get("winner")),
                "record": ((c.get("records") or [{}])[0]).get("summary"),
            }
        games.append({
            "id": ev.get("id"),
            "kickoff": ev.get("date"),
            "state": st.get("state") or "pre",  # pre / in / post
            "detail": st.get("shortDetail") or "",
            "completed": bool(st.get("completed")),
            "away": sides.get("away"), "home": sides.get("home"),
            "broadcast": ", ".join(n for b in comp.get("broadcasts") or [] for n in b.get("names") or []),
        })
    games.sort(key=lambda g: g["kickoff"] or "")
    season = data.get("season") or {}
    week = (data.get("week") or {}).get("number")
    stype = season.get("type")
    label = f"Week {week}" if stype == 2 and week else SEASON_TYPES.get(stype, "NFL")
    if stype == 3:
        label = "Playoffs"
    return {"label": label, "season": season.get("year"), "games": games, "fetched_at": int(time.time())}


def scoreboard():
    with _lock:
        if _cache["data"] and time.time() - _cache["at"] < CACHE_SECONDS:
            return _cache["data"]
    try:
        data = _fetch()
    except Exception:
        if _cache["data"]:
            return _cache["data"]  # ESPN unreachable: keep showing the last scores
        raise
    with _lock:
        _cache.update(at=time.time(), data=data)
    return data
