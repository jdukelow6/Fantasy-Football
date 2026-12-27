"""League configuration: scoring rules and roster slots.

Scoring keys use Sleeper's stat names, so a Sleeper league's scoring_settings
can be used as-is: points = sum(stat_value * scoring[stat]).
"""
import time

import db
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
    return get_config()


# ---------- rosters: who owns which player ----------
ROSTER_MAX_AGE = 15 * 60  # seconds; rosters change with waivers and trades


def refresh_rosters(cfg=None):
    """Fetch every team's roster in the connected Sleeper league and store it."""
    cfg = cfg or get_config()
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
    """Stored rosters, refreshed from Sleeper when older than max_age. Falls back to the stored copy offline."""
    cfg = get_config()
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
        data = {**data, "my_roster_id": cfg.get("my_roster_id")}
    return data


def set_my_team(roster_id):
    cfg = get_config()
    cfg["my_roster_id"] = int(roster_id) if roster_id not in (None, "") else None
    db.set_setting("league_config", cfg)
    return cfg


def points(stats, scoring):
    return sum(v * scoring[k] for k, v in stats.items() if k in scoring)
