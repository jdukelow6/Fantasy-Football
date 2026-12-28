"""Fantasy Doctor: a player's career injury profile and an injury rating.

Sleeper doesn't publish injury history, only each player's injury today. So
the history is read from the weekly stats stored on this computer: a week the
player's NFL team played without him counts as a missed game. Byes don't count,
and neither do weeks before his first NFL game, or sitting out week 18 after
playing week 17 (rest before the playoffs, after fantasy seasons end). A long run of missed games is
almost always an injury, though it can also be a suspension or a benching.

Rating, 0-100 (100 = durable, 0 = very injury-prone):
  100 - 220 x (share of his team's games he missed, recent seasons weighted more:
               each season back counts half as much)
      - 3 for each absence of 2+ games in the last three seasons (up to 15)
      - a penalty for being injured right now (IR 10, Out 6, Doubtful 3, Questionable 1)
"""
from collections import defaultdict

import db
import rankings

NOW_PENALTY = {"IR": 10, "PUP": 10, "Out": 6, "Doubtful": 3, "Questionable": 1}
SEASON_WEEKS = 18
_team_weeks_cache = {}


def _seasons():
    with db.connect() as conn:
        return sorted(r[0] for r in conn.execute("SELECT DISTINCT season FROM weekly_stats WHERE season_type='regular'"))


def _team_weeks(season):
    """{team: set(weeks the team played)}, read from stats (so byes and unsynced games are left out)."""
    key = (season, db.data_version())
    if key not in _team_weeks_cache:
        tw = defaultdict(set)
        for week, _pid, _pos, team, _opp, st in rankings._load("weekly_stats", season):
            if team and rankings._played(st):
                tw[team].add(week)
        for k in [k for k in _team_weeks_cache if k[1] != key[1]]:
            del _team_weeks_cache[k]  # stats changed since: drop the old copies
        _team_weeks_cache[key] = tw
    return _team_weeks_cache[key]


def _runs(weeks):
    runs, cur = [], []
    for w in weeks:
        if cur and w != cur[-1] + 1:
            runs.append(cur)
            cur = []
        cur.append(w)
    if cur:
        runs.append(cur)
    return runs


def profile(pid):
    with db.connect() as conn:
        p = conn.execute("SELECT player_id, full_name, position, team, age, years_exp, status, injury_status, "
                         "injury_body_part, injury_notes FROM players WHERE player_id=?", (pid,)).fetchone()
    if not p:
        return None
    p = dict(p)
    if p["position"] == "DEF":
        return {"applies": False, "reason": "Team defenses don't get injured as a unit."}
    state = db.get_setting("nfl_state") or {}
    current = str(state.get("season") or "")
    seasons = _seasons()

    # Weeks he played, by season, with the team he played for.
    played = {}
    for s in seasons:
        rows = {w: team for w, pid_, _pos, team, _opp, st in rankings._load("weekly_stats", s)
                if pid_ == pid and rankings._played(st)}
        played[s] = rows
    first = next((s for s in seasons if played[s]), None)
    if not first:
        return {"applies": True, "score": None, "seasons": [], "now": _now(p),
                "message": "No NFL games on record in the seasons stored on this computer."}

    # His rookie season: weeks before his first NFL game that year aren't misses. A veteran whose
    # stored history starts mid-career has no such grace.
    rookie_year = int(current) - int(p["years_exp"]) if current and p.get("years_exp") is not None else None
    debuted = rookie_year is not None and rookie_year < int(first)
    out = []
    for s in seasons:
        if s < first:
            continue
        known, tw = played[s], _team_weeks(s)
        last_team_week = max((w for weeks in tw.values() for w in weeks), default=0)
        if not known:
            # A whole season without a game, between seasons he did play (or he's hurt now): count it as missed.
            later = any(played[x] for x in seasons if x > s)
            hurt_now = s == current and p.get("injury_status") in NOW_PENALTY
            if later or hurt_now:
                team = p.get("team") if s == current else None
                possible = len(tw.get(team, ())) if team else 17
                out.append({"season": s, "team": team, "gp": 0, "possible": possible, "missed": possible, "missed_weeks": [],
                            "full_season": True, "runs": [], "timeline": ["M" if team and w in tw.get(team, ()) else "-" for w in range(1, SEASON_WEEKS + 1)]})
            continue

        def team_at(w):
            return known[min(known, key=lambda k: (abs(k - w), -k))]

        start = min(known) if not debuted else 1  # weeks before his NFL debut aren't misses
        debuted = True
        timeline, missed = [], []
        for w in range(1, SEASON_WEEKS + 1):
            if w in known:
                timeline.append("P")
            elif w > last_team_week:
                timeline.append("-")  # not played yet
            elif w < start:
                timeline.append("X")  # before his debut
            elif w in tw.get(team_at(w), ()):
                if w == SEASON_WEEKS and (w - 1) in known:
                    timeline.append("R")  # week 18: playoff teams rest starters, and fantasy seasons are over
                    continue
                timeline.append("M")
                missed.append(w)
            else:
                timeline.append("B")
        gp = len(known)
        runs = [{"weeks": r, "games": len(r)} for r in _runs(missed)]
        if s == current and p.get("injury_status") and runs and runs[-1]["weeks"][-1] >= last_team_week - 1:
            runs[-1]["now"] = True
        teams = sorted(set(known.values()), key=lambda t: min(w for w, x in known.items() if x == t))
        out.append({"season": s, "team": "/".join(teams), "gp": gp, "possible": gp + len(missed), "missed": len(missed),
                    "missed_weeks": missed, "runs": runs, "timeline": timeline})

    # Rating.
    latest = max(int(x["season"]) for x in out)
    wsum = wpos = 0.0
    for x in out:
        w = 0.5 ** (latest - int(x["season"]))
        x["weight"] = w
        wsum += w * x["missed"]
        wpos += w * x["possible"]
    rate = wsum / wpos if wpos else 0.0
    recent = [r for x in out if int(x["season"]) >= latest - 2 for r in x["runs"] if r["games"] >= 2]
    recent += [x for x in out if x.get("full_season") and int(x["season"]) >= latest - 2]
    stints_pen = min(15, 3 * len(recent))
    now_pen = NOW_PENALTY.get(p.get("injury_status"), 0)
    score = max(0, min(100, round(100 - 220 * rate - stints_pen - now_pen)))
    total_possible = sum(x["possible"] for x in out)
    label = ("Durable" if score >= 80 else "Mostly healthy" if score >= 60 else "Some injury risk" if score >= 40
             else "Injury-prone" if score >= 20 else "High injury risk")
    return {
        "applies": True, "score": score, "label": label, "now": _now(p),
        "seasons": out[::-1],
        "summary": {"games": sum(x["gp"] for x in out), "possible": total_possible, "missed": sum(x["missed"] for x in out),
                    "weighted_missed_pct": round(100 * rate, 1), "recent_absences": len(recent),
                    "longest": max((r["games"] for x in out for r in x["runs"]), default=0),
                    "seasons": len(out), "first_season": out[0]["season"] if out else None},
        "parts": {"missed": round(220 * rate, 1), "absences": stints_pen, "now": now_pen},
        "small_sample": total_possible < 17,
    }


def _now(p):
    return {"status": p.get("injury_status"), "body_part": p.get("injury_body_part"), "notes": p.get("injury_notes"),
            "player_status": p.get("status")}
