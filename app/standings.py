"""Standings tab: three ways to rank a league's regular season (Sleeper, CBS or ESPN).

1. Normal: head-to-head record from each week's matchups (ties count half), then points for.
2. Breakdown ("all-play"): each week, every team is scored against every other
   team: a win for each team it outscored, a loss for each that outscored it.
   This shows how a team would stand with no schedule luck. Luck = actual wins
   minus the wins the breakdown win rate predicts over the same games.
3. Median: the normal record plus an extra game each week against the league's
   median score that week (win if above it, loss if below).

Weeks used: regular season only (before the playoffs start) and only weeks
the league's site has finished scoring. CBS and ESPN serve the current season only.
"""
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

import cbs
import db
import draft_review
import espn
import league
import sleeper

CURRENT_MAX_AGE = 1800


def _season(league_id, current):
    key = f"standings:{league_id}"
    cached = db.get_setting(key)
    if cached and (not current or time.time() - cached.get("fetched_at", 0) < CURRENT_MAX_AGE):
        return cached
    lg = sleeper.league(league_id) or {}
    st = lg.get("settings") or {}
    users = {u["user_id"]: u for u in sleeper.league_users(league_id) or []}
    teams = {}
    for r in sleeper.league_rosters(league_id) or []:
        u = users.get(r.get("owner_id")) or {}
        teams[str(r["roster_id"])] = {
            "roster_id": str(r["roster_id"]), "owner_id": r.get("owner_id"),
            "name": (u.get("metadata") or {}).get("team_name") or u.get("display_name") or f"Team {r['roster_id']}",
            "owner": u.get("display_name") or "", "avatar": u.get("avatar"),
            "official": {k: (r.get("settings") or {}).get(k) for k in ("wins", "losses", "ties")},
        }
    playoff_start = int(st.get("playoff_week_start") or 15)
    last_scored = st.get("last_scored_leg")
    status = lg.get("status")
    last = playoff_start - 1
    if status != "complete" and last_scored is not None:
        last = min(last, int(last_scored))
    weeks = list(range(1, max(0, last) + 1))
    with ThreadPoolExecutor(6) as ex:
        mus = list(ex.map(lambda w: sleeper.league_matchups(league_id, w), weeks))
    data = {
        "league_id": str(league_id), "season": str(lg.get("season")), "name": lg.get("name") or "League",
        "fetched_at": int(time.time()), "teams": teams, "playoff_teams": st.get("playoff_teams") or 6,
        "playoff_start": playoff_start, "median_on": bool(st.get("league_average_match")),
        "weeks": {str(w): [{"roster_id": str(m["roster_id"]), "matchup_id": m.get("matchup_id"), "points": float(m.get("points") or 0)}
                           for m in wk] for w, wk in zip(weeks, mus) if wk},
    }
    db.set_setting(key, data)
    return data


def _site_season(cfg, season):
    """A CBS or ESPN league's season (current season only), in the same shape as _season."""
    key = f"standings:{cfg['league_id']}"
    cached = db.get_setting(key)
    if cached and cached.get("season") == str(season) and time.time() - cached.get("fetched_at", 0) < CURRENT_MAX_AGE:
        return cached
    if cfg["source"] == league.CBS:
        token = cbs.token_for(cfg.get("cbs_league"))
        if not token:
            raise ValueError("No CBS token saved. Connect the league again with +.")
        s = cbs.weekly_scores(token, cfg["cbs_league"])
    else:
        s = espn.weekly_scores(cfg["espn_league"], espn.cookies_for(cfg["espn_league"]), int(season))
    teams = {str(t["roster_id"]): {"roster_id": str(t["roster_id"]), "owner_id": None, "name": t["name"],
                                   "owner": t.get("owner") or "", "avatar": None,
                                   "official": {k: t.get(k) for k in ("wins", "losses", "ties")}}
             for t in (league.get_rosters() or {}).get("teams") or []}
    for games in s["weeks"].values():  # a team the roster list missed still gets a row
        for g in games:
            teams.setdefault(g["roster_id"], {"roster_id": g["roster_id"], "owner_id": None, "name": f"Team {g['roster_id']}",
                                              "owner": "", "avatar": None, "official": {}})
    data = {"league_id": cfg["league_id"], "season": str(season), "name": cfg.get("name") or s["name"],
            "fetched_at": int(time.time()), "teams": teams, "playoff_teams": s["playoff_teams"],
            "playoff_start": s["playoff_start"], "median_on": False, "weeks": s["weeks"]}
    db.set_setting(key, data)
    return data


def _pct(w, l, t):
    g = w + l + t
    return round((w + 0.5 * t) / g, 3) if g else 0.0


def _rank(rows, wins_key, pct_key):
    rows.sort(key=lambda r: (r[pct_key], r[wins_key], r["pf"]), reverse=True)
    for i, r in enumerate(rows):
        r["rank"] = i + 1
    return rows


def analyze(league_id=None, season=None):
    state = db.get_setting("nfl_state") or {}
    cfg = league.get_config()
    mine = None
    site = draft_review.site_league(league_id)
    if site:
        # CBS and ESPN: the open league, this season only.
        now = str(state.get("season") or time.strftime("%Y"))
        d = _site_season(site, now)
        choice = {"season": now}
        base = {"ready": True, "league_id": site["league_id"], "site": site["source"], "season": now,
                "league_name": d["name"], "seasons": [{"season": now}]}
        mine = str(site["my_roster_id"]) if site.get("my_roster_id") is not None else None
    else:
        league_id = str(league_id or draft_review.default_league_id() or "").strip()
        if not league_id:
            return {"ready": False, "message": "Open a league with its pill at the top (Sleeper, CBS or ESPN) to see standings. "
                                               "A league you made yourself has no weekly scores to rank."}
        if not league_id.isdigit():
            raise ValueError("A Sleeper league ID is a long number, like 1048293746512345678")
        seasons = draft_review._chain(league_id)
        if not seasons:
            raise ValueError("No Sleeper league found with that ID")
        choice = (next((s for s in seasons if s["season"] == str(season)), None) if season else None) or seasons[0]
        d = _season(choice["league_id"], choice["season"] == str(state.get("season")))
        base = {"ready": True, "league_id": league_id, "site": "sleeper", "season": choice["season"], "league_name": choice["name"],
                "seasons": [{"season": s["season"]} for s in seasons]}

    # Your team: the configured roster in the connected league, found in earlier seasons by its owner.
    if not site and cfg.get("source") == "sleeper" and str(cfg.get("league_id")) == league_id and cfg.get("my_roster_id"):
        if choice["league_id"] == league_id:
            mine = str(cfg["my_roster_id"])
        else:
            cur = _season(league_id, True)
            owner = (cur["teams"].get(str(cfg["my_roster_id"])) or {}).get("owner_id")
            mine = next((rid for rid, t in d["teams"].items() if owner and t["owner_id"] == owner), None)

    rec = {rid: {"roster_id": rid, "name": t["name"], "owner": t["owner"], "avatar": t["avatar"],
                 "w": 0, "l": 0, "t": 0, "pf": 0.0, "pa": 0.0, "bw": 0, "bl": 0, "bt": 0,
                 "mw": 0, "ml": 0, "mt": 0, "high": 0, "weekly": []} for rid, t in d["teams"].items()}
    weeks_played = 0
    for w, games in sorted(d["weeks"].items(), key=lambda x: int(x[0])):
        scored = [g for g in games if g["points"] > 0]
        if len(scored) < 2:
            continue  # week not played yet
        weeks_played += 1
        pts = {g["roster_id"]: g["points"] for g in games}
        median = statistics.median(pts.values())
        top = max(pts.values())
        by_match = {}
        for g in games:
            if g["matchup_id"] is not None:
                by_match.setdefault(g["matchup_id"], []).append(g)
        for g in games:
            r = rec.get(g["roster_id"])
            if not r:
                continue
            me = g["points"]
            r["pf"] += me
            opp = next((o for o in by_match.get(g["matchup_id"], []) if o["roster_id"] != g["roster_id"]), None)
            res = None
            if opp:
                r["pa"] += opp["points"]
                res = "W" if me > opp["points"] else "L" if me < opp["points"] else "T"
                r[{"W": "w", "L": "l", "T": "t"}[res]] += 1
            # Breakdown: against every other team this week.
            for rid, p in pts.items():
                if rid != g["roster_id"]:
                    r["bw" if me > p else "bl" if me < p else "bt"] += 1
            mres = "W" if me > median else "L" if me < median else "T"
            r[{"W": "mw", "L": "ml", "T": "mt"}[mres]] += 1
            if me == top:
                r["high"] += 1
            r["weekly"].append({"week": int(w), "pts": round(me, 2), "opp": opp and d["teams"].get(opp["roster_id"], {}).get("name"),
                                "opp_pts": opp and round(opp["points"], 2), "res": res, "median": round(median, 2), "mres": mres,
                                "beat": sum(1 for rid, p in pts.items() if rid != g["roster_id"] and me > p), "of": len(pts) - 1})
    if not weeks_played:
        return {**base, "message": f"No games played in the {choice['season']} season yet."}

    rows = list(rec.values())
    for r in rows:
        r["pf"], r["pa"] = round(r["pf"], 2), round(r["pa"], 2)
        r["pct"] = _pct(r["w"], r["l"], r["t"])
        r["bpct"] = _pct(r["bw"], r["bl"], r["bt"])
        games = r["w"] + r["l"] + r["t"]
        r["exp_w"] = round(r["bpct"] * games, 1)
        r["luck"] = round(r["w"] + 0.5 * r["t"] - r["exp_w"], 1)
        r["cw"], r["cl"], r["ct"] = r["w"] + r["mw"], r["l"] + r["ml"], r["t"] + r["mt"]
        r["cpct"] = _pct(r["cw"], r["cl"], r["ct"])
        r["ppg"] = round(r["pf"] / len(r["weekly"]), 2) if r["weekly"] else 0
        r["mine"] = r["roster_id"] == mine

    normal = [dict(r) for r in _rank(rows, "w", "pct")]
    norm_rank = {r["roster_id"]: r["rank"] for r in normal}
    breakdown = [dict(r) for r in _rank(rows, "bw", "bpct")]
    median = [dict(r) for r in _rank(rows, "cw", "cpct")]
    for lst in (breakdown, median):
        for r in lst:
            r["move"] = norm_rank[r["roster_id"]] - r["rank"]  # + = higher than in normal standings
    return {**base, "weeks": weeks_played, "playoff_teams": d["playoff_teams"], "playoff_start": d["playoff_start"],
            "median_on": d["median_on"], "normal": normal, "breakdown": breakdown, "median": median}
