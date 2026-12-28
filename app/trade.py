"""My Team: your roster in the connected Sleeper league, how each position
compares with the rest of the league, and trade targets.

Player value is in fantasy points per game over a replacement-level player
(the best player at the position who wouldn't start in this league), so 0 is
a waiver-wire player and 5 means about 5 points a week better.

Redraft value: what the player is worth for the rest of this season.
  Sleeper's projections for the remaining regular-season weeks (70%) plus
  this season's points per game (30%). With no weeks left, this season's
  points per game. Points per game are pulled toward replacement level for
  players with few games, so one big week doesn't make a star.
Dynasty value: what the player is worth over the next few seasons.
  This season's production (and projections), multiplied by an age factor
  that rewards years left before the position's usual decline (RB 26, WR 28,
  TE 29, QB 33) and discounts players past it. Young players with little
  production get a bonus from Sleeper's player rank, which reflects how
  highly the market rates them.

Team needs: each team's best possible lineup is set from its roster. A
position's strength is the value of the players who start there; teams are
ranked 1 (strongest) to N. A position ranked in the bottom half is a need.
A team has a surplus when a bench player at the position would start for a
typical team in the league.

Trade targets for each of your needs are players on other teams who would
start for you and improve your lineup. They rank higher when their team has a
surplus at that position (it can afford to deal him), when that team needs a
position where you have a surplus (you have what it wants), and in dynasty
leagues when the deal suits both teams' plans: rebuilding teams sell older
players, and a rebuilding team shouldn't buy them. Each comes with a
suggested offer of similar value from your bench or surplus.
"""
from collections import Counter, defaultdict

import db
import league
import rankings

POSITIONS = ("QB", "RB", "WR", "TE")
PRIME_END = {"QB": 33, "RB": 26, "WR": 28, "TE": 29}      # age the usual decline starts
AGE_SLOPE = {"QB": 0.06, "RB": 0.12, "WR": 0.08, "TE": 0.08}
SHRINK_GAMES = 3          # pull points per game toward replacement by this many games' worth
LAST_FANTASY_WEEK = 17


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _lineup(players, roster_slots):
    """Best lineup from players [(pid, pos, value)]: {pid: slot}."""
    left = sorted(players, key=lambda p: -p[2])
    used, out = set(), {}
    counts = Counter(roster_slots)
    for slot in [s for s in counts if s not in league.FLEX_SLOTS]:
        for _ in range(counts[slot]):
            best = next((p for p in left if p[1] == slot and p[0] not in used), None)
            if best:
                used.add(best[0]); out[best[0]] = slot
    for slot in ("WRRB_FLEX", "REC_FLEX", "FLEX", "SUPER_FLEX"):
        for _ in range(counts.get(slot, 0)):
            best = next((p for p in left if p[1] in league.FLEX_SLOTS[slot] and p[0] not in used), None)
            if best:
                used.add(best[0]); out[best[0]] = slot
    return out


def _values(season, week, cfg):
    """{pid: {...player, redraft, dynasty, ppg}} for every fantasy player."""
    s = rankings.season_rankings(season, 1, 18, metric="ppg", min_games=1, cfg=cfg)
    repl = s["meta"]["replacement"]
    ros, ros_repl, ros_weeks = {}, {}, 0
    if week and week <= LAST_FANTASY_WEEK:
        p = rankings.projection_rankings(season, week, LAST_FANTASY_WEEK, cfg=cfg)
        ros_weeks = LAST_FANTASY_WEEK - week + 1
        ros = {r["player_id"]: r for r in p["rows"]}
        ros_repl = p["meta"]["replacement"]
    with db.connect() as conn:
        meta = {r["player_id"]: dict(r) for r in conn.execute(
            "SELECT player_id, full_name, position, team, age, years_exp, injury_status, search_rank FROM players")}
    out = {}
    season_rows = {r["player_id"]: r for r in s["rows"]}
    for pid in set(season_rows) | set(ros) | {k for k, m in meta.items() if m["position"] in POSITIONS}:
        m = meta.get(pid) or {}
        r = season_rows.get(pid) or {}
        pos = m.get("position") or r.get("position")
        if pos not in POSITIONS + ("K", "DEF"):
            continue
        rp = repl.get(pos, 0)
        gp = r.get("gp") or 0
        ppg = r.get("ppg") or 0
        season_v = (ppg * gp + rp * SHRINK_GAMES) / (gp + SHRINK_GAMES) - rp if gp else None
        ros_v = None
        if pid in ros and ros_weeks:
            pr = ros[pid]
            ros_v = (pr["value"] - ros_repl.get(pos, 0)) / ros_weeks
        if season_v is None and ros_v is None:
            redraft = -1.0  # no stats or projections: below replacement level
        elif season_v is None:
            redraft = ros_v
        elif ros_v is None:
            redraft = season_v
        else:
            redraft = 0.7 * ros_v + 0.3 * season_v
        base = redraft
        age = m.get("age")
        dynasty = base
        if pos in POSITIONS:
            mult = _clamp(1 + AGE_SLOPE[pos] * (PRIME_END[pos] - age), 0.3, 1.35) if age else 1.0
            dynasty = max(base, 0) * mult + min(base, 0)
            sr = m.get("search_rank") or 9999
            if age and age <= 24 and (m.get("years_exp") or 0) <= 2 and sr < 400:
                dynasty += 3.0 * (400 - sr) / 400
        else:
            dynasty = base * 0.3  # kickers and defenses are easy to replace from year to year
        out[pid] = {"player_id": pid, "name": m.get("full_name") or r.get("name") or pid, "position": pos,
                    "team": m.get("team") or r.get("team"), "age": age, "years_exp": m.get("years_exp"),
                    "injury_status": m.get("injury_status"), "gp": gp, "ppg": ppg or None,
                    "redraft": round(redraft, 2), "dynasty": round(dynasty, 2)}
    return out


def analyze(season, week, league_type=None):
    cfg = league.get_config()
    if cfg.get("source") not in ("sleeper", league.CUSTOM, league.CBS, league.ESPN):
        return {"connected": False}
    rosters = league.get_rosters()
    if not rosters or not rosters.get("teams"):
        return {"connected": True, "teams": [], "error": rosters.get("error") if rosters else "Couldn't load the league's rosters."}
    if not rosters["owners"]:
        return {"connected": True, "teams": [], "error": "Your league's teams have no players yet. Add them under League → Create your own league."}
    if not cfg.get("league_type") and cfg.get("source") == "sleeper":
        # Leagues connected before the app tracked this: ask Sleeper once and remember it.
        try:
            lg = league.sleeper.league(cfg["league_id"]) or {}
            cfg["league_type"] = league.LEAGUE_TYPES.get((lg.get("settings") or {}).get("type"), "redraft")
            db.set_setting("league_config", cfg)
        except OSError:
            pass
    ltype = league_type or cfg.get("league_type_override") or cfg.get("league_type") or "redraft"
    # Dynasty mode values players for the long run unless you set this league's type yourself.
    if db.get_mode() == "dynasty" and not league_type and not cfg.get("league_type_override"):
        ltype = "dynasty"
    key = "dynasty" if ltype in ("dynasty", "keeper") else "redraft"
    vals = _values(season, week, cfg)
    slots = [s for s in cfg["roster"] if s not in ("IDP_FLEX",)]
    n = len(rosters["teams"])

    # Rosters by team.
    by_team = defaultdict(list)
    for pid, o in rosters["owners"].items():
        by_team[o["roster_id"]].append((pid, o["slot"]))
    teams = {}
    for t in rosters["teams"]:
        rid = t["roster_id"]
        players = []
        for pid, slot in by_team.get(rid, []):
            v = vals.get(pid)
            if v:
                players.append({**v, "value": v[key], "sleeper_slot": slot})
        active = [(p["player_id"], p["position"], p["value"]) for p in players if p["sleeper_slot"] not in ("IR", "taxi")]
        lineup = _lineup(active, slots)
        for p in players:
            p["lineup"] = lineup.get(p["player_id"])
        teams[rid] = {**t, "players": players}

    # Position strength, ranks, needs and surpluses.
    weakest = defaultdict(list)
    for t in teams.values():
        t["pos"] = {}
        for pos in POSITIONS:
            starters = [p for p in t["players"] if p["position"] == pos and p["lineup"]]
            strength = sum(max(p["value"], 0) for p in starters)
            t["pos"][pos] = {"strength": round(strength, 2), "starters": [p["player_id"] for p in starters]}
            fixed = [p["value"] for p in starters if p["lineup"] == pos]
            if fixed:
                weakest[pos].append(min(fixed))
    threshold = {pos: sorted(v)[len(v) // 2] if v else 0 for pos, v in weakest.items()}
    for pos in POSITIONS:
        order = sorted(teams.values(), key=lambda t: -t["pos"][pos]["strength"])
        median = order[len(order) // 2]["pos"][pos]["strength"] if order else 0
        for i, t in enumerate(order):
            d = t["pos"][pos]
            d["rank"] = i + 1
            d["need"] = i + 1 > n / 2
            d["gap"] = round(median - d["strength"], 2)
            d["surplus"] = [p["player_id"] for p in sorted(t["players"], key=lambda p: -p["value"])
                            if p["position"] == pos and not p["lineup"] and p["sleeper_slot"] != "IR"
                            and p["value"] > 0 and p["value"] >= 0.75 * threshold.get(pos, 0)]
    # Overall strength and outlook (contending / middle / rebuilding).
    for t in teams.values():
        t["strength"] = round(sum(max(p["redraft"], 0) for p in t["players"] if p["lineup"]), 2)
        ages = [p["age"] for p in t["players"] if p["lineup"] and p["age"] and p["position"] in POSITIONS]
        t["avg_age"] = round(sum(ages) / len(ages), 1) if ages else None
    order = sorted(teams.values(), key=lambda t: -t["strength"])
    for i, t in enumerate(order):
        t["strength_rank"] = i + 1
        t["outlook"] = "contending" if i < n / 3 else "rebuilding" if i >= 2 * n / 3 else "middle"

    my_id = cfg.get("my_roster_id")
    mine = teams.get(my_id)
    result = {"connected": True, "league": {"name": cfg.get("name"), "type": ltype, "value_type": key,
                                            "sleeper_type": cfg.get("league_type"), "custom": cfg.get("source") == league.CUSTOM, "teams": n, "roster": cfg["roster"]},
              "my_roster_id": my_id, "fetched_at": rosters.get("fetched_at"),
              "threshold": {k: round(v, 2) for k, v in threshold.items()},
              "teams": [_public(t) for t in order]}
    if mine:
        result["targets"] = _targets(mine, teams, key, threshold, slots)
    return result


def _public(t):
    return {k: t[k] for k in ("roster_id", "name", "owner", "wins", "losses", "ties", "strength", "strength_rank",
                              "outlook", "avg_age", "pos", "players")}


def _lineup_value(players, slots):
    active = [(p["player_id"], p["position"], p["value"]) for p in players if p["sleeper_slot"] not in ("IR", "taxi")]
    vals = {p[0]: p[2] for p in active}
    return sum(vals[pid] for pid in _lineup(active, slots))


def _offer(mine, partner, target, key, pos, slots):
    """Players of yours of similar value that the partner would want, such that
    your best lineup is still better after the trade (so it never hands over a
    starter you can't replace)."""
    target_value = target["value"]
    pool = [p for p in mine["players"] if p["position"] in POSITIONS and p["sleeper_slot"] != "IR"
            and p["value"] > 0 and p["position"] != pos]
    base = _lineup_value(mine["players"], slots)
    wants = {q for q in POSITIONS if partner["pos"][q]["need"]}
    rebuilding = key == "dynasty" and partner["outlook"] == "rebuilding"

    def appeal(p):
        a = 1.0 + (0.5 if p["position"] in wants else 0)
        if rebuilding and p["age"]:
            a += 0.3 if p["age"] <= PRIME_END[p["position"]] - 2 else -0.4
        if p["lineup"]:
            a -= 0.3  # prefer giving up bench players over starters
        return a
    lo, hi = 0.9 * target_value, 1.4 * target_value
    best = None
    for i, a in enumerate(pool):
        for b in [None] + pool[i + 1:]:
            combo = [a] + ([b] if b else [])
            total = sum(p["value"] for p in combo)
            if not lo <= total <= hi:
                continue
            ids = {p["player_id"] for p in combo}
            after = [p for p in mine["players"] if p["player_id"] not in ids] + [{**target, "sleeper_slot": "bench"}]
            gain = _lineup_value(after, slots) - base
            if gain < 0.5:
                continue  # you'd be no better off
            score = (sum(appeal(p) for p in combo) / len(combo) - 0.15 * (len(combo) - 1)
                     - abs(total - target_value) / max(target_value, 1) * 0.5 + 0.1 * gain)
            if not best or score > best[0]:
                best = (score, combo, total, gain)
    if not best:
        return None
    return {"players": [p["player_id"] for p in best[1]], "value": round(best[2], 2), "gain": round(best[3], 2),
            "fills_need": any(p["position"] in wants for p in best[1]),
            "uses_starter": any(p["lineup"] for p in best[1])}


STATUS_TEXT = {"Out": "out this week", "IR": "on injured reserve", "Doubtful": "doubtful this week", "PUP": "on the PUP list"}


def _targets(mine, teams, key, threshold, slots):
    out = {}
    n = len(teams)
    # Where you have more than you need: a surplus, or a top-third position you can sell from.
    my_extra = {q for q in POSITIONS if mine["pos"][q]["surplus"] or mine["pos"][q]["rank"] <= n / 3}
    for pos in POSITIONS:
        d = mine["pos"][pos]
        my_starters = [p for p in mine["players"] if p["player_id"] in d["starters"]]
        weakest = min(my_starters, key=lambda p: p["value"], default=None)
        floor = weakest["value"] if weakest else 0.0
        cands = []
        for t in teams.values():
            if t["roster_id"] == mine["roster_id"]:
                continue
            tp = t["pos"][pos]
            best_there = max((p["value"] for p in t["players"] if p["position"] == pos), default=0)
            cornerstones = {p["player_id"] for p in sorted(t["players"], key=lambda p: -p["value"])[:2]}
            for p in t["players"]:
                if p["position"] != pos or p["sleeper_slot"] == "IR":
                    continue
                upgrade = p["value"] - floor
                if upgrade < 0.5:
                    continue
                why = [f"+{upgrade:.1f} points a week over your weakest starting {pos}"
                       + (f" ({weakest['name']})" if weakest else "")]
                score = min(upgrade, 8.0)  # beyond this, a bigger upgrade mostly means a bigger price
                if p["player_id"] in cornerstones:
                    score -= 4.0; why.append(f"one of {t['name']}'s two most valuable players, so he'll be expensive")
                if p["player_id"] in tp["surplus"]:
                    score += 2.0; why.append(f"{t['name']} has extra {pos}s and he's on their bench")
                elif len(tp["surplus"]) and p["value"] < best_there:
                    score += 1.0; why.append(f"{t['name']} is deep at {pos}")
                elif tp["need"] and p["value"] >= best_there:
                    score -= 2.0; why.append(f"he's {t['name']}'s best {pos} and they're thin there, so he'll cost more")
                their_needs = [q for q in POSITIONS if t["pos"][q]["need"] and q in my_extra and q != pos]
                if their_needs:
                    score += 1.5; why.append(f"they need {' and '.join(their_needs)}, where you have extra")
                if key == "dynasty" and p["age"]:
                    old = p["age"] >= PRIME_END[pos] - 1
                    if t["outlook"] == "rebuilding" and old:
                        score += 1.5; why.append(f"{t['name']} looks to be rebuilding, so a {p['age']}-year-old is a natural sell")
                    if mine["outlook"] == "rebuilding" and old:
                        score -= 3.0; why.append(f"at {p['age']} he doesn't fit a rebuild")
                    if mine["outlook"] == "rebuilding" and p["age"] <= PRIME_END[pos] - 3:
                        score += 1.0; why.append("young enough to grow with your rebuild")
                if p.get("injury_status") in STATUS_TEXT:
                    score -= 1.5 if key == "redraft" else 0.5
                    why.append(f"currently {STATUS_TEXT[p['injury_status']]}")
                cands.append({"player_id": p["player_id"], "roster_id": t["roster_id"], "team_name": t["name"],
                              "value": p["value"], "upgrade": round(upgrade, 2), "score": score, "why": why})
        # A target you can actually pay for ranks above one you can't.
        for c in cands:
            target = next(p for p in teams[c["roster_id"]]["players"] if p["player_id"] == c["player_id"])
            c["offer"] = _offer(mine, teams[c["roster_id"]], target, key, pos, slots)
            if not c["offer"]:
                c["score"] -= 3.0
            elif c["offer"]["fills_need"]:
                c["score"] += 0.5
            c["score"] = round(c["score"], 2)
        cands.sort(key=lambda c: -c["score"])
        out[pos] = {"need": d["need"], "rank": d["rank"], "floor": round(floor, 2), "targets": cands[:5]}
    return out
