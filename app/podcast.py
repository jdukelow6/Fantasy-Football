"""Podcast Studio: turns the stored rankings, projections, matchups and league rosters
into ready-to-talk podcast segments, episode title ideas and stat nuggets.

Everything is built from data the analyzer already has (weekly stats and projections,
points allowed by position, your league's rosters and your My Board), scored with
the active league's settings. Nothing new is downloaded.

Week conventions:
- recap week: the latest week whose games are (mostly) played.
- upcoming week: the week after it, when Sleeper has projections for it.
"""
import statistics
from collections import Counter

import db
import league
import rankings
import teams

SKILL = ("QB", "RB", "WR", "TE")
# A "big game" per position, for hot-streak nuggets.
BIG_GAME = {"QB": 22, "RB": 18, "WR": 18, "TE": 14}
PLAN_KEY = "podcast_plan"


def _weeks_with_stats(season):
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT week, COUNT(*) AS n FROM weekly_stats WHERE season=? AND season_type='regular' GROUP BY week",
            (str(season),)).fetchall()
    return {r["week"]: r["n"] for r in rows}


def recap_week(season):
    """Latest week with most of its games played (a week with only Thursday's game doesn't count)."""
    counts = _weeks_with_stats(season)
    if not counts:
        return None
    full = max(counts.values())
    done = [w for w, n in counts.items() if n >= 0.6 * full]
    return max(done) if done else max(counts)


def _has_projections(season, week):
    with db.connect() as conn:
        return conn.execute("SELECT 1 FROM weekly_projections WHERE season=? AND week=? LIMIT 1",
                            (str(season), week)).fetchone() is not None


def _p(row, **extra):
    """The player fields every card needs, plus segment-specific metrics."""
    return {"player_id": row["player_id"], "name": row["name"], "position": row["position"],
            "team": row.get("team"), "injury_status": row.get("injury_status"), **extra}


def _week_pts(row, week):
    for w, pts in row.get("weekly") or []:
        if w == week:
            return pts
    return None


def _owner_lookup():
    """player_id -> fantasy team name in the connected league ({} when none is connected)."""
    try:
        r = league.get_rosters(max_age=10 ** 9)  # stored copy: never wait on Sleeper here
    except Exception:
        return {}, None
    if not r or not r.get("teams"):
        return {}, None
    names = {t["roster_id"]: t["name"] for t in r["teams"]}
    owners = {pid: names.get(o["roster_id"]) for pid, o in (r.get("owners") or {}).items()}
    return owners, r


def analyze(season=None, week=None):
    state = db.get_setting("nfl_state") or {}
    season = str(season or state.get("season") or "")
    if not season:
        raise ValueError("No data yet: sync from Sleeper first")
    last = recap_week(season)
    if not last:
        raise ValueError(f"No {season} stats synced yet")
    R = max(1, min(int(week), last)) if week else last
    U = R + 1 if R < 18 and _has_projections(season, R + 1) else None
    cfg = league.get_config()

    season_res = rankings.season_rankings(season, 1, R, cfg=cfg)
    rows = [r for r in season_res["rows"] if r.get("rank")]
    by_id = {r["player_id"]: r for r in rows}
    starters = season_res["meta"]["starters"]
    owners, rosters = _owner_lookup()
    agg = teams._aggregate(season, cfg)

    # Projections for the recap week, to grade booms and busts (Sleeper keeps only recent weeks).
    proj_r = {r["player_id"]: r for r in rankings.projection_rankings(season, R, R, cfg=cfg)["rows"]}
    proj_u = rankings.projection_rankings(season, U, U, cfg=cfg) if U else None

    segments = []

    # ---- 1. Week recap: top scorers, booms and busts -------------------------------
    week_rows = []
    for r in rows:
        pts = _week_pts(r, R)
        if pts is None or r["position"] not in SKILL:
            continue
        pr = proj_r.get(r["player_id"])
        week_rows.append((r, pts, pr["value"] if pr else None))
    top = sorted(week_rows, key=lambda x: -x[1])
    leaders = {}
    for r, pts, proj in top:
        leaders.setdefault(r["position"], [])
        if len(leaders[r["position"]]) < 3:
            leaders[r["position"]].append(_p(r, pts=pts, proj=proj, owner=owners.get(r["player_id"])))
    booms = sorted((x for x in week_rows if x[2] is not None), key=lambda x: -(x[1] - x[2]))[:6]
    busts = sorted((x for x in week_rows if x[2] is not None and x[2] >= 10), key=lambda x: x[1] - x[2])[:6]
    week_total = sum(x[1] for x in week_rows)
    prev = [sum(p for w, p in (r.get("weekly") or []) if w == R - 1) for r in rows if r["position"] in SKILL]
    prev_total = sum(prev)
    recap_pts = []
    if top:
        r, pts, proj = top[0]
        recap_pts.append(f"Player of the week: {r['name']} ({r['position']}, {r['team']}) with {pts:.1f} points"
                         + (f", {pts - proj:+.1f} vs his projection." if proj is not None else "."))
    surprise = next((b for b in booms if not top or b[0] is not top[0][0]), None)
    if surprise:
        r, pts, proj = surprise
        recap_pts.append(f"Biggest surprise: {r['name']} beat his {proj:.1f}-point projection by {pts - proj:.1f}.")
    if busts:
        r, pts, proj = busts[0]
        recap_pts.append(f"Biggest letdown: {r['name']} was projected for {proj:.1f} and scored {pts:.1f}.")
    if prev_total:
        recap_pts.append(f"Skill players scored {week_total:,.0f} points league-wide, "
                         f"{100 * (week_total / prev_total - 1):+.0f}% vs Week {R - 1}.")
    segments.append({
        "id": "recap", "emoji": "🏟️", "title": f"Week {R} recap", "minutes": 10,
        "star": _p(top[0][0], pts=top[0][1]) if top else None,
        "pitch": "Who won the week, who blew it, and what it means.",
        "talking_points": recap_pts,
        "groups": [
            {"label": "Top scorers", "players": [p for pos in SKILL for p in leaders.get(pos, [])], "cols": ["pts", "proj", "owner"]},
            {"label": "Booms (beat projection)", "players": [_p(r, pts=pts, proj=proj, diff=round(pts - proj, 1)) for r, pts, proj in booms], "cols": ["pts", "proj", "diff"]},
            {"label": "Busts (missed projection)", "players": [_p(r, pts=pts, proj=proj, diff=round(pts - proj, 1)) for r, pts, proj in busts], "cols": ["pts", "proj", "diff"]},
        ],
    })

    # ---- 2. Trending: last 3 weeks vs the rest of the season -----------------------
    trend = []
    for r in rows:
        wk = [p for w, p in (r.get("weekly") or []) if w <= R]
        if r["position"] not in SKILL or len(wk) < 6:
            continue
        before = sum(wk[:-3]) / len(wk[:-3])
        recent = sum(wk[-3:]) / 3
        if max(before, recent) < 8:
            continue
        trend.append((r, round(before, 1), round(recent, 1), round(recent - before, 1)))
    risers = sorted(trend, key=lambda x: -x[3])[:6]
    fallers = sorted(trend, key=lambda x: x[3])[:6]
    tp = []
    if risers:
        r, b, c, d = risers[0]
        tp.append(f"{r['name']} is up {d:.1f} points per game over the last three weeks ({b} → {c}). Real or noise?")
    if fallers:
        r, b, c, d = fallers[0]
        tp.append(f"{r['name']} has dropped {-d:.1f} per game ({b} → {c}). Panic, or patience?")
    snap_up = [x for x in risers if (x[0].get("snap_pct") or 0) >= 70]
    if snap_up:
        tp.append(f"Usage backs it up for {snap_up[0][0]['name']}: {snap_up[0][0]['snap_pct']:.0f}% snap share on the season.")
    segments.append({
        "id": "trending", "emoji": "📈", "title": "Risers and fallers", "minutes": 8,
        "pitch": "Who's heating up, who's cooling off: last 3 weeks vs the rest of the season.",
        "talking_points": tp,
        "groups": [
            {"label": "Risers", "players": [_p(r, before=b, last3=c, delta=d, snap=r.get("snap_pct")) for r, b, c, d in risers], "cols": ["before", "last3", "delta", "snap"]},
            {"label": "Fallers", "players": [_p(r, before=b, last3=c, delta=d, snap=r.get("snap_pct")) for r, b, c, d in fallers], "cols": ["before", "last3", "delta", "snap"]},
        ],
    })

    # ---- 3. Buy low / sell high: production vs volume -----------------------------
    # Expected points per game = the player's touches (QB: dropbacks and runs; others:
    # carries and targets) times the position's average points per touch among regulars.
    # Far below expected on real volume = buy low (TD luck, efficiency should return);
    # far above = sell high (living on long plays and touchdowns).
    def opps(r):
        st = r.get("stats") or {}
        if r["position"] == "QB":
            return st.get("pass_att", 0) + st.get("rush_att", 0)
        return st.get("rush_att", 0) + st.get("rec_tgt", 0)
    regulars = [r for r in rows if r["position"] in SKILL and r["gp"] >= 5 and opps(r) > 0]
    rate = {}
    for pos in SKILL:
        grp = [r for r in regulars if r["position"] == pos and r["pos_rank"] <= starters.get(pos, 12) * 2]
        o = sum(opps(r) for r in grp)
        rate[pos] = sum(r["total"] for r in grp) / o if o else 0
    luck = []
    for r in regulars:
        per_game = opps(r) / r["gp"]
        if r["pos_rank"] > starters.get(r["position"], 12) * 2 or per_game < (25 if r["position"] == "QB" else 6):
            continue
        exp = per_game * rate[r["position"]]
        luck.append((r, round(r["ppg"] - exp, 1), round(exp, 1), round(per_game, 1)))
    def spread(items):  # biggest gaps relative to expectation, at most two per position
        out, n = [], Counter()
        for x in items:
            if n[x[0]["position"]] < 2:
                n[x[0]["position"]] += 1
                out.append(x)
        return out[:6]
    buy = spread(sorted((x for x in luck if x[1] < 0), key=lambda x: x[1] / x[2]))
    sell = spread(sorted((x for x in luck if x[1] > 0), key=lambda x: -x[1] / x[2]))
    tp = []
    if buy:
        r, d, e, o = buy[0]
        tp.append(f"Buy low: {r['name']} gets {o} touches a game, worth about {e} points at the {r['position']} average, but is scoring {r['ppg']}.")
    if sell:
        r, d, e, o = sell[0]
        tp.append(f"Sell high: {r['name']} is scoring {d:.1f} a game more than his volume ({o} touches) usually produces. Sustainable?")
    mkl = lambda r, d, e, o: _p(r, ppg=r["ppg"], expected=e, diff=d, touches=o, owner=owners.get(r["player_id"]))
    segments.append({
        "id": "buysell", "emoji": "💸", "title": "Buy low, sell high", "minutes": 7,
        "pitch": "Points per game vs what the player's volume (carries, targets, dropbacks) usually produces at the position.",
        "talking_points": tp,
        "groups": [
            {"label": "Buy low (under their volume)", "players": [mkl(*x) for x in buy], "cols": ["ppg", "expected", "diff", "touches", "owner"]},
            {"label": "Sell high (over their volume)", "players": [mkl(*x) for x in sell], "cols": ["ppg", "expected", "diff", "touches", "owner"]},
        ],
    })

    # ---- 4. Upcoming week: smash spots, tough draws, start/sit debates --------------
    if proj_u:
        urows = [r for r in proj_u["rows"] if r.get("rank") and r["position"] in SKILL]
        ustart = proj_u["meta"]["starters"]
        def opp_rank(r):
            return agg["allowed_rank"].get(r.get("opponent"), {}).get(r["position"])
        def opp_pts(r):
            return round(agg["allowed"].get(r.get("opponent"), {}).get(r["position"], 0), 1)
        smash = [r for r in urows if r["pos_rank"] <= ustart[r["position"]] * 1.5 and (opp_rank(r) or 0) >= 26]
        tough = [r for r in urows if r["pos_rank"] <= ustart[r["position"]] and (opp_rank(r) or 99) <= 6]
        smash.sort(key=lambda r: -r["value"])
        tough.sort(key=lambda r: -r["value"])
        mk = lambda r: _p(r, proj=r["value"], opp=r.get("opponent"), opp_rank=opp_rank(r), opp_allowed=opp_pts(r), owner=owners.get(r["player_id"]))
        # Start/sit debates: two players at the same position with nearly the same projection
        # but different recent form, right around the start/sit line.
        debates = []
        for pos in ("WR", "RB", "TE", "QB"):
            line = ustart[pos]
            pool = [r for r in urows if r["position"] == pos and line * 0.6 <= r["pos_rank"] <= line * 1.4]
            best = None
            for i, a in enumerate(pool):
                for b in pool[i + 1:i + 4]:
                    fa, fb = (by_id.get(a["player_id"]) or {}).get("last3", 0), (by_id.get(b["player_id"]) or {}).get("last3", 0)
                    score = abs(a["value"] - b["value"]) - 0.15 * abs(fa - fb)
                    if best is None or score < best[0]:
                        best = (score, a, b, fa, fb)
            if best:
                _, a, b, fa, fb = best
                debates.append({"position": pos,
                                "a": {**mk(a), "last3": fa}, "b": {**mk(b), "last3": fb},
                                "question": f"Week {U} {pos}: {a['name']} or {b['name']}?"})
        tp = []
        if smash:
            r = smash[0]
            tp.append(f"Smash spot: {r['name']} vs {r.get('opponent')}, a defense that allows {opp_pts(r)} per game to {r['position']}s (rank {opp_rank(r)} of 32).")
        if tough:
            r = tough[0]
            tp.append(f"Tough draw: {r['name']} at {r.get('opponent')}, one of the stingiest defenses vs {r['position']}s. Still a must-start?")
        if debates:
            tp.append("Listener poll: " + debates[0]["question"])
        segments.append({
            "id": "matchups", "emoji": "🎯", "title": f"Week {U} matchups", "minutes": 10,
            "pitch": "Best and worst matchups by points allowed to the position, plus start/sit debates.",
            "talking_points": tp,
            "groups": [
                {"label": "Smash spots", "players": [mk(r) for r in smash[:8]], "cols": ["proj", "opp", "opp_rank", "opp_allowed", "owner"]},
                {"label": "Tough draws (starters)", "players": [mk(r) for r in tough[:8]], "cols": ["proj", "opp", "opp_rank", "opp_allowed", "owner"]},
            ],
            "debates": debates,
        })

        # ---- 5. Waiver wire and streamers --------------------------------------
        all_u = [r for r in proj_u["rows"] if r.get("rank")]
        if owners:
            pool = [r for r in all_u if r["player_id"] not in owners]
            label = "Available in your league"
        else:
            pool = [r for r in all_u if (by_id.get(r["player_id"]) or {}).get("pos_rank", 999) > starters.get(r["position"], 12)
                    and r["pos_rank"] <= starters.get(r["position"], 12) * 1.3]
            label = "Outside the top starters on the season, projected like one this week"
        pool.sort(key=lambda r: -r["value"])
        picks, seen = [], Counter()
        for r in pool:
            if seen[r["position"]] < (2 if r["position"] in ("K", "DEF") else 3):
                seen[r["position"]] += 1
                s = by_id.get(r["player_id"]) or {}
                picks.append(_p(r, proj=r["value"], pos_rank=r["pos_rank"], opp=r.get("opponent"), last3=s.get("last3"), snap=s.get("snap_pct")))
        tp = []
        if picks:
            tp.append(f"Top pickup: {picks[0]['name']} ({picks[0]['position']}), projected {picks[0]['proj']:.1f} for Week {U}"
                      + (" and still available in your league." if owners else "."))
        dst = [p for p in picks if p["position"] == "DEF"]
        if dst:
            tp.append(f"Streaming defense: {dst[0]['name']} vs {dst[0]['opp']}.")
        segments.append({
            "id": "waivers", "emoji": "🧲", "title": "Waiver wire and streamers", "minutes": 6,
            "pitch": label + ", best Week " + str(U) + " projection first.",
            "talking_points": tp,
            "groups": [{"label": label, "players": picks, "cols": ["proj", "pos_rank", "opp", "last3", "snap"]}],
        })

    # ---- 6. Injury watch -------------------------------------------------------
    hurt = [r for r in rows if r.get("injury_status") and r["position"] in SKILL
            and r["pos_rank"] <= starters.get(r["position"], 12) * 1.5]
    hurt.sort(key=lambda r: r["rank"])
    with db.connect() as conn:
        detail = {x["player_id"]: dict(x) for x in conn.execute(
            "SELECT player_id, injury_body_part, injury_notes FROM players WHERE injury_status IS NOT NULL")}
    def part(r):
        b = (detail.get(r["player_id"]) or {}).get("injury_body_part")
        return f", {b}" if b else ""
    tp = [f"{r['name']} ({r['injury_status']}{part(r)}): {r['position']}{r['pos_rank']} on the season, {r['ppg']} per game."
          for r in hurt[:4]]
    segments.append({
        "id": "injuries", "emoji": "🏥", "title": "Injury watch", "minutes": 5,
        "pitch": "Fantasy starters with an injury designation right now.",
        "talking_points": tp,
        "groups": [{"label": "Injured starters", "players": [
            _p(r, pos_rank=f"{r['position']}{r['pos_rank']}", ppg=r["ppg"],
               injury=(detail.get(r["player_id"]) or {}).get("injury_body_part"), owner=owners.get(r["player_id"]))
            for r in hurt[:10]], "cols": ["pos_rank", "ppg", "injury", "owner"]}],
    })

    # ---- 7. Stat nuggets -------------------------------------------------------
    nuggets = []
    for r in rows:
        if r["position"] not in SKILL:
            continue
        wk = [p for w, p in sorted(r.get("weekly") or []) if w <= R]
        streak = 0
        for p in reversed(wk):
            if p >= BIG_GAME[r["position"]]:
                streak += 1
            else:
                break
        if streak >= 3:
            nuggets.append({"kind": "Hot streak", "score": streak * 10 + r["ppg"], "player": _p(r),
                            "text": f"{r['name']} has {streak} straight games of {BIG_GAME[r['position']]}+ points."})
    for pos in SKILL:
        top_n = [r for r in rows if r["position"] == pos and r["pos_rank"] <= starters.get(pos, 12) and r["gp"] >= 6]
        if not top_n:
            continue
        steady = min(top_n, key=lambda r: r["stdev"] / max(r["ppg"], 1))
        nuggets.append({"kind": "Mr. Reliable", "score": 30, "player": _p(steady),
                        "text": f"Most consistent {pos} starter: {steady['name']}, {steady['ppg']} per game, ±{steady['stdev']}."})
        wild = max(top_n, key=lambda r: r["stdev"] / max(r["ppg"], 1))
        hi = max(p for _, p in wild["weekly"]); lo = min(p for _, p in wild["weekly"])
        nuggets.append({"kind": "Boom or bust", "score": 28, "player": _p(wild),
                        "text": f"Most volatile {pos} starter: {wild['name']}, from {lo:.1f} to {hi:.1f} in a single week."})
        best_game = max((r for r in rows if r["position"] == pos), key=lambda r: max((p for _, p in r["weekly"]), default=0))
        w, p = max(best_game["weekly"], key=lambda x: x[1])
        nuggets.append({"kind": "Season high", "score": 25, "player": _p(best_game),
                        "text": f"Best {pos} game this season: {best_game['name']}, {p:.1f} points in Week {w}."})
    snap = [r for r in rows if r["position"] in ("RB", "WR", "TE") and r.get("snap_pct") and r["gp"] >= 6]
    if snap:
        s = max((r for r in snap if r["position"] == "RB"), key=lambda r: r["snap_pct"], default=None)
        if s:
            nuggets.append({"kind": "Workhorse", "score": 26, "player": _p(s),
                            "text": f"{s['name']} leads all running backs with a {s['snap_pct']:.0f}% snap share."})
    nuggets.sort(key=lambda n: -n["score"])
    segments.append({
        "id": "nuggets", "emoji": "💡", "title": "Stat nuggets", "minutes": 4,
        "pitch": "Quick facts for the cold open, transitions and social posts.",
        "talking_points": [n["text"] for n in nuggets[:5]],
        "nuggets": nuggets[:16],
    })

    # ---- 8. Your league --------------------------------------------------------
    if rosters and rosters.get("teams"):
        tms = rosters["teams"]
        mine = next((t for t in tms if t["roster_id"] == rosters.get("my_roster_id")), None)
        tp = [f"{tms[0]['name']} leads the league at {tms[0]['wins']}-{tms[0]['losses']}.",
              f"{tms[-1]['name']} is at the bottom ({tms[-1]['wins']}-{tms[-1]['losses']})."]
        if top and owners.get(top[0][0]["player_id"]):
            tp.append(f"{owners[top[0][0]['player_id']]} rostered the player of the week, {top[0][0]['name']}.")
        undrafted_booms = [x for x in booms if x[0]["player_id"] not in owners]
        if undrafted_booms:
            r, pts, _ = undrafted_booms[0]
            tp.append(f"{r['name']} scored {pts:.1f} and nobody in the league has him.")
        if mine:
            place = tms.index(mine) + 1
            tp.append(f"Your team, {mine['name']}, is {mine['wins']}-{mine['losses']}, {_ordinal(place)} of {len(tms)}.")
        segments.append({
            "id": "league", "emoji": "🏆", "title": f"{cfg.get('name') or 'League'} roundup", "minutes": 6,
            "pitch": "Standings and storylines from your connected league.",
            "talking_points": tp,
            "standings": [{"name": t["name"], "owner": t.get("owner"), "wins": t["wins"], "losses": t["losses"],
                           "ties": t.get("ties", 0), "mine": t is mine} for t in tms],
        })

    # ---- 9. Your board vs the numbers -------------------------------------------
    table = db.board_table()
    with db.connect() as conn:
        board = conn.execute(f"SELECT player_id, rank, note, flag FROM {table} ORDER BY rank").fetchall()
    takes = []
    for b in board:
        r = by_id.get(b["player_id"])
        if not r or r["position"] not in SKILL or min(b["rank"], r["rank"]) > 100:
            continue
        delta = r["rank"] - b["rank"]  # positive: you rank him higher than the numbers do
        if abs(delta) >= 15 or b["note"] or b["flag"]:
            takes.append(_p(r, my_rank=b["rank"], calc_rank=r["rank"], delta=delta, flag=b["flag"], note=b["note"] or ""))
    takes.sort(key=lambda t: -(abs(t["delta"]) + (40 if t["note"] or t["flag"] else 0)))
    if takes:
        tp = []
        hi = next((t for t in takes if t["delta"] > 0), None)
        lo = next((t for t in takes if t["delta"] < 0), None)
        if hi:
            tp.append(f"My hot take: {hi['name']} is #{hi['my_rank']} on my board, the numbers say #{hi['calc_rank']}.")
        if lo:
            tp.append(f"Fading: {lo['name']} is #{lo['my_rank']} on my board vs #{lo['calc_rank']} by the numbers.")
        segments.append({
            "id": "takes", "emoji": "🔥", "title": "Hot takes from my board", "minutes": 5,
            "pitch": "Where your My Board disagrees most with the computed rankings (plus flagged and noted players).",
            "talking_points": tp,
            "groups": [{"label": "Biggest disagreements", "players": takes[:10], "cols": ["my_rank", "calc_rank", "delta", "flag", "note"]}],
        })

    return {
        "season": season, "recap_week": R, "upcoming_week": U, "last_week": last,
        "league": cfg.get("name"), "mode": db.get_mode(),
        "titles": _titles(segments, R, U),
        "metrics": _metrics(rows, week_rows, week_total, prev_total, R, starters),
        "segments": segments,
        "plan": db.get_setting(PLAN_KEY),
    }


def _ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _first(segments, sid, group=0):
    s = next((s for s in segments if s["id"] == sid), None)
    try:
        return s["groups"][group]["players"][0]
    except (TypeError, KeyError, IndexError):
        return None


def _titles(segments, R, U):
    """Episode title ideas built from the week's biggest storylines."""
    out = []
    pow_ = next((s.get("star") for s in segments if s["id"] == "recap"), None)
    boom = _first(segments, "recap", 1)
    bust = _first(segments, "recap", 2)
    riser = _first(segments, "trending")
    buy = _first(segments, "buysell")
    smash = _first(segments, "matchups")
    pickup = _first(segments, "waivers")
    if pow_:
        out.append(f"{pow_['name']} Goes Off for {pow_['pts']:.0f}: Week {R} Recap")
    if boom and bust:
        out.append(f"Boom or Bust: {boom['name']}, {bust['name']} and the Week {R} Rollercoaster")
    if riser:
        out.append(f"Is the {riser['name']} Breakout Real?")
    if buy:
        out.append(f"Buy the Dip: Why {buy['name']} Is Due")
    if smash and U:
        out.append(f"Week {U} Smash Spots: Start {smash['name']} With Confidence")
    if pickup and U:
        out.append(f"The Pickup That Wins Week {U}: {pickup['name']}")
    m = next((s for s in segments if s["id"] == "matchups"), None)
    if m and m.get("debates"):
        d = m["debates"][0]
        out.append(f"{d['a']['name']} or {d['b']['name']}? Week {U} Start/Sit Showdown")
    return out


def _metrics(rows, week_rows, week_total, prev_total, R, starters):
    """Headline numbers for the top of the page."""
    out = []
    if week_rows:
        r, pts, _ = max(week_rows, key=lambda x: x[1])
        out.append({"label": f"Week {R} high score", "value": f"{pts:.1f}", "sub": r["name"]})
        n20 = sum(1 for _, p, _ in week_rows if p >= 20)
        out.append({"label": "20-point games", "value": str(n20), "sub": f"Week {R}, QB/RB/WR/TE"})
        graded = [(p, pr) for _, p, pr in week_rows if pr is not None and pr >= 8]
        if graded:
            beat = sum(1 for p, pr in graded if p >= pr)
            out.append({"label": "Beat projection", "value": f"{100 * beat / len(graded):.0f}%",
                        "sub": f"{beat} of {len(graded)} players projected 8+"})
    if prev_total:
        out.append({"label": "Scoring vs last week", "value": f"{100 * (week_total / prev_total - 1):+.0f}%",
                    "sub": f"{week_total:,.0f} vs {prev_total:,.0f} points"})
    tops = [r for r in rows if r["position"] in SKILL and r["pos_rank"] <= starters.get(r["position"], 12)]
    if tops:
        out.append({"label": "Starter avg per game", "value": f"{statistics.mean(r['ppg'] for r in tops):.1f}",
                    "sub": f"{len(tops)} fantasy starters"})
    return out


def save_plan(plan):
    """The episode plan the page builds: segment order, minutes, notes and episode details."""
    if plan is not None and not isinstance(plan, dict):
        raise ValueError("'plan' must be an object")
    clean = None
    if plan:
        segs = []
        for s in (plan.get("segments") or [])[:30]:
            if not isinstance(s, dict) or not s.get("id"):
                continue
            try:
                minutes = max(0, min(120, int(s.get("minutes") or 0)))
            except (TypeError, ValueError):
                minutes = 0
            segs.append({"id": str(s["id"])[:40], "on": bool(s.get("on", True)), "minutes": minutes,
                         "notes": str(s.get("notes") or "")[:4000]})
        clean = {"title": str(plan.get("title") or "")[:200], "number": str(plan.get("number") or "")[:20],
                 "hosts": str(plan.get("hosts") or "")[:200], "intro": str(plan.get("intro") or "")[:4000],
                 "segments": segs}
    db.set_setting(PLAN_KEY, clean)
    return clean
