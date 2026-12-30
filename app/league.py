"""League configuration: scoring rules and roster slots.

Scoring keys use Sleeper's stat names, so a Sleeper league's scoring_settings
can be used as-is: points = sum(stat_value * scoring[stat]).
"""
import time

import cbs
import db
import espn
import sleeper

_BASE_SCORING = {
    # Passing
    "pass_yd": 0.04, "pass_td": 4, "pass_int": -1, "pass_2pt": 2,
    # Rushing / receiving
    "rush_yd": 0.1, "rush_td": 6, "rush_2pt": 2,
    "rec": 0, "rec_yd": 0.1, "rec_td": 6, "rec_2pt": 2,
    "fum_lost": -2, "fum_rec_td": 6,
    # Kicking
    "fgm_0_19": 3, "fgm_20_29": 3, "fgm_30_39": 3, "fgm_40_49": 4, "fgm_50p": 5,
    "xpm": 1, "fgmiss": -1, "xpmiss": -1,
    # Team defense / special teams
    "def_td": 6, "def_st_td": 6, "st_td": 6, "sack": 1, "int": 2, "fum_rec": 2,
    "ff": 1, "safe": 2, "blk_kick": 2, "def_st_ff": 1, "def_st_fum_rec": 1,
    "st_ff": 1, "st_fum_rec": 1,
    "pts_allow_0": 10, "pts_allow_1_6": 7, "pts_allow_7_13": 4, "pts_allow_14_20": 1,
    "pts_allow_21_27": 0, "pts_allow_28_34": -1, "pts_allow_35p": -4,
}

PRESETS = {
    "std": {"label": "Standard", "scoring": {**_BASE_SCORING, "rec": 0}},
    "half": {"label": "Half PPR", "scoring": {**_BASE_SCORING, "rec": 0.5}},
    "ppr": {"label": "PPR", "scoring": {**_BASE_SCORING, "rec": 1}},
}

DEFAULT_ROSTER = ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "K", "DEF"]

# Which positions each flex slot accepts (Sleeper slot names).
FLEX_SLOTS = {
    "FLEX": ["RB", "WR", "TE"],
    "SUPER_FLEX": ["QB", "RB", "WR", "TE"],
    "REC_FLEX": ["WR", "TE"],
    "WRRB_FLEX": ["RB", "WR"],
}


def default_config():
    return {
        "source": "preset",
        "preset": "ppr",
        "name": "PPR (12 teams)",
        "teams": 12,
        "roster": list(DEFAULT_ROSTER),
        "scoring": dict(PRESETS["ppr"]["scoring"]),
    }


def get_config():
    cfg = db.get_setting("league_config")
    return cfg or default_config()


def save_config(cfg):
    cfg = {**default_config(), **cfg}
    if cfg.get("source") == "preset":
        preset = PRESETS.get(cfg.get("preset"), PRESETS["ppr"])
        cfg["scoring"] = dict(preset["scoring"])
        cfg["name"] = f"{preset['label']} ({int(cfg['teams'])} teams)"
    cfg["teams"] = max(2, min(32, int(cfg["teams"])))
    cfg["roster"] = [s for s in cfg["roster"] if s in sleeper.FANTASY_POSITIONS or s in FLEX_SLOTS]
    db.set_setting("league_config", cfg)
    return cfg


LEAGUE_TYPES = {0: "redraft", 1: "keeper", 2: "dynasty"}


def set_league_type(value):
    """Your choice of redraft/keeper/dynasty for the My Team analysis; None follows Sleeper's setting."""
    if value not in (None, "", "redraft", "keeper", "dynasty"):
        raise ValueError("League type must be redraft, keeper or dynasty")
    cfg = get_config()
    cfg["league_type_override"] = value or None
    db.set_setting("league_config", cfg)
    return cfg


def find_leagues(username, season):
    """The NFL leagues a Sleeper user is in for a season."""
    username = (username or "").strip()
    if not username:
        raise ValueError("Enter your Sleeper username")
    u = sleeper.user(username)
    if not u or not u.get("user_id"):
        raise ValueError(f"No Sleeper user named '{username}'")
    leagues = sleeper.user_leagues(u["user_id"], season)
    return {
        "user": {"user_id": u["user_id"], "display_name": u.get("display_name") or username},
        "season": str(season),
        "leagues": [{
            "league_id": lg["league_id"], "name": lg.get("name") or "Sleeper league",
            "teams": lg.get("total_rosters"), "status": lg.get("status"),
            "scoring": _scoring_label(lg.get("scoring_settings") or {}),
        } for lg in leagues],
    }


def _scoring_label(sc):
    rec = sc.get("rec", 0)
    return "PPR" if rec >= 1 else "Half PPR" if rec >= 0.5 else "Standard"


def import_sleeper_league(league_id, user_id=None):
    league_id = str(league_id or "").strip()
    if not league_id.isdigit():
        raise ValueError("A Sleeper league ID is a long number, like 1048293746512345678")
    lg = sleeper.league(league_id)
    if not lg:
        raise ValueError("No Sleeper league found with that ID")
    scoring = {k: v for k, v in (lg.get("scoring_settings") or {}).items() if isinstance(v, (int, float))}
    roster = [s for s in (lg.get("roster_positions") or []) if s != "BN"]
    cfg = save_config({
        "source": "sleeper",
        "league_id": league_id,
        "name": f"{lg.get('name', 'Sleeper league')} ({lg.get('season', '')})",
        "teams": lg.get("total_rosters") or 12,
        "roster": roster or list(DEFAULT_ROSTER),
        "scoring": scoring,
        "user_id": str(user_id) if user_id else get_config().get("user_id"),
        # Sleeper's league type: 0 redraft, 1 keeper, 2 dynasty.
        "league_type": LEAGUE_TYPES.get((lg.get("settings") or {}).get("type"), "redraft"),
    })
    rosters = refresh_rosters(cfg)
    # Pick the user's team automatically when we know who they are.
    mine = next((t for t in rosters["teams"] if cfg.get("user_id") and t["owner_id"] == cfg["user_id"]), None)
    if mine:
        set_my_team(mine["roster_id"])
    remember(get_config())
    return get_config()


# ---------- rosters: who owns which player ----------
ROSTER_MAX_AGE = 15 * 60  # seconds; rosters change with waivers and trades


def refresh_rosters(cfg=None):
    """Fetch every team's roster in the open league (Sleeper, CBS or ESPN) and store it."""
    cfg = cfg or get_config()
    if cfg.get("source") in (CBS, ESPN):
        data = {**_site_fetch(cfg), "league_id": cfg["league_id"]}
        db.set_setting("league_rosters", data)
        return data
    if cfg.get("source") != "sleeper" or not cfg.get("league_id"):
        db.set_setting("league_rosters", None)
        return {"teams": [], "owners": {}}
    rosters = sleeper.league_rosters(cfg["league_id"])
    users = {u["user_id"]: u for u in sleeper.league_users(cfg["league_id"])}
    teams, owners = [], {}
    for r in rosters:
        u = users.get(r.get("owner_id")) or {}
        name = (u.get("metadata") or {}).get("team_name") or u.get("display_name") or f"Team {r['roster_id']}"
        st = r.get("settings") or {}
        teams.append({
            "roster_id": r["roster_id"], "owner_id": r.get("owner_id"), "name": name,
            "owner": u.get("display_name") or "", "wins": st.get("wins", 0), "losses": st.get("losses", 0),
            "ties": st.get("ties", 0), "players": len(r.get("players") or []),
        })
        starters = set(r.get("starters") or [])
        reserve = set(r.get("reserve") or [])
        taxi = set(r.get("taxi") or [])
        for pid in r.get("players") or []:
            owners[pid] = {"roster_id": r["roster_id"],
                           "slot": "starter" if pid in starters else "IR" if pid in reserve else "taxi" if pid in taxi else "bench"}
    teams.sort(key=lambda t: (-t["wins"], t["losses"], t["name"].lower()))
    data = {"league_id": cfg["league_id"], "teams": teams, "owners": owners, "fetched_at": int(time.time())}
    db.set_setting("league_rosters", data)
    return data


def get_rosters(max_age=ROSTER_MAX_AGE):
    """Stored rosters, refreshed from Sleeper when older than max_age. Falls back to the stored copy offline.
    Also carries each player's draft position and your keeper choices. A league you built yourself
    (source "custom") comes straight from its saved teams."""
    cfg = get_config()
    ltype = cfg.get("league_type_override") or cfg.get("league_type") or "redraft"
    if cfg.get("source") == CUSTOM:
        custom = get_custom() or {}
        data = _custom_rosters(custom)
        return {**data, "my_roster_id": cfg.get("my_roster_id"), "custom": True, "drafts": {}, "draft_seasons": [],
                "keeper": _keeper_info(cfg, ltype == "keeper", custom.get("max_keepers") or 0)}
    if cfg.get("source") in (CBS, ESPN):
        return _site_rosters(cfg, ltype, max_age)
    if cfg.get("source") != "sleeper":
        return None
    data = db.get_setting("league_rosters")
    stale = not data or data.get("league_id") != cfg.get("league_id") or time.time() - data.get("fetched_at", 0) > max_age
    if stale:
        try:
            data = refresh_rosters(cfg)
        except OSError:
            pass
    if data:
        drafts = get_drafts(cfg)
        data = {**data, "my_roster_id": cfg.get("my_roster_id"), "site": "sleeper", "drafts": drafts.get("picks", {}),
                "draft_seasons": drafts.get("seasons", []),
                "keeper": _keeper_info(cfg, ltype == "keeper" or drafts.get("keepers_used", False), drafts.get("max_keepers") or 0)}
    return data


# ---------- a league you build yourself: name the teams and fill their rosters ----------
CUSTOM = "custom"


def get_custom():
    return db.get_setting("custom_league")


def _custom_rosters(custom):
    teams, owners = [], {}
    for t in custom.get("teams") or []:
        teams.append({"roster_id": t["roster_id"], "owner_id": None, "name": t["name"], "owner": t.get("owner") or "",
                      "wins": 0, "losses": 0, "ties": 0, "players": len(t["players"])})
        for pid in t["players"]:
            owners[pid] = {"roster_id": t["roster_id"], "slot": "roster"}
    return {"league_id": CUSTOM, "teams": teams, "owners": owners, "fetched_at": custom.get("saved_at") or 0}


def save_custom(data):
    """Validate and save your own league, then make it the active league."""
    if not isinstance(data, dict):
        raise ValueError("League data is missing")
    name = str(data.get("name") or "").strip()[:60] or "My league"
    preset = data.get("preset") if data.get("preset") in PRESETS else "ppr"
    ltype = data.get("league_type") if data.get("league_type") in ("redraft", "keeper", "dynasty") else "redraft"
    roster = [s for s in (data.get("roster") or []) if s in sleeper.FANTASY_POSITIONS or s in FLEX_SLOTS][:30] or list(DEFAULT_ROSTER)
    raw = data.get("teams") or []
    if not isinstance(raw, list) or not 2 <= len(raw) <= 32:
        raise ValueError("A league needs 2 to 32 teams")
    with db.connect() as conn:
        known = {r["player_id"] for r in conn.execute("SELECT player_id FROM players")}
    teams, seen, used_ids = [], {}, set()
    for i, t in enumerate(raw):
        rid = t.get("roster_id")
        rid = int(rid) if isinstance(rid, int) or (isinstance(rid, str) and rid.isdigit()) else None
        if not rid or rid in used_ids:
            rid = max(used_ids | {0}) + 1
        used_ids.add(rid)
        tname = str(t.get("name") or "").strip()[:40] or f"Team {i + 1}"
        players = []
        for pid in t.get("players") or []:
            pid = str(pid)
            if pid not in known:
                continue
            if pid in seen:
                raise ValueError(f"A player is on two teams ({seen[pid]} and {tname}). Remove him from one.")
            seen[pid] = tname
            players.append(pid)
        teams.append({"roster_id": rid, "name": tname, "owner": str(t.get("owner") or "").strip()[:40], "players": players})
    mine = data.get("my_roster_id")
    mine = int(mine) if mine not in (None, "") and int(mine) in used_ids else None
    custom = {"name": name, "preset": preset, "league_type": ltype, "roster": roster, "teams": teams, "my_roster_id": mine,
              "max_keepers": max(0, min(30, int(data.get("max_keepers") or 0))), "saved_at": int(time.time())}
    db.set_setting("custom_league", custom)
    activate_custom()
    return custom


def activate_custom():
    custom = get_custom()
    if not custom:
        raise ValueError("You haven't created a league yet")
    db.set_setting("league_rosters", None)
    return save_config({"source": CUSTOM, "league_id": CUSTOM, "name": custom["name"], "preset": custom["preset"],
                        "teams": len(custom["teams"]), "roster": custom["roster"],
                        "scoring": dict(PRESETS[custom["preset"]]["scoring"]),
                        "league_type": custom["league_type"], "my_roster_id": custom["my_roster_id"],
                        "keepers_on": custom.get("keepers_on"), "keepers_max": custom.get("keepers_max")})


# ---------- drafts: where each player was taken ----------
DRAFTS_MAX_AGE = 12 * 3600
DRAFT_HISTORY = 5  # seasons to look back through the league's previous_league_id chain


def refresh_drafts(cfg=None):
    """Every completed draft in this league and its earlier seasons, by player:
    {pid: [{season, round, pick, pick_no, roster_id, keeper}, ...newest first]}."""
    cfg = cfg or get_config()
    if cfg.get("source") in (CBS, ESPN):
        return _site_drafts(cfg)
    if cfg.get("source") != "sleeper":
        return {}
    lid, picks, seasons, keepers_used, max_keepers = cfg.get("league_id"), {}, [], False, None
    for _ in range(DRAFT_HISTORY):
        if not lid or lid == "0":
            break
        lg = sleeper.league(lid) or {}
        if max_keepers is None:
            max_keepers = (lg.get("settings") or {}).get("max_keepers") or 0
        for d in sleeper.league_drafts(lid) or []:
            if d.get("status") != "complete":
                continue
            teams = (d.get("settings") or {}).get("teams") or cfg.get("teams") or 12
            season = str(d.get("season") or lg.get("season") or "")
            seasons.append(season)
            for p in sleeper.draft_picks(d["draft_id"]) or []:
                if not p.get("player_id"):
                    continue
                keepers_used = keepers_used or bool(p.get("is_keeper"))
                picks.setdefault(p["player_id"], []).append({
                    "season": season, "round": p.get("round"), "pick_no": p.get("pick_no"), "in_round": ((p.get("pick_no") or 1) - 1) % teams + 1,
                    "roster_id": p.get("roster_id"), "keeper": bool(p.get("is_keeper")),
                    "amount": (p.get("metadata") or {}).get("amount") if d.get("type") == "auction" else None,
                })
        lid = lg.get("previous_league_id")
    for lst in picks.values():
        lst.sort(key=lambda x: x["season"], reverse=True)
    data = {"league_id": cfg.get("league_id"), "fetched_at": int(time.time()), "picks": picks,
            "seasons": sorted(set(seasons), reverse=True), "keepers_used": keepers_used, "max_keepers": max_keepers or 0}
    db.set_setting("league_drafts", data)
    return data


def get_drafts(cfg=None, max_age=DRAFTS_MAX_AGE):
    cfg = cfg or get_config()
    if cfg.get("source") not in ("sleeper", CBS, ESPN):
        return {}
    data = db.get_setting("league_drafts")
    if not data or data.get("league_id") != cfg.get("league_id") or time.time() - data.get("fetched_at", 0) > max_age:
        try:
            data = refresh_drafts(cfg)
        except (OSError, ValueError):
            pass
    return data or {}


# ---------- keepers: your own choices, saved on this computer ----------
def get_keepers(cfg=None):
    cfg = cfg or get_config()
    with db.connect() as conn:
        return [r["player_id"] for r in conn.execute(
            "SELECT player_id FROM keepers WHERE league_id=? ORDER BY added_at", (str(cfg.get("league_id")),))]


def set_keeper(player_id, on):
    cfg = get_config()
    if cfg.get("source") not in ("sleeper", CUSTOM, CBS, ESPN):
        raise ValueError("Connect or create a league first")
    pid, lid = str(player_id), str(cfg.get("league_id"))
    if on:
        if pid in keeper_blocked(cfg):
            raise ValueError("You've marked him as not keepable. Undo that in his profile first.")
        rosters = get_rosters() or {}
        owner = (rosters.get("owners") or {}).get(pid)
        # Any player can be marked (your keepers, or ones you expect other teams to keep), checked
        # against the team he's on now: at most `max` keepers per team (2 when not set) and one per position.
        owners = rosters.get("owners") or {}
        if owner and pid not in get_keepers(cfg):
            limit = rosters.get("keeper", {}).get("max") or 2
            mates = [k for k in get_keepers(cfg) if (owners.get(k) or {}).get("roster_id") == owner["roster_id"]]
            if len(mates) >= limit:
                raise ValueError(f"That team already has {len(mates)} keepers. Turn one off first.")
            with db.connect() as conn:
                pos = {r["player_id"]: r["position"] for r in conn.execute(
                    f"SELECT player_id, position FROM players WHERE player_id IN ({','.join('?' * (len(mates) + 1))})", (*mates, pid))}
            if pos.get(pid) and any(pos.get(m) == pos[pid] for m in mates):
                raise ValueError(f"That team is already keeping a {pos[pid]}. Only one keeper per position.")
        with db.connect() as conn:
            conn.execute("INSERT OR IGNORE INTO keepers(league_id, player_id, added_at) VALUES(?, ?, ?)", (lid, pid, time.time()))
    else:
        with db.connect() as conn:
            conn.execute("DELETE FROM keepers WHERE league_id=? AND player_id=?", (lid, pid))
    return get_keepers(cfg)


# Keeper rounds (shown on the K buttons): the first year he's kept, it costs the round he was drafted
# in (undrafted, e.g. a waiver pickup: round 8); kept again the next year, round 1. Whether a player
# can be kept at all is your call: the "Not keepable" button in his profile.
KEEPER_RULES = {"undrafted_round": 8, "second_year_round": 1}
HISTORY = "keeper_history"  # {league_id: {season: [player ids kept that season]}}, saved as seasons go by
BLOCKED = "keeper_blocked"  # {league_id: [player ids]} you've marked as not keepable


def _site_drafts(cfg):
    """A CBS or ESPN league's draft (current season only), cached like Sleeper's. Each season's
    keepers are also saved locally, so next year the app still knows who was kept this year."""
    season = int((db.get_setting("nfl_state") or {}).get("season") or time.strftime("%Y"))
    if cfg["source"] == CBS:
        token = cbs.token_for(cfg.get("cbs_league"))
        if not token:
            raise ValueError("No CBS token saved")
        picks = cbs.draft(token, cfg["cbs_league"], season)
    else:
        picks = espn.draft(cfg["espn_league"], espn.cookies_for(cfg["espn_league"]), season)
    kept = sorted(pid for pid, lst in picks.items() if any(p["keeper"] for p in lst))
    hist = db.get_setting(HISTORY) or {}
    hist.setdefault(cfg["league_id"], {})[str(season)] = kept
    db.set_setting(HISTORY, hist)
    data = {"league_id": cfg["league_id"], "fetched_at": int(time.time()), "picks": picks,
            "seasons": [str(season)] if picks else [], "keepers_used": bool(kept), "max_keepers": cfg.get("max_keepers") or 0}
    db.set_setting("league_drafts", data)
    return data


def keeper_kept(cfg):
    """Each season's keepers saved for this league (CBS/ESPN drafts only show the current season)."""
    return (db.get_setting(HISTORY) or {}).get(str(cfg.get("league_id"))) or {}


def keeper_blocked(cfg):
    """Players you've marked as not keepable in this league."""
    return (db.get_setting(BLOCKED) or {}).get(str(cfg.get("league_id"))) or []


def set_keeper_blocked(player_id, on):
    """Mark a player as not keepable (or keepable again). Marking him also takes him off your keepers."""
    cfg = get_config()
    lid, pid = str(cfg.get("league_id")), str(player_id)
    blocked = db.get_setting(BLOCKED) or {}
    s = set(blocked.get(lid) or [])
    (s.add if on else s.discard)(pid)
    blocked[lid] = sorted(s)
    db.set_setting(BLOCKED, blocked)
    if on:
        with db.connect() as conn:
            conn.execute("DELETE FROM keepers WHERE league_id=? AND player_id=?", (lid, pid))
    return get_rosters()

def _keeper_info(cfg, auto_on, auto_max):
    """Keepers on or off: your Keepers switch when you've set it, otherwise the league's own setting
    (a Keeper-type league, or a Sleeper draft that had keepers)."""
    on = cfg.get("keepers_on")
    mx = cfg.get("keepers_max")
    return {"enabled": bool(auto_on) if on is None else bool(on), "auto": bool(auto_on), "set": on is not None,
            "max": int(mx) if mx is not None else (auto_max or 0), "players": get_keepers(cfg),
            "kept": keeper_kept(cfg), "blocked": keeper_blocked(cfg), "rules": KEEPER_RULES}


def set_keepers(on, max_keepers=None):
    """The Keepers switch (My Team). on: True / False, or None to follow the league's setting.
    max_keepers: how many you may keep (0 = no limit), or None for the league's number."""
    cfg = get_config()
    if cfg.get("source") not in ("sleeper", CUSTOM, CBS, ESPN):
        raise ValueError("Connect or create a league first")
    cfg["keepers_on"] = None if on is None else bool(on)
    cfg["keepers_max"] = None if max_keepers in (None, "") else max(0, min(30, int(max_keepers)))
    db.set_setting("league_config", cfg)
    if cfg.get("source") == CUSTOM and get_custom():
        db.set_setting("custom_league", {**get_custom(), "keepers_on": cfg["keepers_on"], "keepers_max": cfg["keepers_max"]})
    return cfg


def set_my_team(roster_id):
    cfg = get_config()
    cfg["my_roster_id"] = int(roster_id) if roster_id not in (None, "") else None
    db.set_setting("league_config", cfg)
    if cfg.get("source") == CUSTOM and get_custom():
        db.set_setting("custom_league", {**get_custom(), "my_roster_id": cfg["my_roster_id"]})
    return cfg


def points(stats, scoring):
    return sum(v * scoring[k] for k, v in stats.items() if k in scoring)


# ---------- every Sleeper league you're in, saved until you disconnect it ----------
# One list for the whole app ("sleeper_leagues"); each league belongs to the Redraft or the
# Dynasty mode (Sleeper's dynasty leagues go to Dynasty, the rest to Redraft) and each mode
# keeps its own active league in its league_config. Switching saves the active league's
# settings (your team, type override) back into the list first, so nothing is lost.
SAVED = "sleeper_leagues"
RECHECK = 24 * 3600  # look for new or renewed leagues once a day


def _short(name):
    """'Diddle My Das (2026)' -> 'Diddle My Das'."""
    return name.rsplit(" (", 1)[0] if name and name.endswith(")") else (name or "League")


def _mode_of(lg_type):
    return "dynasty" if lg_type == "dynasty" else "redraft"


def _cfg_from(lg, user_id):
    scoring = {k: v for k, v in (lg.get("scoring_settings") or {}).items() if isinstance(v, (int, float))}
    roster = [s for s in (lg.get("roster_positions") or []) if s != "BN"]
    return {**default_config(), "source": "sleeper", "league_id": str(lg["league_id"]),
            "name": f"{lg.get('name', 'Sleeper league')} ({lg.get('season', '')})",
            "teams": lg.get("total_rosters") or 12, "roster": roster or list(DEFAULT_ROSTER), "scoring": scoring,
            "user_id": str(user_id) if user_id else None,
            "league_type": LEAGUE_TYPES.get((lg.get("settings") or {}).get("type"), "redraft")}


def _load_saved():
    data = db.get_setting(SAVED) or {"leagues": {}}
    changed = False
    # Leagues connected before this list existed: keep them, in the mode they were connected in.
    for mode in db.MODES:
        c = db.get_setting_for(mode, "league_config")
        if c and c.get("source") == "sleeper" and c.get("league_id") and str(c["league_id"]) not in data["leagues"]:
            data["leagues"][str(c["league_id"])] = {"cfg": c, "mode": mode, "added_at": int(time.time())}
            changed = True
    if changed:
        db.set_setting(SAVED, data)
    return data


def _stash_active(data):
    """Copy the current mode's active league settings back into the list."""
    c = get_config()
    lid = str(c.get("league_id") or "")
    if c.get("source") in ("sleeper", CBS, ESPN) and lid in data["leagues"]:
        data["leagues"][lid]["cfg"] = c


def connect_all(username, restore=False, auto=False):
    """Find every NFL league this Sleeper user is in this season and save them all."""
    username = (username or "").strip()
    if not username:
        raise ValueError("Enter your Sleeper username")
    u = sleeper.user(username)
    if not u or not u.get("user_id"):
        raise ValueError(f"No Sleeper user named '{username}'")
    uid = str(u["user_id"])
    season = int((db.get_setting("nfl_state") or {}).get("season") or time.strftime("%Y"))
    found = sleeper.user_leagues(uid, season) or sleeper.user_leagues(uid, season - 1) or []
    data = _load_saved()
    _stash_active(data)
    added, skipped = [], []
    removed = set() if restore else set(data.get("removed") or [])
    for lg in found:
        lid = str(lg["league_id"])
        prev = str(lg.get("previous_league_id") or "")
        if lid in removed or prev in removed:  # you deleted it (or last season's copy): keep it deleted
            removed.add(lid)
            skipped.append(lg.get("name") or "Sleeper league")
            continue
        old = data["leagues"].get(lid) or data["leagues"].get(prev)
        cfg = _cfg_from(lg, uid)
        if old:  # keep your own choices (team, type override) from the saved copy or last season's league
            for k in ("my_roster_id", "league_type_override", "keepers_on", "keepers_max"):
                if old["cfg"].get(k) is not None and (lid in data["leagues"] or k != "my_roster_id"):
                    cfg[k] = old["cfg"][k]
        if not cfg.get("my_roster_id"):
            try:
                mine = next((r for r in sleeper.league_rosters(lid) or []
                             if str(r.get("owner_id")) == uid or uid in [str(x) for x in r.get("co_owners") or []]), None)
                cfg["my_roster_id"] = mine["roster_id"] if mine else None
            except OSError:
                pass
        mode = old["mode"] if old else _mode_of(cfg.get("league_type_override") or cfg["league_type"])
        if prev and prev in data["leagues"] and prev != lid:
            data["leagues"].pop(prev)  # renewed for the new season: the new league takes its place
            for m in db.MODES:
                a = db.get_setting_for(m, "league_config") or {}
                if str(a.get("league_id")) == prev:
                    db.set_setting_for(m, "league_config", cfg)
                    db.set_setting_for(m, "league_rosters", None)
        if lid not in data["leagues"]:
            added.append(_short(cfg["name"]))
        data["leagues"][lid] = {"cfg": cfg, "mode": mode, "added_at": (old or {}).get("added_at") or int(time.time())}
    data.update(username=username, user_id=uid, checked_at=int(time.time()), removed=sorted(removed))
    db.set_setting(SAVED, data)
    # A mode with no league yet starts on its first one.
    for m in db.MODES:
        a = db.get_setting_for(m, "league_config") or {}
        if a.get("source") in ("sleeper", CUSTOM, CBS, ESPN) and (a.get("source") == CUSTOM or str(a.get("league_id")) in data["leagues"]):
            continue
        first = next((e for e in data["leagues"].values() if e["mode"] == m), None)
        if first:
            db.set_setting_for(m, "league_config", first["cfg"])
            db.set_setting_for(m, "league_rosters", None)
    return {"added": added, "skipped": skipped, "total": len(data["leagues"]), "username": username}


def saved_leagues():
    """Pills for the current mode: its saved Sleeper leagues plus a league you built, if any."""
    data = _load_saved()
    if data.get("username") and time.time() - data.get("checked_at", 0) > RECHECK:
        try:
            connect_all(data["username"], auto=True)  # pick up new and renewed leagues without asking
            data = _load_saved()
        except (OSError, ValueError):
            pass
    _stash_active(data)
    db.set_setting(SAVED, data)
    mode, active = db.get_mode(), get_config()
    pills = [{"league_id": lid, "name": _short(e["cfg"].get("name")), "full_name": e["cfg"].get("name"),
              "teams": e["cfg"].get("teams"), "type": e["cfg"].get("league_type_override") or e["cfg"].get("league_type") or "redraft",
              "site": e["cfg"].get("source"),
              "active": active.get("source") in ("sleeper", CBS, ESPN) and str(active.get("league_id")) == lid}
             for lid, e in sorted(data["leagues"].items(), key=lambda kv: kv[1].get("added_at", 0)) if e["mode"] == mode]
    custom = get_custom()
    if custom:
        pills.append({"league_id": CUSTOM, "name": custom.get("name") or "My league", "full_name": custom.get("name"),
                      "teams": len(custom.get("teams") or []), "type": custom.get("league_type") or "redraft",
                      "custom": True, "active": active.get("source") == CUSTOM})
    return {"mode": mode, "leagues": pills, "username": data.get("username"), "checked_at": data.get("checked_at"),
            "deleted": len(data.get("removed") or [])}


def activate(league_id):
    """Make a saved league the current mode's league."""
    league_id = str(league_id or "")
    data = _load_saved()
    _stash_active(data)
    db.set_setting(SAVED, data)
    if league_id == CUSTOM:
        return activate_custom()
    entry = data["leagues"].get(league_id)
    if not entry:
        raise ValueError("That league isn't connected")
    db.set_setting("league_config", entry["cfg"])
    db.set_setting("league_rosters", None)
    return entry["cfg"]


def disconnect(league_id):
    """Delete a league from the app: its saved settings, login, cached rosters and your keeper picks
    for it. A Sleeper league stays deleted (the daily check skips it) until you bring it back from
    + > Sleeper. Nothing changes on the site itself. A mode that was using it moves to its next league."""
    league_id = str(league_id or "")
    data = _load_saved()
    _stash_active(data)
    if league_id == CUSTOM:
        return _delete_custom(data)
    entry = data["leagues"].pop(league_id, None)
    if not entry:
        raise ValueError("That league isn't connected")
    if entry["cfg"].get("source") == "sleeper":
        data["removed"] = sorted(set(data.get("removed") or []) | {league_id})
    db.set_setting(SAVED, data)
    with db.connect() as conn:
        conn.execute("DELETE FROM keepers WHERE league_id=?", (league_id,))
    for m in db.MODES:
        a = db.get_setting_for(m, "league_config") or {}
        if a.get("source") in ("sleeper", CBS, ESPN) and str(a.get("league_id")) == league_id:
            nxt = next((e["cfg"] for e in data["leagues"].values() if e["mode"] == m), None)
            db.set_setting_for(m, "league_config", nxt or default_config())
            db.set_setting_for(m, "league_rosters", None)
    if entry["cfg"].get("source") == CBS:
        cbs.forget_token(entry["cfg"].get("cbs_league"))
    if entry["cfg"].get("source") == ESPN:
        espn.forget_cookies(entry["cfg"].get("espn_league"))
    return {"removed": _short(entry["cfg"].get("name"))}


def _delete_custom(data):
    """Delete the league you built yourself (this mode's), teams and all."""
    custom = get_custom()
    if not custom:
        raise ValueError("You haven't created a league")
    db.set_setting("custom_league", None)
    if get_config().get("source") == CUSTOM:
        nxt = next((e["cfg"] for e in data["leagues"].values() if e["mode"] == db.get_mode()), None)
        db.set_setting("league_config", nxt or default_config())
        db.set_setting("league_rosters", None)
    return {"removed": custom.get("name") or "My league"}


def remember(cfg):
    """A league connected one at a time (League dialog) joins the list, in the current mode."""
    if cfg.get("source") != "sleeper" or not cfg.get("league_id"):
        return
    data = _load_saved()
    lid = str(cfg["league_id"])
    data["leagues"][lid] = {"cfg": cfg, "mode": db.get_mode(), "added_at": (data["leagues"].get(lid) or {}).get("added_at") or int(time.time())}
    db.set_setting(SAVED, data)


# ---------- CBS Sports leagues, with your own access token (see cbs.py) ----------
CBS = "cbs"


def connect_cbs(token, league_name, league_type="redraft", preset="ppr"):
    """Check the token with CBS, read the league and save it with the other leagues.
    league_type (redraft / keeper / dynasty) picks the mode its pill shows in."""
    token, lg = cbs.parse_paste(token, league_name)
    info = cbs.league_info(token, lg)  # raises if CBS refuses the token
    ltype = league_type if league_type in ("redraft", "keeper", "dynasty") else "redraft"
    preset = preset if preset in PRESETS else "ppr"
    cbs.save_token(lg, token)
    lid = f"cbs:{lg}"
    data = _load_saved()
    _stash_active(data)
    old = (data["leagues"].get(lid) or {}).get("cfg") or {}
    cfg = {**default_config(), "source": CBS, "league_id": lid, "cbs_league": lg, "name": f"{info['name']} (CBS)",
           "teams": max(2, min(32, info["teams"])), "roster": old.get("roster") or list(DEFAULT_ROSTER), "preset": preset,
           "scoring": dict(PRESETS[preset]["scoring"]), "league_type": ltype,
           "my_roster_id": info["my_roster_id"] or old.get("my_roster_id")}
    mode = _mode_of(ltype)
    data["leagues"][lid] = {"cfg": cfg, "mode": mode, "added_at": (data["leagues"].get(lid) or {}).get("added_at") or int(time.time())}
    db.set_setting(SAVED, data)
    if mode == db.get_mode():  # open it now if it belongs to the mode you're in
        db.set_setting("league_config", cfg)
        db.set_setting("league_rosters", None)
    return {"name": info["name"], "mode": mode, "my_team": bool(cfg["my_roster_id"])}


# ---------- ESPN leagues: public by ID, private with your espn_s2 / SWID cookies (see espn.py) ----------
ESPN = "espn"


def connect_espn(league_ref, espn_s2="", swid="", league_type=None):
    lg, s2, sw = espn.parse_paste(league_ref, espn_s2, swid)
    cookies = {"espn_s2": s2, "swid": sw} if s2 else None
    info = espn.league_info(lg, cookies)  # raises if ESPN refuses
    if cookies:
        espn.save_cookies(lg, s2, sw)
    else:
        espn.forget_cookies(lg)
    ltype = league_type if league_type in ("redraft", "keeper", "dynasty") else info["type"]
    lid = f"espn:{lg}"
    data = _load_saved()
    _stash_active(data)
    old = (data["leagues"].get(lid) or {}).get("cfg") or {}
    cfg = {**default_config(), "source": ESPN, "league_id": lid, "espn_league": lg, "name": f"{info['name']} (ESPN)",
           "teams": max(2, min(32, info["teams"])), "roster": info["roster"] or list(DEFAULT_ROSTER), "preset": info["preset"],
           "scoring": dict(PRESETS[info["preset"]]["scoring"]), "league_type": ltype, "max_keepers": info["max_keepers"],
           "my_roster_id": info["my_roster_id"] or old.get("my_roster_id")}
    mode = _mode_of(ltype)
    data["leagues"][lid] = {"cfg": cfg, "mode": mode, "added_at": (data["leagues"].get(lid) or {}).get("added_at") or int(time.time())}
    db.set_setting(SAVED, data)
    if mode == db.get_mode():
        db.set_setting("league_config", cfg)
        db.set_setting("league_rosters", None)
    return {"name": info["name"], "mode": mode, "my_team": bool(cfg["my_roster_id"])}


def _site_fetch(cfg):
    """Rosters from CBS or ESPN with the saved token / cookies."""
    if cfg["source"] == CBS:
        token = cbs.token_for(cfg.get("cbs_league"))
        if not token:
            raise ValueError("No CBS token saved. Connect the league again with +.")
        return cbs.rosters(token, cfg["cbs_league"])
    return espn.rosters(cfg["espn_league"], espn.cookies_for(cfg["espn_league"]))


def _site_rosters(cfg, ltype, max_age):
    data = db.get_setting("league_rosters")
    if not data or data.get("league_id") != cfg["league_id"] or time.time() - data.get("fetched_at", 0) > max_age:
        try:
            data = {**_site_fetch(cfg), "league_id": cfg["league_id"]}
            db.set_setting("league_rosters", data)
        except (OSError, ValueError) as e:
            if not data or data.get("league_id") != cfg["league_id"]:
                return {"league_id": cfg["league_id"], "teams": [], "owners": {}, "error": str(e)}
            data = {**data, "error": str(e)}  # keep showing the last copy
    drafts = get_drafts(cfg)
    return {**data, "my_roster_id": cfg.get("my_roster_id"), "site": cfg["source"], "drafts": drafts.get("picks", {}),
            "draft_seasons": drafts.get("seasons", []),
            "keeper": _keeper_info(cfg, ltype == "keeper" or drafts.get("keepers_used", False), cfg.get("max_keepers") or 0)}