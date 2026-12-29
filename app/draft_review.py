"""Draft Analyzer: how every pick in a real Sleeper league draft turned out.

Each pick is scored as "value over slot": the player's season value over
replacement (VOR, in fantasy points, with that league's scoring and lineup)
minus the VOR you'd expect from that pick, which is the VOR of the player who
finished at that overall rank. So a 9th-round pick who finishes like a
1st-rounder (Chuba Hubbard, say) shows a large positive number, and a
1st-rounder who finishes outside the top 100 a large negative one.

It also compares the player's place among his position in the draft (the 30th
RB taken) with where he finished at his position (RB2).
"""
import time

import db
import league
import rankings
import sleeper
import sync

CHAIN_MAX_AGE = 12 * 3600
SEASONS_BACK = 6


def default_league_id():
    """The open Sleeper league. With a CBS, ESPN or hand-made league open there's no Sleeper ID to
    fall back on (site_league handles CBS and ESPN); with no league at all, the last one looked at."""
    cfg = league.get_config()
    if cfg.get("source") == "sleeper" and cfg.get("league_id"):
        return str(cfg["league_id"])
    if cfg.get("source") in (league.CBS, league.ESPN, league.CUSTOM):
        return None
    last = str(db.get_setting("draft_review_league") or "")
    return last if last.isdigit() else None


def site_league(league_id=None):
    """The open league's settings when it's a CBS or ESPN league and no other league was asked for."""
    cfg = league.get_config()
    if cfg.get("source") in (league.CBS, league.ESPN) and (not league_id or str(league_id) == str(cfg.get("league_id"))):
        return cfg
    if league_id and str(league_id).startswith(("cbs:", "espn:")):
        raise ValueError("Open that league first: click its pill at the top.")
    return None


def no_league_message(what):
    if league.get_config().get("source") == league.CUSTOM:
        return f"A league you made yourself has no {what} to load. Enter a Sleeper league ID to look at one, or open a Sleeper, CBS or ESPN league with its pill at the top."
    return f"Enter your Sleeper league ID to load its {what}, or open a CBS or ESPN league with its pill at the top."


def _site_draft(cfg, season):
    """A CBS or ESPN league's draft this season, in the same shape as _draft."""
    picks = [{"player_id": pid, **p} for pid, lst in (league.get_drafts(cfg).get("picks") or {}).items() for p in lst
             if p.get("season") == str(season)]
    if not picks:
        return None
    teams = cfg.get("teams") or 12
    names = {str(t["roster_id"]): t["name"] for t in (league.get_rosters() or {}).get("teams") or []}
    slot_of = {str(p["roster_id"]): p.get("in_round") or ((p.get("pick_no") or 1) - 1) % teams + 1
               for p in picks if p.get("round") == 1 and p.get("roster_id") is not None}
    return {
        "league_id": cfg["league_id"], "draft_id": f"{cfg['league_id']}:{season}", "season": str(season),
        "name": cfg.get("name") or "League", "type": "snake", "status": "complete",
        "rounds": max((p.get("round") or 0) for p in picks), "teams": teams,
        "slot_to_roster": {str(s): int(r) if r.isdigit() else r for r, s in slot_of.items()},
        "team_names": names,
        "cfg": {"name": cfg.get("name") or "League", "teams": teams, "roster": list(cfg.get("roster") or league.DEFAULT_ROSTER),
                "scoring": dict(cfg.get("scoring") or {})},
        "picks": [{"player_id": p["player_id"], "round": p.get("round"), "pick_no": p.get("pick_no"),
                   "draft_slot": slot_of.get(str(p.get("roster_id"))), "roster_id": p.get("roster_id"),
                   "keeper": bool(p.get("keeper")), "amount": p.get("amount"), "name": "", "position": None} for p in picks],
    }


def _chain(league_id):
    """This league and its earlier seasons: [{season, league_id, name, drafts:[{draft_id, type, status, rounds, teams}]}]."""
    key = f"draft_review_chain:{league_id}"
    cached = db.get_setting(key)
    if cached and time.time() - cached.get("fetched_at", 0) < CHAIN_MAX_AGE:
        return cached["seasons"]
    out, lid = [], league_id
    for _ in range(SEASONS_BACK):
        if not lid or lid == "0":
            break
        lg = sleeper.league(lid)
        if not lg:
            break
        drafts = [{"draft_id": d["draft_id"], "type": d.get("type"), "status": d.get("status"),
                   "rounds": (d.get("settings") or {}).get("rounds"), "teams": (d.get("settings") or {}).get("teams")}
                  for d in sleeper.league_drafts(lid) or []]
        out.append({"season": str(lg.get("season")), "league_id": str(lid), "name": lg.get("name") or "League", "drafts": drafts})
        lid = lg.get("previous_league_id")
    db.set_setting(key, {"fetched_at": int(time.time()), "seasons": out})
    return out


def _draft(league_id, draft_id):
    """Picks, the league's scoring and team names for one draft. Completed drafts are cached for good."""
    key = f"draft_review:{draft_id}"
    cached = db.get_setting(key)
    if cached:
        return cached
    lg = sleeper.league(league_id) or {}
    d = next((x for x in sleeper.league_drafts(league_id) or [] if str(x["draft_id"]) == str(draft_id)), None)
    if not d:
        raise ValueError("That draft isn't in this league")
    picks = sleeper.draft_picks(draft_id) or []
    users = {u["user_id"]: u for u in sleeper.league_users(league_id) or []}
    rosters = sleeper.league_rosters(league_id) or []
    names = {}
    for r in rosters:
        u = users.get(r.get("owner_id")) or {}
        names[r["roster_id"]] = (u.get("metadata") or {}).get("team_name") or u.get("display_name") or f"Team {r['roster_id']}"
    st = d.get("settings") or {}
    data = {
        "league_id": str(league_id), "draft_id": str(draft_id), "season": str(d.get("season") or lg.get("season")),
        "name": lg.get("name") or "League", "type": d.get("type"), "status": d.get("status"),
        "rounds": st.get("rounds"), "teams": st.get("teams") or lg.get("total_rosters"),
        "slot_to_roster": {str(k): v for k, v in (d.get("slot_to_roster_id") or {}).items()},
        "team_names": {str(k): v for k, v in names.items()},
        "cfg": {"name": lg.get("name") or "League", "teams": lg.get("total_rosters") or st.get("teams") or 12,
                "roster": [s for s in (lg.get("roster_positions") or []) if s != "BN"] or list(league.DEFAULT_ROSTER),
                "scoring": {k: v for k, v in (lg.get("scoring_settings") or {}).items() if isinstance(v, (int, float))}},
        "picks": [{"player_id": p.get("player_id"), "round": p.get("round"), "pick_no": p.get("pick_no"),
                   "draft_slot": p.get("draft_slot"), "roster_id": p.get("roster_id"), "keeper": bool(p.get("is_keeper")),
                   "amount": (p.get("metadata") or {}).get("amount"),
                   "name": " ".join(x for x in ((p.get("metadata") or {}).get("first_name"), (p.get("metadata") or {}).get("last_name")) if x),
                   "position": (p.get("metadata") or {}).get("position")} for p in picks],
    }
    if d.get("status") == "complete":
        db.set_setting(key, data)
    return data


MISSED_FLAG = 3  # games missed before a season counts as hurt by injury
INJURED_NOW = {"Out", "IR", "PUP", "Doubtful", "Sus"}


def _ranges(weeks):
    """[3,4,5,9] -> 'weeks 3–5, 9'."""
    out, start = [], None
    for i, w in enumerate(weeks):
        if start is None:
            start = w
        if i + 1 == len(weeks) or weeks[i + 1] != w + 1:
            out.append(f"{start}" if start == w else f"{start}–{w}")
            start = None
    return ("week " if len(weeks) == 1 else "weeks ") + ", ".join(out)


def _injuries(season, weeks, player_ids):
    """Games each player missed while his NFL team played. Sleeper keeps no week-by-week injury
    history, so a long absence is read as an injury; a current injury is named when Sleeper has one."""
    # A team "played" a week when any of its players has stats for it: that skips byes, and games
    # that have happened since the last sync, without needing the schedule.
    games, played = set(), {}
    for week, pid, _pos, team, _opp, st in rankings._load("weekly_stats", season):
        if week > weeks or not rankings._played(st):
            continue
        if team:
            games.add((team, week))
        if pid in player_ids:
            played.setdefault(pid, {})[week] = team
    with db.connect() as conn:
        info = {r["player_id"]: dict(r) for r in conn.execute(
            f"SELECT player_id, team, injury_status, injury_body_part, injury_notes FROM players WHERE player_id IN ({','.join('?' * len(player_ids))})",
            list(player_ids))}
    current = str(season) == str((db.get_setting("nfl_state") or {}).get("season"))
    out = {}
    for pid in player_ids:
        known, p = played.get(pid, {}), info.get(pid, {})
        if p.get("team") is None and not known:
            continue  # not on a team: nothing to compare with

        def team_at(w):
            return known[min(known, key=lambda k: (abs(k - w), -k))] if known else p.get("team")

        missed = [w for w in range(1, weeks + 1) if w not in known and (team_at(w), w) in games]
        hurt_now = current and p.get("injury_status") in INJURED_NOW
        if len(missed) < MISSED_FLAG and not (hurt_now and missed):
            continue
        what = " – ".join(x for x in (p.get("injury_body_part"), p.get("injury_notes")) if x)
        detail = f"Missed {len(missed)} game{'s' if len(missed) != 1 else ''} ({_ranges(missed)})"
        if hurt_now:
            detail += f"; currently {p['injury_status']}" + (f": {what}" if what else "")
        elif not known:
            detail += "; didn't play all season"
        out[pid] = {"missed": len(missed), "detail": detail, "now": p.get("injury_status") if hurt_now else None}
    return out


def analyze(league_id=None, season=None):
    site = site_league(league_id)
    if site:
        # CBS and ESPN serve this season's draft only.
        now = str((db.get_setting("nfl_state") or {}).get("season") or time.strftime("%Y"))
        d = _site_draft(site, now)
        base = {"ready": True, "league_id": site["league_id"], "site": site["source"], "season": now,
                "league_name": site.get("name") or "League", "seasons": [{"season": now, "drafts": 1 if d else 0}]}
        if not d:
            return {**base, "message": f"No completed draft in the {now} season yet."}
    else:
        league_id = str(league_id or default_league_id() or "").strip()
        if not league_id:
            return {"ready": False, "message": no_league_message("drafts")}
        if not league_id.isdigit():
            raise ValueError("A Sleeper league ID is a long number, like 1048293746512345678")
        seasons = _chain(league_id)
        if not seasons:
            raise ValueError("No Sleeper league found with that ID")
        db.set_setting("draft_review_league", league_id)
        choice = next((s for s in seasons if s["season"] == str(season)), None) if season else None
        choice = choice or next((s for s in seasons if any(d["status"] == "complete" for d in s["drafts"])), seasons[0])
        draft = next((d for d in choice["drafts"] if d["status"] == "complete"), None)
        base = {"ready": True, "league_id": league_id, "site": "sleeper", "season": choice["season"], "league_name": choice["name"],
                "seasons": [{"season": s["season"], "drafts": len([d for d in s["drafts"] if d["status"] == "complete"])} for s in seasons]}
        if not draft:
            return {**base, "message": f"No completed draft in the {choice['season']} season."}
        d = _draft(choice["league_id"], draft["draft_id"])

    # How the season went, with that league's scoring and lineup.
    state = db.get_setting("nfl_state") or {}
    weeks = sync.weeks_played(state, d["season"]) if state else 18
    result = rankings.season_rankings(d["season"], 1, weeks or 18, cfg=d["cfg"])
    rows = {r["player_id"]: r for r in result["rows"] if r.get("rank")}
    if not rows:
        return {**base, "message": f"No {d['season']} stats on this computer yet. Choose {d['season']} in the season menu at the top and sync it."}
    by_rank = sorted(rows.values(), key=lambda r: r["rank"])

    # Value below replacement level counts as zero: a bench player who never starts is worth nothing, not less.
    # Expected value at a pick: the average finisher within about half a round either side of that spot,
    # since no draft can tell 2nd from 5th.
    vors = [max(r["vor"], 0.0) for r in by_rank]
    half = max(2, (d["teams"] or 12) // 2)

    def expected(pick_no):
        lo = max(0, pick_no - 1 - half)
        hi = min(len(vors), pick_no + half)
        window = vors[lo:hi] or [0.0]
        return sum(window) / len(window)

    hurt = _injuries(d["season"], weeks or 18, {p["player_id"] for p in d["picks"] if p.get("player_id")})
    pos_taken, out = {}, []
    for p in sorted(d["picks"], key=lambda x: x["pick_no"] or 0):
        pid = p["player_id"]
        r = rows.get(pid)
        pos = (r or {}).get("position") or p.get("position") or "?"
        pos_taken[pos] = pos_taken.get(pos, 0) + 1
        vor = max(r["vor"], 0.0) if r else 0.0
        exp = expected(p["pick_no"])
        out.append({
            **{k: p[k] for k in ("player_id", "round", "pick_no", "draft_slot", "roster_id", "keeper", "amount")},
            "name": (r or {}).get("name") or p.get("name") or pid, "position": pos, "team": (r or {}).get("team"),
            "in_round": ((p["pick_no"] or 1) - 1) % (d["teams"] or 12) + 1,
            "pos_drafted": pos_taken[pos], "pos_finish": (r or {}).get("pos_rank"), "finish": (r or {}).get("rank"),
            "total": (r or {}).get("total", 0), "ppg": (r or {}).get("ppg", 0), "gp": (r or {}).get("gp", 0),
            "vor": round(vor, 1), "expected": round(exp, 1), "value": round(vor - exp, 1),
            "pos_gain": (pos_taken[pos] - r["pos_rank"]) if r else None,
            "injury": hurt.get(pid),
            "team_name": d["team_names"].get(str(p["roster_id"])) or f"Team {p['roster_id']}",
        })

    # Rank steals and busts.
    by_value = sorted(out, key=lambda x: x["value"], reverse=True)
    for i, x in enumerate(by_value):
        x["value_rank"] = i + 1
    n = len(out)
    steals = [x["pick_no"] for x in by_value[:10]]
    busts = [x["pick_no"] for x in by_value[-10:]][::-1]

    # Team grades: total value over slot.
    teams = {}
    for x in out:
        t = teams.setdefault(x["roster_id"], {"roster_id": x["roster_id"], "name": x["team_name"], "value": 0.0, "picks": 0,
                                              "best": None, "worst": None})
        t["value"] += x["value"]
        t["picks"] += 1
        if not t["best"] or x["value"] > t["best"]["value"]:
            t["best"] = {"name": x["name"], "value": x["value"], "pick_no": x["pick_no"]}
        if not t["worst"] or x["value"] < t["worst"]["value"]:
            t["worst"] = {"name": x["name"], "value": x["value"], "pick_no": x["pick_no"]}
    # Injuries and undrafted breakouts pull every team below zero, so grade against the league average.
    grades = sorted(teams.values(), key=lambda t: t["value"], reverse=True)
    avg = sum(t["value"] for t in grades) / max(len(grades), 1)
    for i, t in enumerate(grades):
        t["total"] = round(t["value"], 1)
        t["value"] = round(t["value"] - avg, 1)
        t["rank"] = i + 1
        t["grade"] = "A" if i < len(grades) * 0.2 else "B" if i < len(grades) * 0.4 else "C" if i < len(grades) * 0.6 else "D" if i < len(grades) * 0.8 else "F"

    # Best players nobody drafted.
    drafted = {x["player_id"] for x in out}
    undrafted = [{"player_id": r["player_id"], "name": r["name"], "position": r["position"], "team": r["team"],
                  "finish": r["rank"], "pos_finish": r["pos_rank"], "vor": r["vor"], "total": r["total"], "gp": r["gp"]}
                 for r in by_rank if r["player_id"] not in drafted][:10]

    columns = []
    for s in range(1, (d["teams"] or 12) + 1):
        rid = d["slot_to_roster"].get(str(s))
        if rid is None:
            rid = next((x["roster_id"] for x in out if x["round"] == 1 and x["draft_slot"] == s), None)
        columns.append({"slot": s, "roster_id": rid, "name": d["team_names"].get(str(rid)) or f"Slot {s}"})

    return {**base, "draft": {"draft_id": d["draft_id"], "type": d["type"], "rounds": d["rounds"], "teams": d["teams"],
                              "weeks": weeks, "scoring": d["cfg"]["name"]},
            "columns": columns, "picks": out, "steals": steals, "busts": busts, "grades": grades,
            "undrafted": undrafted, "max_value": max((abs(x["value"]) for x in out), default=1), "count": n}
