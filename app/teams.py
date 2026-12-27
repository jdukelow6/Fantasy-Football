"""Team-level analysis built from the stored weekly player stats:

- Fantasy points each defense allows to each position (with the league's scoring).
- Strength of schedule (SoS) by position for the rest of the season.
- Offensive and defensive team stats with league ranks.

Rank conventions:
- SoS: 1 = easiest remaining schedule, 32 = hardest.
- Defense vs position: 1 = allows the fewest points (toughest), 32 = allows the most.
- Team stats: 1 = best unit.
"""
import json
import os
from collections import defaultdict
from datetime import datetime, timezone

import db
import league
import rankings
import sleeper

SCHEDULE_MAX_AGE_SECONDS = 6 * 3600
MATCHUP_POSITIONS = ["QB", "RB", "WR", "TE", "K", "DEF"]

# (key, label, higher_is_better) for each side of the ball, per game.
OFFENSE = [
    ("pts", "Points scored", True), ("yds", "Total yards", True),
    ("pass_yd", "Passing yards", True), ("pass_td", "Passing TDs", True),
    ("rush_yd", "Rushing yards", True), ("rush_td", "Rushing TDs", True),
    ("pass_int", "Interceptions thrown", False), ("sacked", "Sacks taken", False),
]
DEFENSE = [
    ("pts_allow", "Points allowed", False), ("yds_allow", "Yards allowed", False),
    ("pass_yd_allow", "Passing yards allowed", False), ("rush_yd_allow", "Rushing yards allowed", False),
    ("sack", "Sacks", True), ("int", "Interceptions", True),
    ("fum_rec", "Fumbles recovered", True), ("def_td", "Defensive TDs", True),
]

_cache = {}


# ---------- schedule ----------
def schedule(season):
    """Sleeper's regular-season schedule, saved locally and refreshed every few hours."""
    key = f"schedule:{season}"
    last = db.get_sync(key)
    fresh = last and (datetime.now(timezone.utc) - datetime.fromisoformat(last["synced_at"])).total_seconds() < SCHEDULE_MAX_AGE_SECONDS
    if not fresh:
        try:
            games = sleeper.schedule(season)
            db.set_setting(key, games)
            db.log_sync(key, datetime.now(timezone.utc).isoformat(timespec="seconds"), f"{len(games)} games")
        except Exception:
            if not db.get_setting(key):
                raise
    return db.get_setting(key) or []


def team_games(season, team):
    """All of a team's games in week order, as {week, opp, home, status}."""
    out = {}
    for g in schedule(season):
        if team in (g.get("home"), g.get("away")):
            home = g["home"] == team
            out[g["week"]] = {"week": g["week"], "opp": g["away"] if home else g["home"], "home": home,
                              "status": g.get("status"), "date": g.get("date")}
    return [out[w] for w in sorted(out)]


def remaining_games(season, team):
    return [g for g in team_games(season, team) if g["status"] != "complete"]


# ---------- aggregates from weekly stats ----------
def _aggregate(season, cfg):
    key = (str(season), db.data_version(), json.dumps(cfg["scoring"], sort_keys=True))
    if key in _cache:
        return _cache[key]
    scoring = cfg["scoring"]
    players = rankings._players()
    games = defaultdict(set)                                   # team -> weeks played
    off = defaultdict(lambda: defaultdict(float))              # team offense totals
    dfn = defaultdict(lambda: defaultdict(float))              # team defense totals
    allowed = defaultdict(lambda: defaultdict(float))          # defense -> position -> fantasy pts allowed
    for week, pid, pos, team, opp, st in rankings._load("weekly_stats", season):
        if not team or not opp or not rankings._played(st):
            continue
        pos = (players.get(pid) or {}).get("position") or pos
        if pos not in MATCHUP_POSITIONS:
            continue
        # A team-defense row: the defense is `team`, the offense it faced is `opp`.
        # Fantasy points a DEF scores count as "allowed" by the offense it faced.
        allowed[opp][pos] += league.points(st, scoring)
        if pos == "DEF":
            games[team].add(week)
            for k in ("pts_allow", "yds_allow", "sack", "int", "fum_rec", "def_td"):
                dfn[team][k] += st.get(k, 0)
            off[opp]["pts"] += st.get("pts_allow", 0)
            off[opp]["yds"] += st.get("yds_allow", 0)
            off[opp]["sacked"] += st.get("sack", 0)
        elif pos != "K":
            for k in ("pass_yd", "pass_td", "pass_int", "rush_yd", "rush_td"):
                off[team][k] += st.get(k, 0)
            dfn[opp]["pass_yd_allow"] += st.get("pass_yd", 0)
            dfn[opp]["rush_yd_allow"] += st.get("rush_yd", 0)

    teams = sorted(games)
    per_game = lambda d, t: {k: v / len(games[t]) for k, v in d[t].items()} if games[t] else {}
    result = {
        "teams": teams,
        "games": {t: len(games[t]) for t in teams},
        "offense": {t: per_game(off, t) for t in teams},
        "defense": {t: per_game(dfn, t) for t in teams},
        "allowed": {t: per_game(allowed, t) for t in teams},
    }
    # Defense rank vs each position: 1 = allows the fewest fantasy points (toughest
    # matchup), 32 = allows the most (best matchup).
    result["allowed_rank"] = {}
    result["allowed_avg"] = {}
    for pos in MATCHUP_POSITIONS:
        order = sorted(teams, key=lambda t: result["allowed"][t].get(pos, 0))
        for i, t in enumerate(order):
            result["allowed_rank"].setdefault(t, {})[pos] = i + 1
        vals = [result["allowed"][t].get(pos, 0) for t in teams]
        result["allowed_avg"][pos] = sum(vals) / len(vals) if vals else 0
    for k in [k for k in _cache if k[0] == key[0]]:
        del _cache[k]
    _cache[key] = result
    return result


def _ranked(values_by_team, metrics):
    """{team: {key: {value, rank}}} with rank 1 = best."""
    out = defaultdict(dict)
    for key, label, higher in metrics:
        order = sorted(values_by_team, key=lambda t: values_by_team[t].get(key, 0), reverse=higher)
        for i, t in enumerate(order):
            out[t][key] = {"label": label, "value": round(values_by_team[t].get(key, 0), 1), "rank": i + 1}
    return out


# ---------- strength of schedule ----------
def sos_table(season, cfg=None):
    """Rest-of-season SoS for every team and position.
    {pos: {team: {rank, avg, vs_avg_pct, games}}}; rank 1 = easiest schedule."""
    cfg = cfg or league.get_config()
    agg = _aggregate(season, cfg)
    table = {}
    for pos in MATCHUP_POSITIONS:
        league_avg = agg["allowed_avg"][pos] or 1
        rows = {}
        for team in agg["teams"]:
            opps = [g["opp"] for g in remaining_games(season, team)]
            vals = [agg["allowed"].get(o, {}).get(pos, 0) for o in opps if o in agg["allowed"]]
            if vals:
                avg = sum(vals) / len(vals)
                rows[team] = {"avg": round(avg, 2), "vs_avg_pct": round(100 * (avg / league_avg - 1), 1), "games": len(vals)}
        for i, t in enumerate(sorted(rows, key=lambda t: rows[t]["avg"], reverse=True)):
            rows[t]["rank"] = i + 1
        table[pos] = rows
    return table


def matchup(team, pos, season, cfg=None):
    """Everything the player window needs about a team's schedule and next opponent."""
    cfg = cfg or league.get_config()
    agg = _aggregate(season, cfg)
    if not team:
        return {"available": False, "message": "Free agent: no schedule to analyze."}
    if pos not in MATCHUP_POSITIONS:
        return {"available": False, "message": "Matchups are only analyzed for QB, RB, WR, TE, K and DEF."}
    if not agg["teams"]:
        return {"available": False, "message": "No stats synced for this season yet."}
    off_ranked = _ranked(agg["offense"], OFFENSE)
    def_ranked = _ranked(agg["defense"], DEFENSE)
    sos = sos_table(season, cfg)[pos].get(team)
    league_avg = agg["allowed_avg"][pos]

    def opp_vs_pos(opp):
        return {"pts": round(agg["allowed"].get(opp, {}).get(pos, 0), 1),
                "rank": agg["allowed_rank"].get(opp, {}).get(pos)}

    remaining = [{**g, **opp_vs_pos(g["opp"])} for g in remaining_games(season, team)]
    scheduled = {g["week"] for g in team_games(season, team)}
    start = remaining[0]["week"] if remaining else 19
    nxt = remaining[0] if remaining else None
    out = {
        "available": True,
        "position": pos,
        "team": team,
        "league_avg_allowed": round(league_avg, 1),
        "sos": sos,
        "remaining": remaining,
        "bye_weeks": [w for w in range(start, 19) if w not in scheduled],
        "next": None,
    }
    if nxt:
        o = nxt["opp"]
        out["next"] = {
            **nxt,
            "games": agg["games"].get(o, 0),
            "offense": [off_ranked[o][k] for k, _, _ in OFFENSE] if o in off_ranked else [],
            "defense": [def_ranked[o][k] for k, _, _ in DEFENSE] if o in def_ranked else [],
            "vs_pos": [{"pos": p, "pts": round(agg["allowed"].get(o, {}).get(p, 0), 1),
                        "rank": agg["allowed_rank"].get(o, {}).get(p)} for p in MATCHUP_POSITIONS],
            "scheme": defensive_scheme(o),
        }
    return out


SCHEMES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schemes.json")


def defensive_scheme(team):
    """The team's base defensive scheme from app/schemes.json (re-read when the file changes)."""
    try:
        mtime = os.path.getmtime(SCHEMES_FILE)
        if _SCHEMES.get("mtime") != mtime:
            with open(SCHEMES_FILE, encoding="utf-8") as f:
                data = json.load(f)
            _SCHEMES.update(mtime=mtime, teams=data.get("teams", {}), updated=data.get("updated"))
    except (OSError, ValueError):
        return None
    s = _SCHEMES["teams"].get(team)
    return {**s, "updated": _SCHEMES.get("updated")} if s else None


_SCHEMES = {}
