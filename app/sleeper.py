"""Thin client for the public Sleeper API (no auth required).

Docs: https://docs.sleeper.com  -- stats/projections endpoints on api.sleeper.com
are undocumented but are what the Sleeper app itself uses.
"""
import gzip
import json
import ssl
import urllib.request
from urllib.parse import quote

BASE_V1 = "https://api.sleeper.app/v1"
BASE_COM = "https://api.sleeper.com"
FANTASY_POSITIONS = ["QB", "RB", "WR", "TE", "K", "DEF"]
USER_AGENT = "ff-local-analyzer/0.1"


def _ssl_context():
    """Windows' certificate store plus certifi's up-to-date bundle when
    installed. Windows only lists some roots until it needs them, so without
    certifi some sites (e.g. newer Let's Encrypt chains) fail verification."""
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except ImportError:
        pass
    return ctx


_SSL = _ssl_context()


def _get(url, timeout=90):
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_SSL) as resp:
        data = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
    return json.loads(data.decode("utf-8"))


def nfl_state():
    """Current season, week and season type."""
    return _get(f"{BASE_V1}/state/nfl")


def all_players():
    """Every NFL player Sleeper knows about (~5 MB). Sleeper asks that this be
    called at most once a day."""
    return _get(f"{BASE_V1}/players/nfl", timeout=180)


def _weekly(kind, season, week, season_type="regular"):
    pos = "&".join(f"{quote('position[]')}={p}" for p in FANTASY_POSITIONS)
    url = f"{BASE_COM}/{kind}/nfl/{season}/{week}?season_type={season_type}&{pos}"
    return _get(url)


def weekly_stats(season, week, season_type="regular"):
    """List of {player_id, team, opponent, stats{...}, player{...}} for one week."""
    return _weekly("stats", season, week, season_type)


def weekly_projections(season, week, season_type="regular"):
    return _weekly("projections", season, week, season_type)


def schedule(season, season_type="regular"):
    """List of {week, date, home, away, game_id, status} for every game."""
    return _get(f"{BASE_COM}/schedule/nfl/{season_type}/{season}")


def league(league_id):
    return _get(f"{BASE_V1}/league/{quote(str(league_id))}")


def league_rosters(league_id):
    """Each team's roster: {roster_id, owner_id, co_owners, players[], starters[], reserve[], taxi[], settings{wins, losses, ...}}."""
    return _get(f"{BASE_V1}/league/{quote(str(league_id))}/rosters") or []


def league_drafts(league_id):
    """Drafts held in a league (usually one a season)."""
    return _get(f"{BASE_V1}/league/{quote(str(league_id))}/drafts")


def draft_picks(draft_id):
    """Every pick in a draft: player_id, round, pick_no, draft_slot, roster_id, is_keeper."""
    return _get(f"{BASE_V1}/draft/{quote(str(draft_id))}/picks")


def league_transactions(league_id, week):
    """Waiver claims, free-agent adds, trades and drops processed in a week ("leg")."""
    return _get(f"{BASE_V1}/league/{quote(str(league_id))}/transactions/{int(week)}") or []


def league_matchups(league_id, week):
    """Each team's roster, starters and points (scored with the league's settings) for a week."""
    return _get(f"{BASE_V1}/league/{quote(str(league_id))}/matchups/{int(week)}") or []


def league_users(league_id):
    """League members: {user_id, display_name, metadata{team_name}}."""
    return _get(f"{BASE_V1}/league/{quote(str(league_id))}/users") or []


def user(username_or_id):
    """A Sleeper account by username (or user ID); None if there's no such user."""
    return _get(f"{BASE_V1}/user/{quote(str(username_or_id))}")


def user_leagues(user_id, season):
    return _get(f"{BASE_V1}/user/{quote(str(user_id))}/leagues/nfl/{quote(str(season))}") or []
