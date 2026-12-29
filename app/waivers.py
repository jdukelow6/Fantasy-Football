"""Waiver Wizard: how every waiver claim and free-agent pickup in a Sleeper league worked out.

Value = the fantasy points (league scoring) the player scored from the week he
was picked up to the end of the season, no matter whose roster he was on or
whether he started (trades and drops don't change it). If he's picked up again
later, points from then on belong to the later pickup. Grades compare him with
the season's other pickups at his position: top 10% Great, next 20% Good,
middle 40% OK, bottom 30% (or no points) Bad.

Sleeper's weekly matchups are still used to show how long the team kept him and
how often he started. "Recent" = the best pickups made in the last 3 scored weeks.
"""
import time
from concurrent.futures import ThreadPoolExecutor

import db
import cbs
import draft_review
import espn
import league
import rankings
import sleeper
import sync

CURRENT_MAX_AGE = 3600
WEEKS = 18
GRADES = [  # (minimum share of same-position pickups he outscored, key, label)
    (0.90, "great", "Great"),
    (0.70, "good", "Good"),
    (0.30, "ok", "OK"),
    (0.0, "bad", "Bad"),
]


def _season_data(league_id, season, current):
    """Transactions and matchups for every week of one league season (cached; past seasons for good)."""
    key = f"waivers:{league_id}"
    cached = db.get_setting(key)
    if cached and (not current or time.time() - cached.get("fetched_at", 0) < CURRENT_MAX_AGE):
        return cached
    lg = sleeper.league(league_id) or {}
    users = {u["user_id"]: u for u in sleeper.league_users(league_id) or []}
    names = {}
    for r in sleeper.league_rosters(league_id) or []:
        u = users.get(r.get("owner_id")) or {}
        names[str(r["roster_id"])] = (u.get("metadata") or {}).get("team_name") or u.get("display_name") or f"Team {r['roster_id']}"
    with ThreadPoolExecutor(6) as ex:
        txs = list(ex.map(lambda w: sleeper.league_transactions(league_id, w), range(1, WEEKS + 1)))
        mus = list(ex.map(lambda w: sleeper.league_matchups(league_id, w), range(1, WEEKS + 1)))
    st = lg.get("settings") or {}
    data = {
        "league_id": str(league_id), "season": str(lg.get("season") or season), "fetched_at": int(time.time()),
        "team_names": names, "faab": st.get("waiver_type") == 2, "budget": st.get("waiver_budget") or 0,
        "playoff_week": st.get("playoff_week_start") or 15,
        "last_scored": st.get("last_scored_leg"),
        "cfg": {"name": lg.get("name") or "League", "teams": lg.get("total_rosters") or 12,
                "roster": [s for s in (lg.get("roster_positions") or []) if s != "BN"],
                "scoring": {k: v for k, v in (lg.get("scoring_settings") or {}).items() if isinstance(v, (int, float))}},
        "transactions": [
            {"type": t["type"], "week": t.get("leg"), "created": t.get("created"),
             "adds": t.get("adds") or {}, "drops": t.get("drops") or {},
             "bid": (t.get("settings") or {}).get("waiver_bid")}
            for wk in txs for t in wk if t.get("status") == "complete" and t.get("type") in ("waiver", "free_agent")],
        # week -> roster_id -> {players, starters, points{pid: pts}}
        "matchups": {str(w + 1): {str(m["roster_id"]): {"players": m.get("players") or [], "starters": m.get("starters") or [],
                                                         "points": m.get("players_points") or {}}
                                  for m in wk} for w, wk in enumerate(mus) if wk},
    }
    db.set_setting(key, data)
    return data


def _site_data(cfg, season, current):
    """A CBS or ESPN league's season, in the same shape as _season_data (current season only)."""
    key = f"waivers:{cfg['league_id']}"
    cached = db.get_setting(key)
    if cached and cached.get("season") == str(season) and (not current or time.time() - cached.get("fetched_at", 0) < CURRENT_MAX_AGE):
        return cached
    state = db.get_setting("nfl_state") or {}
    scored = (sync.weeks_played(state, season) if state else 0) or WEEKS
    weeks = list(range(1, min(WEEKS, scored + 1) + 1))  # the week after the last scored one may already have pickups
    if cfg["source"] == league.CBS:
        token = cbs.token_for(cfg.get("cbs_league"))
        if not token:
            raise ValueError("No CBS token saved. Connect the league again with +.")
        info = cbs.league_details(token, cfg["cbs_league"])
        lineups = cbs.weekly_lineups(token, cfg["cbs_league"], weeks)
        names = {str(t["roster_id"]): t["name"] for t in (league.get_rosters() or {}).get("teams") or []}
        d = {"team_names": names, "faab": False, "budget": 0, "playoff_week": (info["regular_weeks"] or 14) + 1,
             "transactions": _moves_from_lineups(lineups, league.get_drafts(cfg).get("picks") or {}, str(season)),
             "matchups": lineups, "derived": True}
    else:
        d = espn.season_moves(cfg["espn_league"], espn.cookies_for(cfg["espn_league"]), int(season), weeks)
    d.update({"league_id": cfg["league_id"], "season": str(season), "fetched_at": int(time.time()), "last_scored": scored,
              "cfg": {"name": cfg.get("name") or "League", "teams": cfg.get("teams") or 12,
                      "roster": list(cfg.get("roster") or []), "scoring": dict(cfg.get("scoring") or {})}})
    db.set_setting(key, d)
    return d


def _moves_from_lineups(lineups, draft_picks, season):
    """CBS has no transaction log in its API, so pickups are read from the weekly rosters: a player who
    turns up on a team without being drafted or traded there (he was on no roster the week before)
    was picked up that week. Drops are the players who left that team for no other roster."""
    prev = {}
    for pid, lst in draft_picks.items():
        p = next((x for x in lst if x.get("season") == season), None)
        if p and p.get("roster_id") is not None:
            prev[pid] = str(p["roster_id"])
    out = []
    for w in sorted(lineups, key=int):
        now = {pid: rid for rid, m in lineups[w].items() for pid in m["players"]}
        by_team = {}
        for pid, rid in now.items():
            if pid not in prev:
                by_team.setdefault(rid, {"adds": {}, "drops": {}})["adds"][pid] = rid
        for pid, rid in prev.items():
            if pid not in now and rid in by_team:
                by_team[rid]["drops"][pid] = rid
        for rid, tx in by_team.items():
            out.append({"type": "free_agent", "week": int(w), "created": None, "bid": None, **tx})
        prev = now
    return out


def _grade(value, pct):
    """pct = share of this season's pickups at the same position that scored fewer points."""
    if value <= 0:
        return "bad", "Bad"
    for floor, key, label in GRADES:
        if pct >= floor:
            return key, label


def analyze(league_id=None, season=None):
    state = db.get_setting("nfl_state") or {}
    site = draft_review.site_league(league_id)
    if site:
        # CBS and ESPN: the open league, this season only.
        now = str(state.get("season") or time.strftime("%Y"))
        d = _site_data(site, now, True)
        base = {"ready": True, "league_id": site["league_id"], "site": site["source"], "season": now,
                "league_name": site.get("name") or "League", "seasons": [{"season": now}], "derived": d.get("derived", False)}
        current = True
    else:
        league_id = str(league_id or draft_review.default_league_id() or "").strip()
        if not league_id:
            return {"ready": False, "message": draft_review.no_league_message("waiver history")}
        if not league_id.isdigit():
            raise ValueError("A Sleeper league ID is a long number, like 1048293746512345678")
        seasons = draft_review._chain(league_id)
        if not seasons:
            raise ValueError("No Sleeper league found with that ID")
        choice = (next((s for s in seasons if s["season"] == str(season)), None) if season else None) or seasons[0]
        current = choice["season"] == str(state.get("season"))
        d = _season_data(choice["league_id"], choice["season"], current)
        base = {"ready": True, "league_id": league_id, "site": "sleeper", "season": choice["season"], "league_name": choice["name"],
                "seasons": [{"season": s["season"]} for s in seasons]}
    if not d["matchups"]:
        return {**base, "message": f"No games played in the {choice['season']} season yet."}

    # Replacement level per game at each position, with this league's scoring.
    weeks = sync.weeks_played(state, d["season"]) if state else WEEKS
    cfg = {**d["cfg"], "roster": d["cfg"]["roster"] or ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "K", "DEF"]}
    ranked = rankings.season_rankings(d["season"], 1, weeks or WEEKS, metric="ppg", min_games=3, cfg=cfg)
    repl = ranked["meta"]["replacement"]
    info = {r["player_id"]: r for r in ranked["rows"]}
    with db.connect() as conn:
        names = {r["player_id"]: dict(r) for r in conn.execute("SELECT player_id, full_name, position, team FROM players")}

    mus = d["matchups"]
    # Stop at the last week Sleeper finished scoring: later weeks have lineups set but no points yet.
    last_week = max(int(w) for w in mus)
    if current and d.get("last_scored"):
        last_week = min(last_week, int(d["last_scored"]))
    weekly_pts = {}  # pid -> {week: pts}, from his own stats, with the league's scoring
    for r in ranked["rows"]:
        weekly_pts[r["player_id"]] = dict((w, p) for w, p in r.get("weekly") or [])
    # Points come from the stats on this computer: stop at the last week they cover, so a pickup
    # made since the last sync shows as "not scored yet" instead of a zero.
    synced = max((w for wk in weekly_pts.values() for w in wk), default=0)
    if synced:
        last_week = min(last_week, synced)

    moves = []
    for i, t in enumerate(sorted(d["transactions"], key=lambda x: (x["week"] or 0, x["created"] or 0))):
        for pid, rid in t["adds"].items():
            rid = str(rid)
            p = names.get(pid, {})
            pos = p.get("position") or "?"
            held = started = 0
            start_pts = bench_pts = 0.0
            last_held = None
            for w in range(int(t["week"] or 1), last_week + 1):
                m = mus.get(str(w), {}).get(rid)
                if not m or pid not in m["players"]:
                    if held or w > int(t["week"] or 1):
                        break  # gone from the roster (dropped or traded)
                    continue  # added after that week's lineups locked: try the next week
                held += 1
                last_held = w
                pts = float(m["points"].get(pid) or (weekly_pts.get(pid) or {}).get(w) or 0)
                if pid in m["starters"]:
                    started += 1
                    start_pts += pts
                else:
                    bench_pts += pts
            dropped = [{"player_id": x, "name": names.get(x, {}).get("full_name") or x, "position": names.get(x, {}).get("position")}
                       for x, r in t["drops"].items() if str(r) == rid]
            moves.append({
                "id": f"{i}:{pid}", "week": t["week"], "type": t["type"], "roster_id": rid,
                "team_name": d["team_names"].get(rid, f"Team {rid}"), "player_id": pid,
                "name": p.get("full_name") or pid, "position": pos, "team": p.get("team"),
                "bid": t["bid"], "held": held, "started": started, "start_pts": round(start_pts, 1),
                "bench_pts": round(bench_pts, 1),
                "ppg_started": round(start_pts / started, 1) if started else None,
                "until": last_held, "dropped": dropped,
                "season_finish": (info.get(pid) or {}).get("pos_rank"),
            })

    # Value = the player's own fantasy points from the week he was picked up to the end of the season,
    # wherever he played (kept, benched, traded or dropped). If someone picks him up again later,
    # the points from then on go to that later pickup instead, so nothing is counted twice.
    next_add = {}
    for m in sorted(moves, key=lambda m: (m["week"] or 0, int(m["id"].split(":")[0])), reverse=True):
        m["through"] = next_add.get(m["player_id"], last_week + 1) - 1
        next_add[m["player_id"]] = int(m["week"] or 1)
    for m in moves:
        wk = {w: v for w, v in (weekly_pts.get(m["player_id"]) or {}).items() if int(m["week"] or 1) <= w <= m["through"]}
        m["value"] = round(sum(wk.values()), 1)
        m["gp"] = len(wk)
        m["ppg"] = round(m["value"] / len(wk), 1) if wk else 0
    # Grade against the other pickups at the same position this season (a kicker vs kickers).
    # A player picked up again the same week has no weeks of his own: the later pickup gets them.
    # A pickup after the last scored week hasn't had a chance to score yet.
    for m in moves:
        m["pending"] = int(m["week"] or 1) > last_week
        m["flipped"] = m["through"] < int(m["week"] or 1)
    by_pos = {}
    for m in moves:
        if not m["flipped"]:
            by_pos.setdefault(m["position"], []).append(m["value"])
    for m in moves:
        if m["flipped"]:
            m["pct"], m["grade"] = None, "ok"
            m["grade_label"] = "Not scored yet" if m["pending"] else "Re-added"
            continue
        vals = by_pos[m["position"]]
        pct = sum(1 for v in vals if v < m["value"]) / len(vals)
        m["pct"] = round(100 * pct)
        m["grade"], m["grade_label"] = _grade(m["value"], pct)

    # Highlights.
    best = sorted(moves, key=lambda m: m["value"], reverse=True)[:10]
    # Worst: least points, earliest pickups first (they had the most weeks to produce).
    worst = sorted([m for m in moves if not m["flipped"]], key=lambda m: (m["value"], m["week"] or 0))[:10]
    # Best recent pickups: made in the last 3 scored weeks.
    recent_from = max(1, last_week - 2)
    recent = sorted([m for m in moves if recent_from <= int(m["week"] or 1) <= last_week and not m["flipped"]],
                    key=lambda m: m["value"], reverse=True)[:10]
    for m in best:
        m["top"] = True

    teams = {}
    for m in moves:
        t = teams.setdefault(m["roster_id"], {"roster_id": m["roster_id"], "name": m["team_name"], "moves": 0, "value": 0.0,
                                              "great": 0, "good": 0, "ok": 0, "bad": 0, "best": None})
        t["moves"] += 1
        t["value"] += m["value"]
        t[m["grade"]] += 1
        if not t["best"] or m["value"] > t["best"]["value"]:
            t["best"] = {"name": m["name"], "value": m["value"]}
    grades = sorted(teams.values(), key=lambda t: t["value"], reverse=True)
    for i, t in enumerate(grades):
        t["value"] = round(t["value"], 1)
        n = len(grades)
        t["grade"] = "A" if i < n * 0.2 else "B" if i < n * 0.4 else "C" if i < n * 0.6 else "D" if i < n * 0.8 else "F"

    return {**base, "weeks": last_week, "board_weeks": max([last_week] + [int(m["week"] or 1) for m in moves]), "faab": d["faab"], "budget": d["budget"], "playoff_week": d["playoff_week"],
            "columns": sorted(({"roster_id": k, "name": v} for k, v in d["team_names"].items()), key=lambda c: c["name"].lower()),
            "moves": moves, "best": [m["id"] for m in best], "worst": [m["id"] for m in worst],
            "recent": [m["id"] for m in recent], "recent_weeks": [recent_from, last_week], "grades": grades,
            "counts": {g: sum(1 for m in moves if m["grade"] == g) for g in ("great", "good", "ok", "bad")}}
