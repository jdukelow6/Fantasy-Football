"""College prospects for the next NFL draft, and a projected mock draft.

Sources (free, no key):
- ESPN's draft big board: the top prospects with overall and position rank,
  school, class, height/weight and a short scouting report.
- ESPN college football: each school's conference and each prospect's stats
  for the latest college season.
- ESPN NFL standings: the projected draft order.

Everything is saved in data/prospects_<year>.json and refreshed once a day.

The mock draft is the app's own projection, not an expert's mock:
- Draft order: teams outside the playoff picture by record, worst first, then
  teams in playoff position (picks 19-32) by record. Ties are broken by point
  differential. Traded and compensatory picks aren't known, so every team
  picks once a round.
- Each team takes the best player left on ESPN's board, except that it looks
  at the next few players to skip a position it doesn't need: a quarterback in
  the first two rounds when its starter is a top-14 fantasy QB aged 34 or under,
  and a second player at a position it already took in this mock.
"""
import html
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import db
from sleeper import _get

CORE = "https://sports.core.api.espn.com/v2/sports/football"
STANDINGS = "https://site.api.espn.com/apis/v2/sports/football/nfl/standings?season={season}"
REFRESH = 24 * 3600
WINDOW = 4                       # how many of the best available players a team considers
FANTASY = ("QB", "RB", "WR", "TE")
ESPN_TO_SLEEPER = {"WSH": "WAS"}  # NFL abbreviations that differ between ESPN and Sleeper

# ESPN stat name -> our key, per category. Season totals for the latest college season.
STATS = {
    "general": {"gamesPlayed": "gp"},
    "passing": {"completions": "pass_cmp", "passingAttempts": "pass_att", "completionPct": "cmp_pct",
                "passingYards": "pass_yd", "passingTouchdowns": "pass_td", "interceptions": "pass_int"},
    "rushing": {"rushingAttempts": "rush_att", "rushingYards": "rush_yd", "yardsPerRushAttempt": "ypc",
                "rushingTouchdowns": "rush_td"},
    "receiving": {"receptions": "rec", "receivingYards": "rec_yd", "yardsPerReception": "ypr",
                  "receivingTouchdowns": "rec_td"},
    "defensive": {"totalTackles": "tkl", "sacks": "sack", "tacklesForLoss": "tfl", "passesDefended": "pd"},
    "defensiveInterceptions": {"interceptions": "def_int"},
}

_lock = threading.Lock()


def _path(year):
    return os.path.join(db.ROOT, "data", f"prospects_{year}.json")


def _clean(text):
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def _attr(rec, name):
    for a in rec.get("attributes") or []:
        if a.get("name") == name and a.get("value"):
            return int(a["value"])
    return None


def _school(team_ref):
    """{id, name, abbr, conference} for a college team."""
    t = _get(team_ref, timeout=30)
    conf = None
    if t.get("groups", {}).get("$ref"):
        try:
            g = _get(t["groups"]["$ref"], timeout=30)
            conf = g.get("shortName") or g.get("name")
        except Exception:
            pass
    return {"id": t.get("id"), "name": t.get("location") or t.get("shortDisplayName"),
            "abbr": t.get("abbreviation"), "conference": conf}


def _stats(athlete_id, season):
    url = f"{CORE}/leagues/college-football/seasons/{season}/types/2/athletes/{athlete_id}/statistics"
    try:
        d = _get(url, timeout=30)
    except Exception:
        return {}
    out = {}
    for cat in d.get("splits", {}).get("categories", []):
        wanted = STATS.get(cat.get("name"), {})
        for s in cat.get("stats", []):
            key = wanted.get(s.get("name"))
            if key and s.get("value") is not None:
                out[key] = round(float(s["value"]), 1)
    # Drop all-zero categories so a receiver doesn't show "0 pass yd".
    return {k: v for k, v in out.items() if v or k == "gp"}


def _prospect(ref, stats_season):
    rec = _get(ref, timeout=30)
    pos = (rec.get("position") or {}).get("abbreviation")
    athlete_id = (rec.get("athlete") or {}).get("$ref", "").split("/athletes/")[-1].split("?")[0] or None
    exp = None
    if rec.get("athlete", {}).get("$ref"):
        try:
            a = _get(rec["athlete"]["$ref"], timeout=30)
            exp = (a.get("experience") or {}).get("abbreviation")
        except Exception:
            pass
    report = next((_clean(x.get("text")) for x in rec.get("analysis") or [] if x.get("type") == "predraft"), "")
    return {
        "id": rec.get("id"),
        "athlete_id": athlete_id,
        "name": rec.get("displayName") or rec.get("fullName"),
        "position": pos,
        "rank": _attr(rec, "overall"),
        "pos_rank": _attr(rec, "rank"),
        "height": rec.get("height"),
        "weight": rec.get("weight"),
        "class": exp,
        "team_ref": (rec.get("team") or {}).get("$ref"),
        "report": report,
        "stats": _stats(athlete_id, stats_season) if athlete_id else {},
    }


def _fetch(year):
    listing = _get(f"{CORE}/leagues/nfl/seasons/{year}/draft/athletes?limit=300", timeout=30)
    refs = [i["$ref"] for i in listing.get("items", [])]
    with ThreadPoolExecutor(max_workers=8) as pool:
        players = [p for p in pool.map(lambda r: _prospect(r, year - 1), refs) if p.get("name")]
        team_refs = sorted({p["team_ref"] for p in players if p["team_ref"]})
        schools = dict(zip(team_refs, pool.map(_school, team_refs)))
    for p in players:
        s = schools.get(p.pop("team_ref"), None) or {}
        p.update(school=s.get("name"), school_id=s.get("id"), school_abbr=s.get("abbr"), conference=s.get("conference"))
    players.sort(key=lambda p: (p["rank"] or 999, p["name"]))
    return {"draft_year": year, "fetched_at": time.time(), "players": players}


def board(year, force=False):
    """The cached big board for a draft year, refreshed daily. Falls back to
    the saved copy when ESPN can't be reached."""
    path = _path(year)
    with _lock:
        saved = None
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
        if saved and not force and time.time() - saved.get("fetched_at", 0) < REFRESH:
            return saved
        try:
            data = _fetch(year)
        except Exception as e:
            if saved:
                return {**saved, "stale": str(e)}
            raise
        if not data["players"]:
            if saved:
                return saved
            raise RuntimeError(f"ESPN has no {year} draft prospects yet")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
        return data


# ---------------------------------------------------------------- mock draft
def draft_order(season):
    """Projected first-round order from current standings: [{team, record, playoff}]."""
    d = _get(STANDINGS.format(season=season), timeout=30)
    teams = []
    for conf in d.get("children", []):
        for e in conf.get("standings", {}).get("entries", []):
            st = {s["name"]: s for s in e.get("stats", [])}
            val = lambda k: (st.get(k) or {}).get("value") or 0
            abbr = e["team"]["abbreviation"]
            seed = int(val("playoffSeed") or 99)
            teams.append({
                "team": ESPN_TO_SLEEPER.get(abbr, abbr),
                "record": f"{int(val('wins'))}-{int(val('losses'))}" + (f"-{int(val('ties'))}" if val("ties") else ""),
                "win_pct": val("winPercent"), "diff": val("differential"),
                "playoff": seed <= 7,
            })
    teams.sort(key=lambda t: (t["playoff"], t["win_pct"], t["diff"]))
    return teams


def _qb_situation(season):
    """{team: (qb name, QB rank by fantasy points per game)} for teams set at QB."""
    import rankings
    try:
        rows = rankings.season_rankings(season, 1, 18, metric="ppg", min_games=4)["rows"]
    except Exception:
        return {}
    qbs = sorted((r for r in rows if r.get("position") == "QB" and r.get("team")), key=lambda r: -(r.get("ppg") or 0))
    out = {}
    for i, r in enumerate(qbs[:14]):
        if r["team"] not in out and (r.get("age") or 0) <= 34:
            out[r["team"]] = (r["name"], i + 1)
    return out


def mock_draft(season, year):
    data = board(year)
    order = draft_order(season)
    qb_set = _qb_situation(season)
    available = list(data["players"])
    taken_pos = {}
    picks = []
    n = 0
    while available:
        rnd, slot = n // len(order) + 1, n % len(order) + 1
        t = order[slot - 1]
        team = t["team"]

        def why_skip(p):
            if p["position"] == "QB" and rnd <= 2 and team in qb_set:
                name, rk = qb_set[team]
                return f"set at QB with {name} (QB{rk} in fantasy points per game)"
            if p["position"] in taken_pos.get(team, ()):
                return f"already took a {p['position']} in this mock"
            return None

        window = available[:WINDOW]
        choice = next((p for p in window if not why_skip(p)), available[0])
        passed = [(p, why_skip(p)) for p in window[:window.index(choice)]] if choice in window else []
        reason = "Best player available" if not passed else \
            "Passed on " + "; ".join(f"{p['name']} ({p['position']}): {w}" for p, w in passed)
        available.remove(choice)
        taken_pos.setdefault(team, set()).add(choice["position"])
        n += 1
        picks.append({"overall": n, "round": rnd, "pick": slot, "team": team, "record": t["record"],
                      "prospect": choice["id"], "reason": reason})
    by_id = {p["prospect"]: p for p in picks}
    players = []
    for p in data["players"]:
        pk = by_id.get(p["id"])
        players.append({**p, "proj_pick": pk and pk["overall"], "proj_round": pk and pk["round"],
                        "proj_slot": pk and pk["pick"], "proj_team": pk and pk["team"], "proj_reason": pk and pk["reason"]})
    return {"draft_year": year, "season": season, "fetched_at": data["fetched_at"], "stale": data.get("stale"),
            "order": order, "picks": picks, "players": players}
