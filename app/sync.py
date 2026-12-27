"""Pulls data from Sleeper into the local database.

Runs in a background thread; progress is exposed through PROGRESS so the UI
can poll it.
"""
import json
import threading
import time
from datetime import datetime, timezone

import db
import sleeper

REGULAR_SEASON_WEEKS = 18
PLAYERS_MAX_AGE_HOURS = 24
STATE_MAX_AGE_SECONDS = 3600

# Stat keys that are rankings/ADP metadata, not stats; dropped before storing.
_SKIP_PREFIXES = ("rank_", "pos_rank_", "adp_", "pos_adp_")

PROGRESS = {"running": False, "step": "", "done": 0, "total": 0, "error": None, "finished_at": None}
_lock = threading.Lock()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _age_seconds(iso):
    if not iso:
        return float("inf")
    return (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds()


def get_state(refresh=False):
    """NFL state, cached in the DB for an hour (and used as-is when offline)."""
    cached = db.get_setting("nfl_state")
    fetched_at = db.get_setting("nfl_state_fetched_at")
    if cached and not refresh and _age_seconds(fetched_at) < STATE_MAX_AGE_SECONDS:
        return cached
    try:
        state = sleeper.nfl_state()
        db.set_setting("nfl_state", state)
        db.set_setting("nfl_state_fetched_at", _now())
        return state
    except Exception:
        if cached:
            return cached
        raise


def weeks_played(state, season):
    """Last week with (at least partial) stats for a season."""
    if str(season) != str(state.get("season")):
        return REGULAR_SEASON_WEEKS
    if state.get("season_type") == "pre":
        return 0
    if state.get("season_type") in ("post", "off"):
        return REGULAR_SEASON_WEEKS
    return min(int(state.get("week") or 0), REGULAR_SEASON_WEEKS)


def _clean_stats(stats):
    return {
        k: v
        for k, v in (stats or {}).items()
        if isinstance(v, (int, float)) and v != 0 and not k.startswith(_SKIP_PREFIXES)
    }


def sync_players(force=False):
    last = db.get_sync("players")
    if not force and last and _age_seconds(last["synced_at"]) < PLAYERS_MAX_AGE_HOURS * 3600:
        return 0
    data = sleeper.all_players()
    rows = []
    for pid, p in data.items():
        pos = p.get("position")
        if pos not in sleeper.FANTASY_POSITIONS:
            continue
        name = p.get("full_name") or " ".join(
            x for x in (p.get("first_name"), p.get("last_name")) if x
        )
        rows.append((
            pid, name, pos, p.get("team"), p.get("age"), p.get("years_exp"),
            p.get("status"), p.get("injury_status"), p.get("search_rank"),
            p.get("injury_body_part"), p.get("injury_notes"),
        ))
    with db.connect() as conn:
        conn.executemany(
            "INSERT INTO players(player_id, full_name, position, team, age, years_exp, status, injury_status, search_rank, "
            "injury_body_part, injury_notes) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(player_id) DO UPDATE SET "
            "full_name=excluded.full_name, position=excluded.position, team=excluded.team, age=excluded.age, "
            "years_exp=excluded.years_exp, status=excluded.status, injury_status=excluded.injury_status, "
            "search_rank=excluded.search_rank, injury_body_part=excluded.injury_body_part, "
            "injury_notes=excluded.injury_notes",
            rows,
        )
    db.log_sync("players", _now(), f"{len(rows)} players")
    return len(rows)


def _store_week(table, season, week, items, season_type="regular"):
    rows, players = [], []
    for it in items:
        pid = it.get("player_id")
        stats = _clean_stats(it.get("stats"))
        if not pid or not stats:
            continue
        p = it.get("player") or {}
        pos = p.get("position")
        rows.append((str(season), season_type, int(week), pid, pos, it.get("team"),
                     it.get("opponent"), json.dumps(stats)))
        # Make sure every player with stats exists in the players table, even
        # before the (daily) full players sync has run.
        name = " ".join(x for x in (p.get("first_name"), p.get("last_name")) if x)
        players.append((pid, name, pos, it.get("team")))
    with db.connect() as conn:
        conn.execute(f"DELETE FROM {table} WHERE season=? AND season_type=? AND week=?",
                     (str(season), season_type, int(week)))
        conn.executemany(f"INSERT INTO {table} VALUES(?,?,?,?,?,?,?,?)", rows)
        conn.executemany(
            "INSERT INTO players(player_id, full_name, position, team) VALUES(?,?,?,?) "
            "ON CONFLICT(player_id) DO NOTHING",
            players,
        )
    return len(rows)


def run_sync(season=None, force=False):
    """Sync players, weekly stats for a season and remaining-week projections."""
    with _lock:
        if PROGRESS["running"]:
            return False
        PROGRESS.update(running=True, step="Starting", done=0, total=0, error=None)
    threading.Thread(target=_sync_worker, args=(season, force), daemon=True).start()
    return True


def _sync_worker(season, force):
    try:
        PROGRESS["step"] = "Checking NFL calendar"
        state = get_state(refresh=True)
        season = str(season or state.get("season"))
        current = season == str(state.get("season"))
        last_week = weeks_played(state, season)

        stat_weeks = []
        for w in range(1, last_week + 1):
            done = db.get_sync(f"stats:{season}:{w}")
            # Always refresh the last two played weeks (stat corrections, games in progress).
            if force or not done or (current and w >= last_week - 1):
                stat_weeks.append(w)

        proj_weeks = []
        if current and state.get("season_type") in ("regular", "pre"):
            first = max(1, int(state.get("week") or 1))
            proj_weeks = list(range(first, REGULAR_SEASON_WEEKS + 1))

        PROGRESS["total"] = 1 + len(stat_weeks) + len(proj_weeks)

        PROGRESS["step"] = "Players"
        sync_players(force=force)
        PROGRESS["done"] += 1

        for w in stat_weeks:
            PROGRESS["step"] = f"{season} week {w} stats"
            n = _store_week("weekly_stats", season, w, sleeper.weekly_stats(season, w))
            db.log_sync(f"stats:{season}:{w}", _now(), f"{n} players")
            PROGRESS["done"] += 1
            time.sleep(0.2)  # be polite to Sleeper

        for w in proj_weeks:
            PROGRESS["step"] = f"{season} week {w} projections"
            n = _store_week("weekly_projections", season, w, sleeper.weekly_projections(season, w))
            db.log_sync(f"proj:{season}:{w}", _now(), f"{n} players")
            PROGRESS["done"] += 1
            time.sleep(0.2)

        db.log_sync(f"season:{season}", _now(), f"weeks 1-{last_week}")
        PROGRESS["step"] = "Done"
    except Exception as e:  # surfaced to the UI
        PROGRESS["error"] = f"{type(e).__name__}: {e}"
        PROGRESS["step"] = "Failed"
    finally:
        db.bump_version()
        PROGRESS["running"] = False
        PROGRESS["finished_at"] = _now()


def synced_seasons():
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT season, MIN(week) AS first, MAX(week) AS last, COUNT(DISTINCT week) AS weeks "
            "FROM weekly_stats GROUP BY season ORDER BY season DESC"
        ).fetchall()
        proj = conn.execute(
            "SELECT season, MIN(week) AS first, MAX(week) AS last FROM weekly_projections GROUP BY season"
        ).fetchall()
    out = {r["season"]: {"stats_weeks": [r["first"], r["last"]], "weeks": r["weeks"], "proj_weeks": None}
           for r in rows}
    for r in proj:
        out.setdefault(r["season"], {"stats_weeks": None, "weeks": 0})["proj_weeks"] = [r["first"], r["last"]]
    return out
