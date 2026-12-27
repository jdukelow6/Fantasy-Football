"""Rankings engine: scores stored stats/projections with the league's scoring,
then adds position ranks, value over replacement (VOR) and auto tiers."""
import json
import statistics
from collections import Counter, defaultdict

import db
import league
from sleeper import FANTASY_POSITIONS

STAT_KEYS = {
    "QB": ["pass_cmp", "pass_att", "pass_yd", "pass_td", "pass_int", "rush_att", "rush_yd", "rush_td"],
    "RB": ["rush_att", "rush_yd", "rush_td", "rec_tgt", "rec", "rec_yd", "rec_td"],
    "WR": ["rec_tgt", "rec", "rec_yd", "rec_td", "rush_att", "rush_yd"],
    "TE": ["rec_tgt", "rec", "rec_yd", "rec_td"],
    "K": ["fgm", "fga", "fgm_50p", "xpm", "xpa"],
    "DEF": ["sack", "int", "fum_rec", "def_td", "pts_allow", "yds_allow"],
}
_ALL_STAT_KEYS = sorted({k for ks in STAT_KEYS.values() for k in ks} | {"off_snp", "tm_off_snp"})

# Flex slots are filled most-restrictive first.
_FLEX_ORDER = ["WRRB_FLEX", "REC_FLEX", "FLEX", "SUPER_FLEX"]

_cache = {}


def _load(table, season):
    key = (table, str(season), db.data_version())
    if key not in _cache:
        with db.connect() as conn:
            rows = conn.execute(
                f"SELECT week, player_id, position, team, opponent, stats FROM {table} "
                "WHERE season=? AND season_type='regular'",
                (str(season),),
            ).fetchall()
        for k in [k for k in _cache if k[:2] == key[:2]]:
            del _cache[k]
        _cache[key] = [(r["week"], r["player_id"], r["position"], r["team"], r["opponent"],
                        json.loads(r["stats"])) for r in rows]
    return _cache[key]


def _players():
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM players").fetchall()
    return {r["player_id"]: dict(r) for r in rows}


def _played(stats):
    return stats.get("gp", 0) > 0


def _replacement(pools, cfg):
    """How many players at each position start league-wide, and the value of
    the best non-starter (the replacement level)."""
    teams = int(cfg["teams"])
    counts = Counter(cfg["roster"])
    taken = {p: teams * counts.get(p, 0) for p in FANTASY_POSITIONS}
    for slot in _FLEX_ORDER:
        eligible = league.FLEX_SLOTS[slot]
        for _ in range(teams * counts.get(slot, 0)):
            best = None
            for p in eligible:
                i = taken[p]
                if i < len(pools[p]) and (best is None or pools[p][i] > pools[best][taken[best]]):
                    best = p
            if best is None:
                break
            taken[best] += 1
    repl = {p: (pools[p][taken[p]] if taken[p] < len(pools[p]) else 0.0) for p in FANTASY_POSITIONS}
    return repl, taken


def _tiers(values, starters):
    """Split a sorted (desc) list into tiers at its largest gaps. Only the
    fantasy-relevant top of the list is tiered; the rest get None."""
    m = min(len(values), max(12, int(starters * 1.5)))
    if m < 3:
        return [1] * m + [None] * (len(values) - m)
    k = max(3, min(10, round(m / 5)))
    gaps = sorted(range(m - 1), key=lambda i: values[i] - values[i + 1], reverse=True)[: k - 1]
    breaks = set(gaps)
    tiers, t = [], 1
    for i in range(m):
        tiers.append(t)
        if i in breaks:
            t += 1
    return tiers + [None] * (len(values) - m)


def _finish(rows, cfg, value_key):
    """Add pos_rank, vor, tier and overall rank, ranking by row[value_key]."""
    by_pos = defaultdict(list)
    for r in rows:
        if r.get(value_key) is not None and r["position"] in FANTASY_POSITIONS:
            by_pos[r["position"]].append(r)
    pools = {}
    for p in FANTASY_POSITIONS:
        by_pos[p].sort(key=lambda r: r[value_key], reverse=True)
        pools[p] = [r[value_key] for r in by_pos[p]]
    repl, starters = _replacement(pools, cfg)
    for p in FANTASY_POSITIONS:
        tiers = _tiers(pools[p], starters[p])
        for i, r in enumerate(by_pos[p]):
            r["pos_rank"] = i + 1
            r["vor"] = round(r[value_key] - repl[p], 2)
            r["tier"] = tiers[i]
            r["starter"] = i < starters[p]
    ranked = [r for p in FANTASY_POSITIONS for r in by_pos[p]]
    ranked.sort(key=lambda r: (r["vor"], r[value_key]), reverse=True)
    for i, r in enumerate(ranked):
        r["rank"] = i + 1
    meta = {
        "replacement": {p: round(v, 2) for p, v in repl.items()},
        "starters": starters,
    }
    return ranked, meta


def season_rankings(season, week_from, week_to, metric="total", min_games=1, cfg=None):
    cfg = cfg or league.get_config()
    scoring = cfg["scoring"]
    players = _players()
    agg = {}
    for week, pid, pos, team, opp, st in _load("weekly_stats", season):
        if not (week_from <= week <= week_to) or not _played(st):
            continue
        a = agg.get(pid)
        if a is None:
            a = agg[pid] = {"weeks": {}, "totals": defaultdict(float), "pos": pos, "team": team,
                            "last_week": 0}
        a["weeks"][week] = round(league.points(st, scoring), 2)
        for k in _ALL_STAT_KEYS:
            if k in st:
                a["totals"][k] += st[k]
        if week > a["last_week"]:
            a["last_week"], a["team"] = week, team

    rows = []
    for pid, a in agg.items():
        p = players.get(pid, {})
        pos = p.get("position") or a["pos"]
        if pos not in FANTASY_POSITIONS:
            continue
        pts = [a["weeks"][w] for w in sorted(a["weeks"])]
        gp = len(pts)
        total = round(sum(pts), 2)
        t = a["totals"]
        row = {
            "player_id": pid,
            "name": p.get("full_name") or pid,
            "position": pos,
            "team": p.get("team") or a["team"],
            "age": p.get("age"),
            "injury_status": p.get("injury_status"),
            "gp": gp,
            "total": total,
            "ppg": round(total / gp, 2) if gp else 0,
            "last3": round(sum(pts[-3:]) / len(pts[-3:]), 2) if pts else 0,
            "stdev": round(statistics.pstdev(pts), 2) if gp > 1 else 0,
            "snap_pct": round(100 * t["off_snp"] / t["tm_off_snp"], 1) if t.get("tm_off_snp") else None,
            "weekly": [[w, a["weeks"][w]] for w in sorted(a["weeks"])],
            "stats": {k: round(t[k], 1) for k in STAT_KEYS.get(pos, []) if k in t},
        }
        row["value"] = row["ppg"] if metric == "ppg" else row["total"]
        if metric == "ppg" and gp < min_games:
            row["value"] = None
        rows.append(row)

    ranked, meta = _finish(rows, cfg, "value")
    unranked = [r for r in rows if r["value"] is None]
    meta.update(mode="season", season=str(season), weeks=[week_from, week_to], metric=metric,
                league=cfg["name"])
    return {"meta": meta, "rows": ranked + unranked}


def projection_rankings(season, week_from, week_to, cfg=None):
    cfg = cfg or league.get_config()
    scoring = cfg["scoring"]
    players = _players()
    agg = {}
    for week, pid, pos, team, opp, st in _load("weekly_projections", season):
        if not (week_from <= week <= week_to):
            continue
        pts = league.points(st, scoring)
        if pts == 0 and not st.get("gp"):
            continue
        a = agg.setdefault(pid, {"pts": 0.0, "weeks": {}, "pos": pos, "team": team, "opp": {}})
        a["pts"] += pts
        a["weeks"][week] = round(pts, 2)
        a["opp"][week] = opp

    # Season-to-date production for context.
    actual = defaultdict(list)
    for week, pid, pos, team, opp, st in _load("weekly_stats", season):
        if _played(st):
            actual[pid].append(league.points(st, scoring))

    rows = []
    for pid, a in agg.items():
        p = players.get(pid, {})
        pos = p.get("position") or a["pos"]
        if pos not in FANTASY_POSITIONS:
            continue
        hist = actual.get(pid, [])
        rows.append({
            "player_id": pid,
            "name": p.get("full_name") or pid,
            "position": pos,
            "team": p.get("team") or a["team"],
            "age": p.get("age"),
            "injury_status": p.get("injury_status"),
            "proj": round(a["pts"], 2),
            "proj_weeks": len(a["weeks"]),
            "opponent": a["opp"].get(week_from) if week_from == week_to else None,
            "weekly": [[w, a["weeks"][w]] for w in sorted(a["weeks"])],
            "gp": len(hist),
            "ppg": round(sum(hist) / len(hist), 2) if hist else None,
            "value": round(a["pts"], 2),
        })
    ranked, meta = _finish(rows, cfg, "value")
    meta.update(mode="proj", season=str(season), weeks=[week_from, week_to], metric="proj",
                league=cfg["name"])
    return {"meta": meta, "rows": ranked}


def player_detail(player_id, season, cfg=None):
    cfg = cfg or league.get_config()
    scoring = cfg["scoring"]
    with db.connect() as conn:
        p = conn.execute("SELECT * FROM players WHERE player_id=?", (player_id,)).fetchone()
    weeks = {}
    for week, pid, pos, team, opp, st in _load("weekly_stats", season):
        if pid == player_id:
            weeks.setdefault(week, {})["actual"] = round(league.points(st, scoring), 2) if _played(st) else None
            weeks[week]["opponent"] = opp
            weeks[week]["stats"] = st
            weeks[week]["team"] = team
    for week, pid, pos, team, opp, st in _load("weekly_projections", season):
        if pid == player_id:
            weeks.setdefault(week, {})["proj"] = round(league.points(st, scoring), 2)
            weeks[week].setdefault("opponent", opp)
            weeks[week].setdefault("team", team)
    player = dict(p) if p else {"player_id": player_id}
    _add_missing_reasons(weeks, player, season)
    return {
        "player": player,
        "season": str(season),
        "weeks": [{"week": w, **weeks[w]} for w in sorted(weeks)],
    }


def _add_missing_reasons(weeks, player, season):
    """For every week without fantasy points, explain why: bye, out injured,
    did not play, or not played yet. Sleeper has no week-by-week injury
    history, so an injury is only named for the current run of missed games
    when the player is injured right now."""
    import teams  # local import: teams imports this module

    try:
        sched = teams.schedule(season)
    except Exception:
        sched = []
    games = {}
    for g in sched:
        for side in ("home", "away"):
            games[(g.get(side), g["week"])] = g
    known = {w: e["team"] for w, e in weeks.items() if e.get("team")}

    def team_at(w):
        # The team he was on in the nearest week we have a record for (handles trades).
        if known:
            return known[min(known, key=lambda k: (abs(k - w), -k))]
        return player.get("team")

    played = [w for w, e in weeks.items() if e.get("actual") is not None]
    last_played = max(played, default=0)
    inj = player.get("injury_status")
    inj_detail = " – ".join(x for x in (player.get("injury_body_part"), player.get("injury_notes")) if x)

    for w in range(1, 19):
        e = weeks.setdefault(w, {})
        if e.get("actual") is not None:
            continue
        team = team_at(w)
        g = games.get((team, w)) if team else None
        if g:
            e.setdefault("opponent", g["away"] if g["home"] == team else g["home"])
        if not team:
            e["reason"], e["reason_detail"] = "FA", "Not on an NFL team"
        elif not sched:
            e["reason"], e["reason_detail"] = "No stats", "No stats recorded (schedule unavailable)"
        elif g is None:
            e["reason"], e["reason_detail"] = "BYE", f"{team} bye week"
        elif g.get("status") != "complete":
            if e.get("proj") is not None:
                e["reason"], e["reason_detail"] = "Upcoming", "Game not played yet"
            elif inj:
                e["reason"] = "OUT"
                e["reason_detail"] = f"Not projected to play: currently {inj}" + (f" ({inj_detail})" if inj_detail else "")
            else:
                e["reason"], e["reason_detail"] = "No proj", "Game not played yet; Sleeper has no projection for him"
        elif inj and w > last_played:
            e["reason"] = "OUT"
            e["reason_detail"] = f"Out: currently {inj}" + (f" ({inj_detail})" if inj_detail else "")
        else:
            e["reason"] = "DNP"
            e["reason_detail"] = "Did not play (Sleeper doesn't report why: injury, inactive or not on the roster)"
