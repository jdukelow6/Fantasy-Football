"""Waiver Wizard: how every waiver claim and free-agent pickup in a Sleeper league worked out.

Value = the fantasy points (league scoring) the player scored from the week he
was picked up to the end of the season, no matter whose roster he was on or
whether he started (trades and drops don't change it). If he's picked up again
later, points from then on belong to the later pickup. Grades compare him with
the season's other pickups at his position: top 10% Great, next 20% Good,
middle 40% OK, bottom 30% (or no points) Bad.

Sleeper's weekly matchups are still used to show how long the team kept him and
how often he started. "Got away" = points a dropped player scored afterwards
above a replacement-level starter at his position.
"""
import time
from concurrent.futures import ThreadPoolExecutor

import db
import draft_review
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


def _grade(value, pct):
    """pct = share of this season's pickups at the same position that scored fewer points."""
    if value <= 0:
        return "bad", "Bad"
    for floor, key, label in GRADES:
        if pct >= floor:
            return key, label


def analyze(league_id=None, season=None):
    league_id = str(league_id or draft_review.default_league_id() or "").strip()
    if not league_id:
        return {"ready": False, "message": "Enter your Sleeper league ID to load its waiver history."}
    if not league_id.isdigit():
        raise ValueError("A Sleeper league ID is a long number, like 1048293746512345678")
    seasons = draft_review._chain(league_id)
    if not seasons:
        raise ValueError("No Sleeper league found with that ID")
    choice = (next((s for s in seasons if s["season"] == str(season)), None) if season else None) or seasons[0]
    state = db.get_setting("nfl_state") or {}
    current = choice["season"] == str(state.get("season"))
    d = _season_data(choice["league_id"], choice["season"], current)
    base = {"ready": True, "league_id": league_id, "season": choice["season"], "league_name": choice["name"],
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
    weekly_pts = {}  # pid -> {week: pts}, from his own stats, for "the ones that got away"
    for r in ranked["rows"]:
        weekly_pts[r["player_id"]] = dict((w, p) for w, p in r.get("weekly") or [])

    moves, drops = [], []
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
                pts = float(m["points"].get(pid) or 0)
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
        # Players let go: what they scored afterwards (anywhere), to find the ones that got away.
        for pid, rid in t["drops"].items():
            after = {w: v for w, v in (weekly_pts.get(pid) or {}).items() if w >= int(t["week"] or 1)}
            p = names.get(pid, {})
            pos = p.get("position") or "?"
            total = sum(after.values())
            gp = len(after)
            r_ppg = float(repl.get(pos, 0) or 0)
            drops.append({"week": t["week"], "roster_id": str(rid), "team_name": d["team_names"].get(str(rid), f"Team {rid}"),
                          "player_id": pid, "name": p.get("full_name") or pid, "position": pos, "team": p.get("team"),
                          "pts_after": round(total, 1), "gp_after": gp, "ppg_after": round(total / gp, 1) if gp else 0,
                          "over_repl": round(total - r_ppg * gp, 1)})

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

    # Each dropped player once: the drop that let the most points get away.
    best_drop = {}
    for x in drops:
        if x["player_id"] not in best_drop or x["over_repl"] > best_drop[x["player_id"]]["over_repl"]:
            best_drop[x["player_id"]] = x
    drops = list(best_drop.values())

    # Highlights.
    best = sorted(moves, key=lambda m: m["value"], reverse=True)[:10]
    # Worst: least points, earliest pickups first (they had the most weeks to produce).
    worst = sorted([m for m in moves if not m["flipped"]], key=lambda m: (m["value"], m["week"] or 0))[:10]
    got_away = sorted(drops, key=lambda x: x["over_repl"], reverse=True)[:10]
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
            "got_away": got_away, "grades": grades,
            "counts": {g: sum(1 for m in moves if m["grade"] == g) for g in ("great", "good", "ok", "bad")}}
