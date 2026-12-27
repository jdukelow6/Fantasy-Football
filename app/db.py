"""Local SQLite storage. The database lives in data/fantasy.db next to the app."""
import json
import os
import sqlite3
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
DB_PATH = os.path.join(DATA_DIR, "fantasy.db")

# Bumped after every write that changes stats/projections, so cached rankings
# know to rebuild.
_data_version = 0
_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    player_id      TEXT PRIMARY KEY,
    full_name      TEXT,
    position       TEXT,
    team           TEXT,
    age            INTEGER,
    years_exp      INTEGER,
    status         TEXT,
    injury_status  TEXT,
    search_rank    INTEGER
);
CREATE TABLE IF NOT EXISTS weekly_stats (
    season       TEXT,
    season_type  TEXT,
    week         INTEGER,
    player_id    TEXT,
    position     TEXT,
    team         TEXT,
    opponent     TEXT,
    stats        TEXT,
    PRIMARY KEY (season, season_type, week, player_id)
);
CREATE TABLE IF NOT EXISTS weekly_projections (
    season       TEXT,
    season_type  TEXT,
    week         INTEGER,
    player_id    TEXT,
    position     TEXT,
    team         TEXT,
    opponent     TEXT,
    stats        TEXT,
    PRIMARY KEY (season, season_type, week, player_id)
);
CREATE TABLE IF NOT EXISTS sync_log (
    key        TEXT PRIMARY KEY,
    synced_at  TEXT,
    detail     TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key    TEXT PRIMARY KEY,
    value  TEXT
);
CREATE TABLE IF NOT EXISTS my_rankings (
    player_id  TEXT PRIMARY KEY,
    rank       INTEGER,
    tier       INTEGER,
    note       TEXT
);
-- Players you plan to keep in a keeper league (your own choice; Sleeper isn't changed).
CREATE TABLE IF NOT EXISTS keepers (
    league_id  TEXT,
    player_id  TEXT,
    added_at   REAL,
    PRIMARY KEY (league_id, player_id)
);
-- Your notes on college prospects (ESPN draft-prospect ID).
CREATE TABLE IF NOT EXISTS prospect_notes (
    prospect_id TEXT PRIMARY KEY,
    potential   TEXT
);
"""


def connect():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init():
    with connect() as conn:
        conn.executescript(SCHEMA)
        # Columns added after the first release.
        have = {r["name"] for r in conn.execute("PRAGMA table_info(players)")}
        for col in ("injury_body_part", "injury_notes"):
            if col not in have:
                conn.execute(f"ALTER TABLE players ADD COLUMN {col} TEXT")
        have = {r["name"] for r in conn.execute("PRAGMA table_info(my_rankings)")}
        if "ratings" not in have:  # JSON: {"skill": 1-5, "athleticism": 1-5, ...}
            conn.execute("ALTER TABLE my_rankings ADD COLUMN ratings TEXT")
        if "flag" not in have:  # "green", "red", "sleep" or NULL
            conn.execute("ALTER TABLE my_rankings ADD COLUMN flag TEXT")
        if "potential" not in have:  # "elite", "star", "flex", "backup" or NULL
            conn.execute("ALTER TABLE my_rankings ADD COLUMN potential TEXT")


def data_version():
    return _data_version


def bump_version():
    global _data_version
    with _lock:
        _data_version += 1


def get_setting(key, default=None):
    with connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_setting(key, value):
    with connect() as conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )


def log_sync(key, synced_at, detail=""):
    with connect() as conn:
        conn.execute(
            "INSERT INTO sync_log(key, synced_at, detail) VALUES(?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET synced_at=excluded.synced_at, detail=excluded.detail",
            (key, synced_at, detail),
        )


def get_sync(key):
    with connect() as conn:
        row = conn.execute("SELECT synced_at, detail FROM sync_log WHERE key=?", (key,)).fetchone()
    return dict(row) if row else None
